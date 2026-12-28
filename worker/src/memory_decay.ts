import type { MemoryRecord, RankedMemory } from "./types";

/**
 * Temporal recall & reinforcement model inspired by Yuuyuko-uu/dsh-fish-memory:
 *   H = BASE_HALF_LIFE_DAYS * (1 + 2 * I) * categoryMult
 *   A(t) = A_0 * 2^(-deltaDays / H)
 *   P = similarity * (W_BASE + W_ACTIVATION * A(t) + W_IMPORTANCE * I)
 */

export const BASE_HALF_LIFE_DAYS = 30;
export const W_BASE = 0.4;
export const W_ACTIVATION = 0.35;
export const W_IMPORTANCE = 0.25;

export const MAX_ACTIVATION = 2.0;
export const RECALL_ACTIVATION_BOOST = 0.3;
export const DEDUP_SIMILARITY_THRESHOLD = 0.9;

const CATEGORY_MULTIPLIERS: Record<string, number> = {
  profile: 6.0,
  preference: 6.0,
  decision: 2.5,
  project: 1.0,
  temp: 0.25,
};

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0.5;
  return Math.max(0, Math.min(1, value));
}

export function getCategoryMultiplier(category: string): number {
  return CATEGORY_MULTIPLIERS[category] ?? 1.0;
}

export function computeHalfLifeDays(importance: number, category: string): number {
  const imp = clamp01(importance);
  return BASE_HALF_LIFE_DAYS * (1 + 2 * imp) * getCategoryMultiplier(category);
}

export function computeDecayedActivation(
  activation: number,
  lastAccessedAtSec: number,
  nowSec: number,
  halfLifeDays: number
): { ageDays: number; decayedActivation: number } {
  const safeA0 = Number.isFinite(activation) && activation > 0 ? activation : 1.0;
  const ageDays = Math.max(0, (nowSec - lastAccessedAtSec) / 86400);
  const decayedActivation = safeA0 * Math.pow(2, -ageDays / Math.max(1, halfLifeDays));
  return { ageDays, decayedActivation };
}

export function scoreAndRankMemories(
  candidates: MemoryRecord[],
  nowSec: number,
  topK: number
): RankedMemory[] {
  const ranked: RankedMemory[] = candidates.map((record) => {
    // Zilliz COSINE distance in REST v2 is cosine similarity in [-1, 1] (higher is closer)
    const similarity = Math.max(0, Number(record.distance ?? 0));
    const importance = clamp01(record.importance);
    const halfLifeDays = computeHalfLifeDays(importance, record.category);
    const lastTs = record.last_accessed_at || record.updated_at || record.created_at || nowSec;
    const { ageDays, decayedActivation } = computeDecayedActivation(
      record.activation,
      lastTs,
      nowSec,
      halfLifeDays
    );
    const finalScore =
      similarity * (W_BASE + W_ACTIVATION * decayedActivation + W_IMPORTANCE * importance);

    return {
      record,
      similarity,
      halfLifeDays,
      ageDays,
      decayedActivation,
      finalScore,
    };
  });

  ranked.sort((a, b) => b.finalScore - a.finalScore);
  return ranked.slice(0, topK);
}

export function buildReinforcedRecord(
  item: RankedMemory,
  nowSec: number
): MemoryRecord {
  const nextActivation = Math.min(
    MAX_ACTIVATION,
    Number((item.decayedActivation + RECALL_ACTIVATION_BOOST).toFixed(4))
  );
  return {
    id: item.record.id,
    category: item.record.category,
    scope: item.record.scope,
    importance: clamp01(item.record.importance),
    activation: nextActivation,
    access_count: (item.record.access_count || 0) + 1,
    created_at: item.record.created_at,
    updated_at: item.record.updated_at,
    last_accessed_at: nowSec,
    status: item.record.status,
    content: item.record.content,
    source_client: item.record.source_client,
    dense_vector: item.record.dense_vector,
  };
}
