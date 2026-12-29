#!/usr/bin/env python3
"""Initialize Zilliz Cloud collections via REST API v2.

Creates two physically isolated collections:
1. personal_knowledge (Dense 1024-dim + built-in Chinese BM25 sparse vector)
2. ai_memory (Dense 1024-dim + dsh-fish-memory temporal decay metadata)
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def zilliz_post(endpoint: str, token: str, path: str, payload: dict) -> dict:
    url = endpoint.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
            parsed = json.loads(body)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} on {path}: {err_body}") from e

    if parsed.get("code") != 0:
        raise RuntimeError(f"Zilliz API error on {path}: {json.dumps(parsed, ensure_ascii=False)}")
    return parsed


def personal_knowledge_schema() -> dict:
    return {
        "collectionName": "personal_knowledge",
        "schema": {
            "autoId": False,
            "enableDynamicField": False,
            "fields": [
                {
                    "fieldName": "id",
                    "dataType": "VarChar",
                    "isPrimary": True,
                    "elementTypeParams": {"max_length": "256"},
                },
                {
                    "fieldName": "doc_id",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "256"},
                },
                {
                    "fieldName": "source_type",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "64"},
                },
                {
                    "fieldName": "privacy_level",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "32"},
                },
                {
                    "fieldName": "chunk_type",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "32"},
                },
                {
                    "fieldName": "title",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "1024"},
                },
                {
                    "fieldName": "author",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "256"},
                },
                {
                    "fieldName": "source_url",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "2048"},
                },
                {"fieldName": "published_at", "dataType": "Int64"},
                {"fieldName": "ingested_at", "dataType": "Int64"},
                {
                    "fieldName": "tags",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "1024"},
                },
                {
                    "fieldName": "content_hash",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "128"},
                },
                {
                    "fieldName": "content",
                    "dataType": "VarChar",
                    "elementTypeParams": {
                        "max_length": "65535",
                        "enable_analyzer": True,
                        "analyzer_params": {"type": "chinese"},
                    },
                },
                {
                    "fieldName": "dense_vector",
                    "dataType": "FloatVector",
                    "elementTypeParams": {"dim": "1024"},
                },
                {
                    "fieldName": "sparse_vector",
                    "dataType": "SparseFloatVector",
                },
                {
                    "fieldName": "extra_meta",
                    "dataType": "JSON",
                },
            ],
            "functions": [
                {
                    "name": "content_bm25_fn",
                    "type": "BM25",
                    "inputFieldNames": ["content"],
                    "outputFieldNames": ["sparse_vector"],
                }
            ],
        },
        "indexParams": [
            {
                "fieldName": "dense_vector",
                "indexName": "idx_kb_dense",
                "indexType": "AUTOINDEX",
                "metricType": "COSINE",
            },
            {
                "fieldName": "sparse_vector",
                "indexName": "idx_kb_sparse_bm25",
                "indexType": "AUTOINDEX",
                "metricType": "BM25",
            },
        ],
    }


def ai_memory_schema() -> dict:
    return {
        "collectionName": "ai_memory",
        "schema": {
            "autoId": False,
            "enableDynamicField": False,
            "fields": [
                {
                    "fieldName": "id",
                    "dataType": "VarChar",
                    "isPrimary": True,
                    "elementTypeParams": {"max_length": "128"},
                },
                {
                    "fieldName": "category",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "64"},
                },
                {
                    "fieldName": "scope",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "128"},
                },
                {"fieldName": "importance", "dataType": "Float"},
                {"fieldName": "activation", "dataType": "Float"},
                {"fieldName": "access_count", "dataType": "Int32"},
                {"fieldName": "created_at", "dataType": "Int64"},
                {"fieldName": "updated_at", "dataType": "Int64"},
                {"fieldName": "last_accessed_at", "dataType": "Int64"},
                {
                    "fieldName": "status",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "32"},
                },
                {
                    "fieldName": "content",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "16384"},
                },
                {
                    "fieldName": "source_client",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "64"},
                },
                {
                    "fieldName": "dense_vector",
                    "dataType": "FloatVector",
                    "elementTypeParams": {"dim": "1024"},
                },
            ],
        },
        "indexParams": [
            {
                "fieldName": "dense_vector",
                "indexName": "idx_mem_dense",
                "indexType": "AUTOINDEX",
                "metricType": "COSINE",
            }
        ],
    }


def system_alerts_schema() -> dict:
    return {
        "collectionName": "system_alerts",
        "schema": {
            "autoId": False,
            "enableDynamicField": False,
            "fields": [
                {
                    "fieldName": "id",
                    "dataType": "VarChar",
                    "isPrimary": True,
                    "elementTypeParams": {"max_length": "128"},
                },
                {
                    "fieldName": "severity",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "32"},
                },
                {
                    "fieldName": "message",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "4096"},
                },
                {"fieldName": "updated_at", "dataType": "Int64"},
                {
                    "fieldName": "meta_json",
                    "dataType": "VarChar",
                    "elementTypeParams": {"max_length": "4096"},
                },
                {
                    "fieldName": "dummy_vec",
                    "dataType": "FloatVector",
                    "elementTypeParams": {"dim": "2"},
                },
            ],
        },
        "indexParams": [
            {
                "fieldName": "dummy_vec",
                "indexName": "idx_alert_dummy",
                "indexType": "AUTOINDEX",
                "metricType": "COSINE",
            }
        ],
    }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Initialize Zilliz Cloud collections via REST API v2")
    parser.add_argument(
        "--with-alerts",
        action="store_true",
        help="Also create the 3rd 'system_alerts' collection (used by China-domestic CN mode to replace Cloudflare KV)",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv(repo_root / ".env")

    endpoint = os.environ.get("ZILLIZ_ENDPOINT", "").strip()
    token = os.environ.get("ZILLIZ_TOKEN", "").strip()
    if not endpoint or not token or token == "your_zilliz_api_key":
        print("ERROR: ZILLIZ_ENDPOINT and ZILLIZ_TOKEN must be configured in .env", file=sys.stderr)
        return 1

    include_alerts = args.with_alerts or os.environ.get("DEPLOY_MODE", "").strip().lower() == "cn"
    targets = [
        ("personal_knowledge", personal_knowledge_schema),
        ("ai_memory", ai_memory_schema),
    ]
    if include_alerts:
        targets.append(("system_alerts", system_alerts_schema))

    existing = set(zilliz_post(endpoint, token, "/v2/vectordb/collections/list", {}).get("data", []))
    print(f"Existing collections: {sorted(existing)}")

    for name, builder in targets:
        if name in existing:
            print(f"[SKIP] Collection '{name}' already exists.")
        else:
            print(f"[CREATE] Creating collection '{name}' ...")
            zilliz_post(endpoint, token, "/v2/vectordb/collections/create", builder())
            print(f"[OK] Collection '{name}' created.")

        desc = zilliz_post(endpoint, token, "/v2/vectordb/collections/describe", {"collectionName": name})
        fields = [f["name"] for f in desc.get("data", {}).get("fields", [])]
        funcs = [f["name"] for f in desc.get("data", {}).get("functions", [])]
        indexes = desc.get("data", {}).get("indexes", [])
        print(f"[VERIFY] {name}: fields={len(fields)} ({', '.join(fields)}) | functions={funcs} | indexes={len(indexes)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
