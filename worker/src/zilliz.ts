import type {
  Env,
  KnowledgeChunkInput,
  KnowledgeSearchResult,
  MemoryRecord,
} from "./types";

const EMBED_MODEL = "@cf/baai/bge-m3";
const EMBED_BATCH_SIZE = 16;

interface ZillizApiResponse<T = unknown> {
  code: number;
  message?: string;
  data?: T;
}

export function escapeFilterString(val: string): string {
  return val.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
}

export async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const hashBuffer = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hashBuffer))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export async function embedTexts(env: Env, texts: string[]): Promise<number[][]> {
  if (texts.length === 0) return [];
  const allVectors: number[][] = [];

  for (let i = 0; i < texts.length; i += EMBED_BATCH_SIZE) {
    const batch = texts.slice(i, i + EMBED_BATCH_SIZE);
    const result = (await env.AI.run(EMBED_MODEL as Parameters<Ai["run"]>[0], {
      text: batch,
    })) as { data?: number[][] };

    if (!result?.data || result.data.length !== batch.length) {
      throw new Error(
        `Workers AI embedding failed: expected ${batch.length} vectors, got ${result?.data?.length ?? 0}`
      );
    }
    allVectors.push(...result.data);
  }
  return allVectors;
}

async function zillizPost<T = unknown>(
  env: Env,
  path: string,
  payload: Record<string, unknown>
): Promise<T> {
  const url = `${env.ZILLIZ_ENDPOINT.replace(/\/+$/, "")}${path}`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.ZILLIZ_TOKEN}`,
      "Content-Type": "application/json",
      Accept: "application/json",
    },
    body: JSON.stringify(payload),
  });

  const text = await resp.text();
  let parsed: ZillizApiResponse<T>;
  try {
    parsed = JSON.parse(text) as ZillizApiResponse<T>;
  } catch {
    throw new Error(`Zilliz HTTP ${resp.status} non-JSON response on ${path}: ${text.slice(0, 300)}`);
  }

  if (!resp.ok || parsed.code !== 0) {
    throw new Error(
      `Zilliz API error on ${path} (HTTP ${resp.status}, code=${parsed.code}): ${parsed.message ?? text.slice(0, 300)}`
    );
  }
  return parsed.data as T;
}

export async function upsertKnowledgeChunks(
  env: Env,
  chunks: KnowledgeChunkInput[]
): Promise<{ upsertCount: number; ids: string[] }> {
  if (chunks.length === 0) return { upsertCount: 0, ids: [] };

  const nowSec = Math.floor(Date.now() / 1000);
  const vectors = await embedTexts(
    env,
    chunks.map((c) => `${c.title}\n${c.content}`.slice(0, 8000))
  );

  const entities = await Promise.all(
    chunks.map(async (c, idx) => {
      const id = c.id || `${c.doc_id}#${c.chunk_index ?? idx}`;
      const tagsStr = Array.isArray(c.tags) ? c.tags.join(",") : c.tags ?? "";
      const contentHash = c.content_hash || (await sha256Hex(c.content));

      // Omit sparse_vector: Zilliz built-in BM25 function computes it automatically from content
      return {
        id,
        doc_id: c.doc_id,
        source_type: c.source_type || "web",
        privacy_level: c.privacy_level || "default",
        chunk_type: c.chunk_type || "detail",
        title: (c.title || "").slice(0, 1000),
        author: (c.author || "").slice(0, 250),
        source_url: (c.source_url || "").slice(0, 2000),
        published_at: c.published_at ?? nowSec,
        ingested_at: c.ingested_at ?? nowSec,
        tags: tagsStr.slice(0, 1000),
        content_hash: contentHash,
        content: c.content.slice(0, 60000),
        dense_vector: vectors[idx],
        extra_meta: c.extra_meta ?? {},
      };
    })
  );

  const res = await zillizPost<{ upsertCount?: number }>(
    env,
    "/v2/vectordb/entities/upsert",
    {
      collectionName: "personal_knowledge",
      data: entities,
    }
  );

  return {
    upsertCount: res?.upsertCount ?? entities.length,
    ids: entities.map((e) => e.id),
  };
}

function applyDocDiversityCap(
  results: KnowledgeSearchResult[],
  limit: number,
  maxPerDoc = 2
): KnowledgeSearchResult[] {
  const picked: KnowledgeSearchResult[] = [];
  const overflow: KnowledgeSearchResult[] = [];
  const counts = new Map<string, number>();

  for (const item of results) {
    const key = item.doc_id || item.id;
    const seen = counts.get(key) ?? 0;
    if (seen < maxPerDoc) {
      picked.push(item);
      counts.set(key, seen + 1);
      if (picked.length >= limit) return picked;
    } else {
      overflow.push(item);
    }
  }

  for (const item of overflow) {
    if (picked.length >= limit) break;
    picked.push(item);
  }
  return picked;
}

