export interface Env {
  AI: Ai;
  STATE_KV: KVNamespace;
  ZILLIZ_ENDPOINT: string;
  ZILLIZ_TOKEN: string;
  MCP_TOKEN: string;
  INGEST_TOKEN: string;
}

export interface KnowledgeChunkInput {
  id?: string;
  doc_id: string;
  chunk_index?: number;
  source_type: string;
  privacy_level?: string;
  chunk_type: "summary" | "detail";
  title: string;
  author?: string;
  source_url?: string;
  published_at?: number;
  ingested_at?: number;
  tags?: string[] | string;
  content_hash?: string;
  content: string;
  extra_meta?: Record<string, unknown>;
}

export interface KnowledgeSearchResult {
  id: string;
  doc_id: string;
  source_type: string;
  privacy_level: string;
  chunk_type: string;
  title: string;
  author: string;
  source_url: string;
  published_at: number;
  ingested_at: number;
  tags: string;
  content: string;
  extra_meta?: Record<string, unknown>;
  distance?: number;
}

export type MemoryCategory = "profile" | "preference" | "decision" | "project" | "temp";

export interface MemoryRecord {
  id: string;
  category: MemoryCategory | string;
  scope: string;
  importance: number;
  activation: number;
  access_count: number;
  created_at: number;
  updated_at: number;
  last_accessed_at: number;
  status: "active" | "archived" | string;
  content: string;
  source_client: string;
  dense_vector?: number[];
  distance?: number;
}

export interface RankedMemory {
  record: MemoryRecord;
  similarity: number;
  halfLifeDays: number;
  ageDays: number;
  decayedActivation: number;
  finalScore: number;
}

export interface SystemAlert {
  type: string;
  severity: "info" | "warning" | "error";
  message: string;
  updated_at: number;
  meta?: Record<string, unknown>;
}

export interface InboxItem {
  id: string;
  url: string;
  normalized_url: string;
  host: string;
  source_type: string;
  note?: string;
  raw_content?: string;
  created_at: number;
  status: "pending" | "consumed";
}

export interface JsonRpcRequest {
  jsonrpc: "2.0";
  id?: string | number | null;
  method: string;
  params?: Record<string, unknown>;
}

export interface JsonRpcResponse {
  jsonrpc: "2.0";
  id: string | number | null;
  result?: unknown;
  error?: {
    code: number;
    message: string;
    data?: unknown;
  };
}
