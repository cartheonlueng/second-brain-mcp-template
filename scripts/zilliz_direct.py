#!/usr/bin/env python3
"""Direct Zilliz Cloud REST v2 + SiliconFlow bge-m3 engine for China-domestic (CN) mode.

Zero Cloudflare dependency — talks directly over Mainland China HTTPS to:
1. SiliconFlow (api.siliconflow.cn) free `BAAI/bge-m3` (1024-dim, OpenAI-compatible).
2. Zilliz Cloud China Free (cloud.zilliz.com.cn) REST API v2:
   - `personal_knowledge`: Dense COSINE + built-in Chinese `jieba` BM25 + RRF + doc diversity cap
   - `ai_memory`: Dense COSINE + dsh-fish-memory half-life decay + recall reinforcement + >0.90 dedup
   - `system_alerts`: 3rd Zilliz collection replacing Cloudflare KV for passive `[System Notice]` alerts
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_EMBED_BASE_URL = "https://api.siliconflow.cn/v1"
DEFAULT_EMBED_MODEL = "BAAI/bge-m3"
EMBED_BATCH_SIZE = 16

# dsh-fish-memory temporal decay & recall reinforcement constants (1:1 parity with worker/src/memory_decay.ts)
BASE_HALF_LIFE_DAYS = 30.0
W_BASE = 0.40
W_ACTIVATION = 0.35
W_IMPORTANCE = 0.25
MAX_ACTIVATION = 2.0
RECALL_ACTIVATION_BOOST = 0.3
DEDUP_SIMILARITY_THRESHOLD = 0.9

CATEGORY_MULTIPLIERS: dict[str, float] = {
    "profile": 6.0,
    "preference": 6.0,
    "decision": 2.5,
    "project": 1.0,
    "temp": 0.25,
}

# Unit vector for non-semantic metadata collections (avoids zero-vector COSINE edge cases)
ALERT_DUMMY_VECTOR = [1.0, 0.0]


def clamp01(value: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(v):
        return 0.5
    return max(0.0, min(1.0, v))


def escape_filter_string(val: str) -> str:
    return str(val).replace("\\", "\\\\").replace('"', '\\"')


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_half_life_days(importance: float, category: str) -> float:
    imp = clamp01(importance)
    mult = CATEGORY_MULTIPLIERS.get(category, 1.0)
    return BASE_HALF_LIFE_DAYS * (1.0 + 2.0 * imp) * mult


def compute_decayed_activation(
    activation: float,
    last_accessed_at_sec: int,
    now_sec: int,
    half_life_days: float,
) -> tuple[float, float]:
    try:
        a0 = float(activation)
    except (TypeError, ValueError):
        a0 = 1.0
    if not math.isfinite(a0) or a0 <= 0:
        a0 = 1.0
    age_days = max(0.0, (now_sec - int(last_accessed_at_sec or now_sec)) / 86400.0)
    decayed = a0 * math.pow(2.0, -age_days / max(1.0, half_life_days))
    return age_days, decayed


def score_and_rank_memories(
    candidates: list[dict[str, Any]],
    now_sec: int,
    top_k: int,
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for rec in candidates:
        sim = max(0.0, float(rec.get("distance") or 0.0))
        imp = clamp01(rec.get("importance", 0.5))
        cat = str(rec.get("category") or "preference")
        half_life = compute_half_life_days(imp, cat)
        last_ts = int(
            rec.get("last_accessed_at")
            or rec.get("updated_at")
            or rec.get("created_at")
            or now_sec
        )
        age_days, decayed_act = compute_decayed_activation(
            rec.get("activation", 1.0), last_ts, now_sec, half_life
        )
        final_score = sim * (W_BASE + W_ACTIVATION * decayed_act + W_IMPORTANCE * imp)
        ranked.append(
            {
                "record": rec,
                "similarity": sim,
                "half_life_days": half_life,
                "age_days": age_days,
                "decayed_activation": decayed_act,
                "final_score": final_score,
            }
        )
    ranked.sort(key=lambda x: x["final_score"], reverse=True)
    return ranked[:top_k]


def build_reinforced_record(ranked_item: dict[str, Any], now_sec: int) -> dict[str, Any]:
    rec = ranked_item["record"]
    next_act = min(
        MAX_ACTIVATION,
        round(float(ranked_item["decayed_activation"]) + RECALL_ACTIVATION_BOOST, 4),
    )
    return {
        "id": rec["id"],
        "category": rec.get("category", "preference"),
        "scope": rec.get("scope", "global"),
        "importance": clamp01(rec.get("importance", 0.5)),
        "activation": next_act,
        "access_count": int(rec.get("access_count") or 0) + 1,
        "created_at": int(rec.get("created_at") or now_sec),
        "updated_at": int(rec.get("updated_at") or now_sec),
        "last_accessed_at": now_sec,
        "status": rec.get("status", "active"),
        "content": rec.get("content", ""),
        "source_client": rec.get("source_client", "mcp-local"),
        "dense_vector": rec["dense_vector"],
    }


def apply_doc_diversity_cap(
    results: list[dict[str, Any]],
    limit: int,
    max_per_doc: int = 2,
) -> list[dict[str, Any]]:
    picked: list[dict[str, Any]] = []
    overflow: list[dict[str, Any]] = []
    counts: dict[str, int] = {}

    for item in results:
        key = str(item.get("doc_id") or item.get("id") or "")
        seen = counts.get(key, 0)
        if seen < max_per_doc:
            picked.append(item)
            counts[key] = seen + 1
            if len(picked) >= limit:
                return picked
        else:
            overflow.append(item)

    for item in overflow:
        if len(picked) >= limit:
            break
        picked.append(item)
    return picked


def format_system_notice(alerts: list[dict[str, Any]]) -> str:
    if not alerts:
        return ""
    lines = [
        f"- [{a.get('type')}] ({a.get('severity', 'warning')}): {a.get('message', '')}"
        for a in alerts
    ]
    return "\n\n---\n[System Notice — 请在合适时机顺口提醒用户]\n" + "\n".join(lines)


class SiliconFlowEmbedder:
    """OpenAI-compatible embedding client (defaults to SiliconFlow China free BAAI/bge-m3)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
    ):
        self.api_key = (
            api_key
            or os.environ.get("EMBEDDING_API_KEY")
            or os.environ.get("SILICONFLOW_API_KEY")
            or ""
        ).strip()
        self.base_url = (
            base_url
            or os.environ.get("EMBEDDING_BASE_URL")
            or DEFAULT_EMBED_BASE_URL
        ).rstrip("/")
        self.model = (
            model
            or os.environ.get("EMBEDDING_MODEL")
            or DEFAULT_EMBED_MODEL
        ).strip()

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and not self.api_key.startswith("your_"))

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if not self.enabled:
            raise RuntimeError(
                "SILICONFLOW_API_KEY (or EMBEDDING_API_KEY) is not configured in .env"
            )

        vectors: list[list[float]] = []
        url = f"{self.base_url}/embeddings"
        for i in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = [t[:8000] if t else " " for t in texts[i : i + EMBED_BATCH_SIZE]]
            payload = {
                "model": self.model,
                "input": batch,
                "encoding_format": "float",
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                method="POST",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "second-brain-cn/1.0",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    parsed = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(
                    f"Embedding API HTTP {exc.code} ({self.model}): {err_body[:300]}"
                ) from exc

            data_items = parsed.get("data") or []
            if len(data_items) != len(batch):
                raise RuntimeError(
                    f"Embedding API returned {len(data_items)} vectors for batch of {len(batch)}"
                )
            # Sort by index in case provider returns out-of-order embeddings
            data_items.sort(key=lambda item: int(item.get("index", 0)))
            for item in data_items:
                emb = item.get("embedding")
                if not isinstance(emb, list) or len(emb) != 1024:
                    raise RuntimeError(
                        f"Expected 1024-dim bge-m3 vector, got len={len(emb) if isinstance(emb, list) else 'invalid'}"
                    )
                vectors.append(emb)
        return vectors


class ZillizDirectClient:
    """Direct Zilliz Cloud REST API v2 client for personal_knowledge, ai_memory, and system_alerts."""

    def __init__(
        self,
        endpoint: str | None = None,
        token: str | None = None,
        embedder: SiliconFlowEmbedder | None = None,
    ):
        self.endpoint = (endpoint or os.environ.get("ZILLIZ_ENDPOINT") or "").strip().rstrip("/")
        self.token = (token or os.environ.get("ZILLIZ_TOKEN") or "").strip()
        self.embedder = embedder or SiliconFlowEmbedder()

    @property
    def enabled(self) -> bool:
        return bool(
            self.endpoint
            and self.token
            and not self.token.startswith("your_")
            and "xxxxxxxx" not in self.endpoint
        )

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        if not self.enabled:
            raise RuntimeError("ZILLIZ_ENDPOINT and ZILLIZ_TOKEN must be configured in .env")
        url = f"{self.endpoint}{path}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "second-brain-cn/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Zilliz HTTP {exc.code} on {path}: {err_body[:300]}") from exc

        if parsed.get("code") != 0:
            raise RuntimeError(
                f"Zilliz API error on {path} (code={parsed.get('code')}): {parsed.get('message', raw[:300])}"
            )
        return parsed.get("data")

    def ping(self) -> list[str]:
        cols = self._post("/v2/vectordb/collections/list", {}) or []
        for name in ("personal_knowledge", "ai_memory", "system_alerts"):
            if name in cols:
                self._post("/v2/vectordb/collections/describe", {"collectionName": name})
        return list(cols)

    # ---------- Knowledge Collection ----------

    def upsert_knowledge_chunks(self, chunks: list[dict[str, Any]]) -> dict[str, Any]:
        if not chunks:
            return {"upsertCount": 0, "ids": []}
        now_sec = int(time.time())
        embed_inputs = [
            f"{c.get('title', '')}\n{c.get('content', '')}"[:8000]
            for c in chunks
        ]
        vectors = self.embedder.embed_texts(embed_inputs)

        entities: list[dict[str, Any]] = []
        for idx, c in enumerate(chunks):
            cid = str(c.get("id") or f"{c['doc_id']}#{c.get('chunk_index', idx)}")
            raw_tags = c.get("tags")
            if isinstance(raw_tags, list):
                tags_str = ",".join(str(t) for t in raw_tags)
            else:
                tags_str = str(raw_tags or "")
            content = str(c.get("content") or "")
            c_hash = str(c.get("content_hash") or sha256_hex(content))

            # Omit sparse_vector: Zilliz built-in Chinese BM25 function computes it automatically
            entities.append(
                {
                    "id": cid,
                    "doc_id": str(c["doc_id"]),
                    "source_type": str(c.get("source_type") or "web"),
                    "privacy_level": str(c.get("privacy_level") or "default"),
                    "chunk_type": str(c.get("chunk_type") or "detail"),
                    "title": str(c.get("title") or "")[:1000],
                    "author": str(c.get("author") or "")[:250],
                    "source_url": str(c.get("source_url") or "")[:2000],
                    "published_at": int(c.get("published_at") or now_sec),
                    "ingested_at": int(c.get("ingested_at") or now_sec),
                    "tags": tags_str[:1000],
                    "content_hash": c_hash,
                    "content": content[:60000],
                    "dense_vector": vectors[idx],
                    "extra_meta": c.get("extra_meta") or {},
                }
            )

        res = self._post(
            "/v2/vectordb/entities/upsert",
            {"collectionName": "personal_knowledge", "data": entities},
        )
        upsert_count = res.get("upsertCount", len(entities)) if isinstance(res, dict) else len(entities)
        return {"ok": True, "upsertCount": upsert_count, "ids": [e["id"] for e in entities]}

    def hybrid_search_knowledge(
        self,
        query: str,
        source_type: str | None = None,
        author: str | None = None,
        chunk_type: str | None = None,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(20, int(top_k or 6)))
        fetch_limit = min(30, max(limit * 3, 18))
        candidate_limit = max(fetch_limit, 18)
        query_vector = self.embedder.embed_texts([query])[0]

        filters: list[str] = []
        if source_type:
            filters.append(f'source_type == "{escape_filter_string(source_type)}"')
        if author:
            filters.append(f'author == "{escape_filter_string(author)}"')
        if chunk_type:
            filters.append(f'chunk_type == "{escape_filter_string(chunk_type)}"')
        filter_expr = " && ".join(filters) if filters else None

        output_fields = [
            "id",
            "doc_id",
            "source_type",
            "privacy_level",
            "chunk_type",
            "title",
            "author",
            "source_url",
            "published_at",
            "ingested_at",
            "tags",
            "content",
            "extra_meta",
        ]

        dense_branch: dict[str, Any] = {
            "data": [query_vector],
            "annsField": "dense_vector",
            "limit": candidate_limit,
            "metricType": "COSINE",
        }
        bm25_branch: dict[str, Any] = {
            "data": [query],
            "annsField": "sparse_vector",
            "limit": candidate_limit,
            "metricType": "BM25",
        }
        if filter_expr:
            dense_branch["filter"] = filter_expr
            bm25_branch["filter"] = filter_expr

        try:
            data = self._post(
                "/v2/vectordb/entities/hybrid_search",
                {
                    "collectionName": "personal_knowledge",
                    "search": [dense_branch, bm25_branch],
                    "rerank": {"strategy": "rrf", "params": {"k": 60}},
                    "limit": fetch_limit,
                    "outputFields": output_fields,
                },
            )
            items = data if isinstance(data, list) else []
            return apply_doc_diversity_cap(items, limit, max_per_doc=2)
        except Exception as exc:
            print(f"[ZILLIZ] hybrid_search fallback to dense search: {exc}", file=sys.stderr)
            fb_payload: dict[str, Any] = {
                "collectionName": "personal_knowledge",
                "data": [query_vector],
                "annsField": "dense_vector",
                "limit": fetch_limit,
                "outputFields": output_fields,
            }
            if filter_expr:
                fb_payload["filter"] = filter_expr
            data = self._post("/v2/vectordb/entities/search", fb_payload)
            items = data if isinstance(data, list) else []
            return apply_doc_diversity_cap(items, limit, max_per_doc=2)

    # ---------- Memory Collection ----------

    def upsert_memory_records(self, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        self._post(
            "/v2/vectordb/entities/upsert",
            {"collectionName": "ai_memory", "data": records},
        )

    def search_memories_raw(
        self,
        query_vector: list[float],
        category: str | None = None,
        scope: str | None = None,
        include_archived: bool = False,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        filters: list[str] = []
        if not include_archived:
            filters.append('status == "active"')
        if category:
            filters.append(f'category == "{escape_filter_string(category)}"')
        if scope:
            filters.append(f'scope == "{escape_filter_string(scope)}"')

        payload: dict[str, Any] = {
            "collectionName": "ai_memory",
            "data": [query_vector],
            "annsField": "dense_vector",
            "limit": limit,
            "outputFields": [
                "id",
                "category",
                "scope",
                "importance",
                "activation",
                "access_count",
                "created_at",
                "updated_at",
                "last_accessed_at",
                "status",
                "content",
                "source_client",
                "dense_vector",
            ],
        }
        if filters:
            payload["filter"] = " && ".join(filters)

        data = self._post("/v2/vectordb/entities/search", payload)
        return data if isinstance(data, list) else []

    def get_memory_by_id(self, memory_id: str) -> dict[str, Any] | None:
        data = self._post(
            "/v2/vectordb/entities/get",
            {
                "collectionName": "ai_memory",
                "id": [memory_id],
                "outputFields": [
                    "id",
                    "category",
                    "scope",
                    "importance",
                    "activation",
                    "access_count",
                    "created_at",
                    "updated_at",
                    "last_accessed_at",
                    "status",
                    "content",
                    "source_client",
                    "dense_vector",
                ],
            },
        )
        if isinstance(data, list) and data:
            return data[0]
        return None

    # ---------- System Alerts Collection (KV Replacement in CN Mode) ----------

    def set_alert(
        self,
        alert_type: str,
        message: str,
        severity: str = "warning",
        meta: dict[str, Any] | None = None,
    ) -> None:
        if not self.enabled:
            print(f"[WARN] Zilliz unavailable; local alert [{alert_type}]: {message}", file=sys.stderr)
            return
        try:
            self._post(
                "/v2/vectordb/entities/upsert",
                {
                    "collectionName": "system_alerts",
                    "data": [
                        {
                            "id": str(alert_type)[:128],
                            "severity": str(severity or "warning")[:32],
                            "message": str(message)[:4000],
                            "updated_at": int(time.time()),
                            "meta_json": json.dumps(meta or {}, ensure_ascii=False)[:4000],
                            "dummy_vec": ALERT_DUMMY_VECTOR,
                        }
                    ],
                },
            )
        except Exception as exc:
            print(f"[WARN] Failed to write alert '{alert_type}' to Zilliz system_alerts: {exc}", file=sys.stderr)

    def clear_alert(self, alert_type: str) -> None:
        if not self.enabled:
            return
        try:
            safe_id = escape_filter_string(alert_type)
            self._post(
                "/v2/vectordb/entities/delete",
                {
                    "collectionName": "system_alerts",
                    "filter": f'id in ["{safe_id}"]',
                },
            )
        except Exception as exc:
            print(f"[WARN] Failed to clear alert '{alert_type}' from Zilliz system_alerts: {exc}", file=sys.stderr)

    def list_alerts(self) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        try:
            data = self._post(
                "/v2/vectordb/entities/query",
                {
                    "collectionName": "system_alerts",
                    "filter": "updated_at >= 0",
                    "limit": 50,
                    "outputFields": ["id", "severity", "message", "updated_at", "meta_json"],
                },
            )
        except Exception:
            # Collection may not be created yet if user runs minimal 2-collection mode
            return []

        if not isinstance(data, list):
            return []

        alerts: list[dict[str, Any]] = []
        for row in data:
            meta: dict[str, Any] = {}
            try:
                meta = json.loads(row.get("meta_json") or "{}")
            except Exception:
                meta = {}
            alerts.append(
                {
                    "type": row.get("id", ""),
                    "severity": row.get("severity", "warning"),
                    "message": row.get("message", ""),
                    "updated_at": int(row.get("updated_at") or 0),
                    "meta": meta,
                }
            )
        alerts.sort(key=lambda a: a["updated_at"], reverse=True)
        return alerts