export async function hybridSearchKnowledge(
  env: Env,
  params: {
    query: string;
    source_type?: string;
    author?: string;
    chunk_type?: string;
    top_k?: number;
  }
): Promise<KnowledgeSearchResult[]> {
  const limit = Math.max(1, Math.min(20, params.top_k ?? 6));
  const fetchLimit = Math.min(30, Math.max(limit * 3, 18));
  const candidateLimit = Math.max(fetchLimit, 18);
  const [queryVector] = await embedTexts(env, [params.query]);

  const filters: string[] = [];
  if (params.source_type) {
    filters.push(`source_type == "${escapeFilterString(params.source_type)}"`);
  }
  if (params.author) {
    filters.push(`author == "${escapeFilterString(params.author)}"`);
  }
  if (params.chunk_type) {
    filters.push(`chunk_type == "${escapeFilterString(params.chunk_type)}"`);
  }
  const filterExpr = filters.length > 0 ? filters.join(" && ") : undefined;

  const outputFields = [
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
  ];

  const denseBranch: Record<string, unknown> = {
    data: [queryVector],
    annsField: "dense_vector",
    limit: candidateLimit,
    metricType: "COSINE",
  };
  const bm25Branch: Record<string, unknown> = {
    data: [params.query],
    annsField: "sparse_vector",
    limit: candidateLimit,
    metricType: "BM25",
  };
  if (filterExpr) {
    denseBranch.filter = filterExpr;
    bm25Branch.filter = filterExpr;
  }

  try {
    const data = await zillizPost<KnowledgeSearchResult[]>(
      env,
      "/v2/vectordb/entities/hybrid_search",
      {
        collectionName: "personal_knowledge",
        search: [denseBranch, bm25Branch],
        rerank: {
          strategy: "rrf",
          params: { k: 60 },
        },
        limit: fetchLimit,
        outputFields,
      }
    );
    const list = Array.isArray(data) ? data : [];
    return applyDocDiversityCap(list, limit, 2);
  } catch (err) {
    // Fallback to pure dense search if BM25 query tokenization fails on punctuation-only inputs
    console.warn("hybrid_search fallback to dense search:", err);
    const fallbackPayload: Record<string, unknown> = {
      collectionName: "personal_knowledge",
      data: [queryVector],
      annsField: "dense_vector",
      limit: fetchLimit,
      outputFields,
    };
    if (filterExpr) {
      fallbackPayload.filter = filterExpr;
    }
    const data = await zillizPost<KnowledgeSearchResult[]>(
      env,
      "/v2/vectordb/entities/search",
      fallbackPayload
    );
    const list = Array.isArray(data) ? data : [];
    return applyDocDiversityCap(list, limit, 2);
  }
}

export async function upsertMemoryRecords(
  env: Env,
  records: MemoryRecord[]
): Promise<void> {
  if (records.length === 0) return;
  await zillizPost(env, "/v2/vectordb/entities/upsert", {
    collectionName: "ai_memory",
    data: records,
  });
}

export async function searchMemoriesRaw(
  env: Env,
  queryVector: number[],
  options: {
    category?: string;
    scope?: string;
    includeArchived?: boolean;
    limit?: number;
  } = {}
): Promise<MemoryRecord[]> {
  const filters: string[] = [];
  if (!options.includeArchived) {
    filters.push(`status == "active"`);
  }
  if (options.category) {
    filters.push(`category == "${escapeFilterString(options.category)}"`);
  }
  if (options.scope) {
    filters.push(`scope == "${escapeFilterString(options.scope)}"`);
  }

  const payload: Record<string, unknown> = {
    collectionName: "ai_memory",
    data: [queryVector],
    annsField: "dense_vector",
    limit: options.limit ?? 30,
    outputFields: [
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
  };
  if (filters.length > 0) {
    payload.filter = filters.join(" && ");
  }

  const data = await zillizPost<MemoryRecord[]>(
    env,
    "/v2/vectordb/entities/search",
    payload
  );
  return Array.isArray(data) ? data : [];
}

export async function getMemoryById(
  env: Env,
  id: string
): Promise<MemoryRecord | null> {
  const data = await zillizPost<MemoryRecord[]>(
    env,
    "/v2/vectordb/entities/get",
    {
      collectionName: "ai_memory",
      id: [id],
      outputFields: [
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
  );
  if (!Array.isArray(data) || data.length === 0) return null;
  return data[0];
}

export async function pingZilliz(env: Env): Promise<{ ok: boolean; collections: string[] }> {
  const collections = await zillizPost<string[]>(
    env,
    "/v2/vectordb/collections/list",
    {}
  );
  // Touch both collections so Free tier stays active
  for (const name of ["personal_knowledge", "ai_memory"]) {
    if (Array.isArray(collections) && collections.includes(name)) {
      await zillizPost(env, "/v2/vectordb/collections/describe", {
        collectionName: name,
      });
    }
  }
  return { ok: true, collections: Array.isArray(collections) ? collections : [] };
}
