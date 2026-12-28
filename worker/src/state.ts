import type { Env, InboxItem, SystemAlert } from "./types";
import { sha256Hex } from "./zilliz";

const INBOX_PREFIX = "inbox:";
const ALERTS_KEY = "system_alerts_map";

const KNOWN_CHANNELS: Array<{ match: (host: string) => boolean; sourceType: string }> = [
  { match: (h) => h === "mp.weixin.qq.com", sourceType: "wechat" },
  {
    match: (h) =>
      h === "bilibili.com" || h.endsWith(".bilibili.com") || h === "b23.tv",
    sourceType: "bilibili",
  },
];

const TRACKING_PARAMS = new Set([
  "chksm",
  "scene",
  "subscene",
  "clicktime",
  "enterid",
  "sessionid",
  "ascene",
  "fasttmpl_type",
  "fasttmpl_fullversion",
  "fasttmpl_flag",
  "realreporttime",
  "poc_token",
  "spm_id_from",
  "vd_source",
  "share_source",
  "share_medium",
  "share_plat",
  "share_session_id",
  "share_tag",
  "share_times",
  "bbid",
  "ts",
  "from",
  "isappinstalled",
]);

export function normalizeUrl(rawUrl: string): {
  normalizedUrl: string;
  host: string;
  sourceType: string;
  isNewChannel: boolean;
} {
  const trimmed = rawUrl.trim();
  const parsed = new URL(trimmed);
  parsed.hash = "";

  for (const key of Array.from(parsed.searchParams.keys())) {
    if (TRACKING_PARAMS.has(key.toLowerCase()) || key.toLowerCase().startsWith("utm_")) {
      parsed.searchParams.delete(key);
    }
  }
  parsed.searchParams.sort();

  const host = parsed.hostname.toLowerCase();
  const matched = KNOWN_CHANNELS.find((c) => c.match(host));
  return {
    normalizedUrl: parsed.toString(),
    host,
    sourceType: matched ? matched.sourceType : "unknown",
    isNewChannel: !matched,
  };
}

export async function enqueueInboxItem(
  env: Env,
  input: { url: string; note?: string; raw_content?: string }
): Promise<{ item: InboxItem; deduplicated: boolean; newChannelAlerted: boolean }> {
  const { normalizedUrl, host, sourceType, isNewChannel } = normalizeUrl(input.url);
  const id = (await sha256Hex(normalizedUrl)).slice(0, 24);
  const kvKey = `${INBOX_PREFIX}${id}`;

  const existing = await env.STATE_KV.get<InboxItem>(kvKey, "json");
  if (existing && existing.status === "pending") {
    return { item: existing, deduplicated: true, newChannelAlerted: false };
  }

  const item: InboxItem = {
    id,
    url: input.url.trim(),
    normalized_url: normalizedUrl,
    host,
    source_type: sourceType,
    note: input.note?.trim() || undefined,
    raw_content: input.raw_content?.trim() || undefined,
    created_at: Math.floor(Date.now() / 1000),
    status: "pending",
  };

  await env.STATE_KV.put(kvKey, JSON.stringify(item));

  let newChannelAlerted = false;
  if (isNewChannel) {
    await setAlert(env, {
      type: "new_channel_detected",
      severity: "info",
      message: `收件箱检测到新渠道域名 (${host})，链接已暂存。请确认是否接入该渠道解析规则，以及是否需要开启隐私分级策略。`,
      updated_at: Math.floor(Date.now() / 1000),
      meta: { host, sample_url: normalizedUrl },
    });
    newChannelAlerted = true;
  }

  return { item, deduplicated: false, newChannelAlerted };
}

export async function listInboxItems(env: Env): Promise<InboxItem[]> {
  const list = await env.STATE_KV.list({ prefix: INBOX_PREFIX, limit: 200 });
  const items = await Promise.all(
    list.keys.map((k) => env.STATE_KV.get<InboxItem>(k.name, "json"))
  );
  return items
    .filter((i): i is InboxItem => Boolean(i))
    .sort((a, b) => a.created_at - b.created_at);
}

export async function deleteInboxItem(env: Env, id: string): Promise<void> {
  await env.STATE_KV.delete(`${INBOX_PREFIX}${id}`);
}

export async function setAlert(env: Env, alert: SystemAlert): Promise<void> {
  const map = (await env.STATE_KV.get<Record<string, SystemAlert>>(ALERTS_KEY, "json")) ?? {};
  map[alert.type] = {
    ...alert,
    updated_at: alert.updated_at || Math.floor(Date.now() / 1000),
  };
  await env.STATE_KV.put(ALERTS_KEY, JSON.stringify(map));
}

export async function clearAlert(env: Env, type: string): Promise<void> {
  const map = (await env.STATE_KV.get<Record<string, SystemAlert>>(ALERTS_KEY, "json")) ?? {};
  if (type in map) {
    delete map[type];
    await env.STATE_KV.put(ALERTS_KEY, JSON.stringify(map));
  }
}

export async function listAlerts(env: Env): Promise<SystemAlert[]> {
  const map = (await env.STATE_KV.get<Record<string, SystemAlert>>(ALERTS_KEY, "json")) ?? {};
  return Object.values(map).sort((a, b) => b.updated_at - a.updated_at);
}

export function formatSystemNotice(alerts: SystemAlert[]): string {
  if (alerts.length === 0) return "";
  const lines = alerts.map((a) => `- [${a.type}] (${a.severity}): ${a.message}`);
  return `\n\n---\n[System Notice — 请在合适时机顺口提醒用户]\n${lines.join("\n")}`;
}
