import {
  DEDUP_SIMILARITY_THRESHOLD,
  buildReinforcedRecord,
  clamp01,
  scoreAndRankMemories,
} from "./memory_decay";
import { clearAlert, formatSystemNotice, listAlerts } from "./state";
import type {
  Env,
  JsonRpcRequest,
  JsonRpcResponse,
  MemoryRecord,
} from "./types";
import {
  embedTexts,
  getMemoryById,
  hybridSearchKnowledge,
  searchMemoriesRaw,
  sha256Hex,
  upsertKnowledgeChunks,
  upsertMemoryRecords,
} from "./zilliz";

const SUPPORTED_PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"];

const TOOLS_DEFINITION = [
  {
    name: "search_knowledge",
    description:
      "在个人云端知识库（微信公众号文章、B 站视频笔记、收藏文档）中执行 Dense + BM25 混合检索。回答涉及用户看过/收藏过的资料时优先调用，并在回答中附上返回的原文链接或 B 站精确时间戳链接。",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "自然语言检索问题或关键词" },
        source_type: {
          type: "string",
          description: "可选，按来源过滤：bilibili / wechat / web",
        },
        author: { type: "string", description: "可选，按 UP 主或公众号名称过滤" },
        chunk_type: {
          type: "string",
          enum: ["summary", "detail"],
          description: "可选，summary 仅搜摘要卡，detail 仅搜细节章节",
        },
        top_k: {
          type: "integer",
          minimum: 1,
          maximum: 20,
          default: 6,
          description: "返回条数，默认 6",
        },
      },
      required: ["query"],
    },
  },
  {
    name: "save_knowledge",
    description:
      "将对话中整理好的总结、笔记或外部资料直接写入个人知识库（personal_knowledge）。",
    inputSchema: {
      type: "object",
      properties: {
        title: { type: "string", description: "文档标题" },
        content: { type: "string", description: "Markdown 正文内容" },
        source_type: {
          type: "string",
          default: "note",
          description: "来源类型：note / wechat / bilibili / web",
        },
        chunk_type: {
          type: "string",
          enum: ["summary", "detail"],
          default: "summary",
        },
        source_url: { type: "string", description: "可选，原始出处链接" },
        author: { type: "string", description: "可选，作者/UP主/公众号名" },
        tags: {
          type: "array",
          items: { type: "string" },
          description: "可选，主题标签列表",
        },
      },
      required: ["title", "content"],
    },
  },
  {
    name: "search_memory",
    description:
      "检索跨设备长期记忆（ai_memory）。融合语义相似度与基于时间半衰期的活跃度重排（dsh-fish-memory 模型），并自动强化被召回记忆的活跃度。遇到用户个人偏好、设备环境、既往项目决策时先调用此工具。",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "要回忆的主题、偏好或上下文" },
        category: {
          type: "string",
          enum: ["profile", "preference", "decision", "project", "temp"],
          description: "可选，按记忆分类过滤",
        },
        scope: {
          type: "string",
          description: "可选，按作用域过滤（如 global 或 project:xxx）",
        },
        top_k: {
          type: "integer",
          minimum: 1,
          maximum: 15,
          default: 5,
          description: "返回条数，默认 5",
        },
      },
      required: ["query"],
    },
  },
  {
    name: "save_memory",
    description:
      "写入一条原子化的跨设备长期记忆。仅记录跨会话有长期价值的事实（个人背景、稳定偏好、关键决策、阶段性项目状态），不要记录一次性琐碎对话。内置相似度 > 0.90 防重拦截。",
    inputSchema: {
      type: "object",
      properties: {
        content: {
          type: "string",
          description: "精炼、原子化的事实陈述（第三人称或清晰主语）",
        },
        category: {
          type: "string",
          enum: ["profile", "preference", "decision", "project", "temp"],
          default: "preference",
          description:
            "profile/preference(极慢衰减) / decision(慢衰减) / project(中衰减) / temp(快速自然淡出)",
        },
        scope: {
          type: "string",
          default: "global",
          description: "global 或 project:<name>",
        },
        importance: {
          type: "number",
          minimum: 0,
          maximum: 1,
          default: 0.6,
          description: "重要度 0.0~1.0（普通0.3 / 较重要0.6 / 核心0.9）",
        },
        source_client: {
          type: "string",
          default: "mcp-client",
          description: "写入客户端标识",
        },
      },
      required: ["content"],
    },
  },
  {
    name: "update_memory",
    description:
      "更新一条已有记忆的内容、重要度、分类或作用域（用于纠错或更新过时的项目状态/偏好），并刷新其时间活跃度。",
    inputSchema: {
      type: "object",
      properties: {
        memory_id: { type: "string", description: "要更新的记忆 ID" },
        new_content: { type: "string", description: "更新后的记忆内容" },
        category: {
          type: "string",
          enum: ["profile", "preference", "decision", "project", "temp"],
        },
        scope: { type: "string" },
        importance: { type: "number", minimum: 0, maximum: 1 },
      },
      required: ["memory_id", "new_content"],
    },
  },
  {
    name: "delete_memory",
    description: "软归档一条失效或错误的记忆（将 status 标记为 archived，不再参与召回）。",
    inputSchema: {
      type: "object",
      properties: {
        memory_id: { type: "string", description: "要归档的记忆 ID" },
      },
      required: ["memory_id"],
    },
  },
  {
    name: "manage_alerts",
    description:
      "查看或清除系统运维告警（如 bili_cookie_expired、new_channel_detected、raw_backlog_high、need_local_pending）。",
    inputSchema: {
      type: "object",
      properties: {
        action: {
          type: "string",
          enum: ["list", "clear"],
          default: "list",
        },
        alert_type: {
          type: "string",
          description: "当 action=clear 时必填，要清除的告警类型名",
        },
      },
      required: ["action"],
    },
  },
];

function toolTextResult(text: string, isError = false) {
  return {
    content: [{ type: "text", text }],
    ...(isError ? { isError: true } : {}),
  };
}

async function handleToolCall(
  env: Env,
  ctx: ExecutionContext,
  name: string,
  args: Record<string, unknown>
) {
  const nowSec = Math.floor(Date.now() / 1000);

  // Attach unread system alerts onto read-path responses so local agent notices effortlessly
  const attachNoticeIfNeeded = async (baseText: string): Promise<string> => {
    try {
      const alerts = await listAlerts(env);
      return baseText + formatSystemNotice(alerts);
    } catch {
      return baseText;
    }
  };

  switch (name) {
    case "search_knowledge": {
      const query = String(args.query ?? "").trim();
      if (!query) return toolTextResult("参数错误：query 不能为空。", true);

      const results = await hybridSearchKnowledge(env, {
        query,
        source_type: args.source_type ? String(args.source_type) : undefined,
        author: args.author ? String(args.author) : undefined,
        chunk_type: args.chunk_type ? String(args.chunk_type) : undefined,
        top_k: args.top_k ? Number(args.top_k) : 6,
      });

      if (results.length === 0) {
        return toolTextResult(await attachNoticeIfNeeded("未在个人知识库中检索到相关内容。"));
      }

      const formatted = results
        .map((r, i) => {
          const metaLine = [
            `来源: ${r.source_type}`,
            r.author ? `作者: ${r.author}` : "",
            `类型: ${r.chunk_type}`,
            r.tags ? `标签: ${r.tags}` : "",
          ]
            .filter(Boolean)
            .join(" | ");
          const urlLine = r.source_url ? `\n链接: ${r.source_url}` : "";
          return `### [${i + 1}] ${r.title}\n${metaLine}${urlLine}\n\n${r.content}`;
        })
        .join("\n\n---\n\n");

      return toolTextResult(await attachNoticeIfNeeded(formatted));
    }

    case "save_knowledge": {
      const title = String(args.title ?? "").trim();
      const content = String(args.content ?? "").trim();
      if (!title || !content) {
        return toolTextResult("参数错误：title 和 content 均不能为空。", true);
      }

      const sourceType = String(args.source_type ?? "note");
      const chunkType = args.chunk_type === "detail" ? "detail" : "summary";
      const sourceUrl = args.source_url ? String(args.source_url) : "";
      const author = args.author ? String(args.author) : "";
      const tags = Array.isArray(args.tags) ? args.tags.map(String) : [];

      const docHash = (await sha256Hex(`${sourceType}:${title}:${sourceUrl}`)).slice(0, 16);
      const docId = `${sourceType}_${docHash}`;

      const res = await upsertKnowledgeChunks(env, [
        {
          doc_id: docId,
          chunk_index: 0,
          source_type: sourceType,
          chunk_type: chunkType,
          title,
          author,
          source_url: sourceUrl,
          tags,
          content,
        },
      ]);

      return toolTextResult(`已写入个人知识库：doc_id=${docId}，切片 ID=${res.ids.join(", ")}`);
    }

    case "search_memory": {
      const query = String(args.query ?? "").trim();
      if (!query) return toolTextResult("参数错误：query 不能为空。", true);

      const topK = Math.max(1, Math.min(15, Number(args.top_k ?? 5)));
      const [queryVector] = await embedTexts(env, [query]);
      const rawCandidates = await searchMemoriesRaw(env, queryVector, {
        category: args.category ? String(args.category) : undefined,
        scope: args.scope ? String(args.scope) : undefined,
        limit: 30,
      });

      if (rawCandidates.length === 0) {
        return toolTextResult(await attachNoticeIfNeeded("长期记忆库中暂无匹配记录。"));
      }

      const ranked = scoreAndRankMemories(rawCandidates, nowSec, topK);

      // Asynchronously reinforce recalled memories (refresh last_accessed_at, access_count, activation)
      const reinforced = ranked
        .filter((item) => Array.isArray(item.record.dense_vector) && item.record.dense_vector.length === 1024)
        .map((item) => buildReinforcedRecord(item, nowSec));
      if (reinforced.length > 0) {
        ctx.waitUntil(
          upsertMemoryRecords(env, reinforced).catch((err) =>
            console.error("Failed to reinforce recalled memories:", err)
          )
        );
      }

      const formatted = ranked
        .map((item, i) => {
          const r = item.record;
          const updatedDate = new Date((r.updated_at || r.created_at) * 1000)
            .toISOString()
            .slice(0, 10);
          return (
            `${i + 1}. [id=${r.id}] (${r.category} | scope=${r.scope} | imp=${r.importance.toFixed(2)} | ` +
            `score=${item.finalScore.toFixed(3)} [sim=${item.similarity.toFixed(3)}, act=${item.decayedActivation.toFixed(2)}, ` +
            `halfLife=${Math.round(item.halfLifeDays)}d, age=${item.ageDays.toFixed(1)}d] | updated=${updatedDate})\n` +
            `   ${r.content}`
          );
        })
        .join("\n\n");

      return toolTextResult(await attachNoticeIfNeeded(formatted));
    }

    case "save_memory": {
      const content = String(args.content ?? "").trim();
      if (!content) return toolTextResult("参数错误：content 不能为空。", true);

      const category = String(args.category ?? "preference");
      const scope = String(args.scope ?? "global");
      const importance = clamp01(Number(args.importance ?? 0.6));
      const sourceClient = String(args.source_client ?? "mcp-client");

      const [vector] = await embedTexts(env, [content]);

      // Dedup check against existing active memories
      const nearby = await searchMemoriesRaw(env, vector, { limit: 3 });
      const duplicate = nearby.find(
        (m) => Number(m.distance ?? 0) >= DEDUP_SIMILARITY_THRESHOLD
      );
      if (duplicate) {
        // Refresh existing memory's timestamp & activation instead of inserting a duplicate
        if (Array.isArray(duplicate.dense_vector) && duplicate.dense_vector.length === 1024) {
          ctx.waitUntil(
            upsertMemoryRecords(env, [
              {
                ...duplicate,
                last_accessed_at: nowSec,
                access_count: (duplicate.access_count || 0) + 1,
                activation: Math.min(2.0, (duplicate.activation || 1.0) + 0.2),
              },
            ]).catch((err) => console.error("Failed to refresh duplicate memory:", err))
          );
        }
        return toolTextResult(
          `检测到高度相似的已有记忆（相似度=${Number(duplicate.distance ?? 0).toFixed(3)}），已自动跳过重复写入并刷新原记忆活跃度。\n` +
            `已有记忆 id=${duplicate.id}：${duplicate.content}\n` +
            `如需修改内容，请调用 update_memory(memory_id="${duplicate.id}", new_content=...)。`
        );
      }

      const newRecord: MemoryRecord = {
        id: crypto.randomUUID(),
        category,
        scope,
        importance,
        activation: 1.0,
        access_count: 1,
        created_at: nowSec,
        updated_at: nowSec,
        last_accessed_at: nowSec,
        status: "active",
        content: content.slice(0, 16000),
        source_client: sourceClient.slice(0, 60),
        dense_vector: vector,
      };

      await upsertMemoryRecords(env, [newRecord]);
      return toolTextResult(
        `长期记忆已保存：id=${newRecord.id} (category=${category}, scope=${scope}, importance=${importance})`
      );
    }

    case "update_memory": {
      const memoryId = String(args.memory_id ?? "").trim();
      const newContent = String(args.new_content ?? "").trim();
      if (!memoryId || !newContent) {
        return toolTextResult("参数错误：memory_id 和 new_content 均不能为空。", true);
      }

      const existing = await getMemoryById(env, memoryId);
      if (!existing) {
        return toolTextResult(`未找到 id=${memoryId} 的记忆。`, true);
      }

      const [newVector] = await embedTexts(env, [newContent]);
      const updated: MemoryRecord = {
        ...existing,
        content: newContent.slice(0, 16000),
        category: args.category ? String(args.category) : existing.category,
        scope: args.scope ? String(args.scope) : existing.scope,
        importance:
          args.importance !== undefined
            ? clamp01(Number(args.importance))
            : existing.importance,
        activation: Math.max(1.0, existing.activation || 1.0),
        updated_at: nowSec,
        last_accessed_at: nowSec,
        status: "active",
        dense_vector: newVector,
      };

      await upsertMemoryRecords(env, [updated]);
      return toolTextResult(`记忆已更新：id=${memoryId}`);
    }

    case "delete_memory": {
      const memoryId = String(args.memory_id ?? "").trim();
      if (!memoryId) return toolTextResult("参数错误：memory_id 不能为空。", true);

      const existing = await getMemoryById(env, memoryId);
      if (!existing) {
        return toolTextResult(`未找到 id=${memoryId} 的记忆。`, true);
      }

      await upsertMemoryRecords(env, [
        {
          ...existing,
          status: "archived",
          updated_at: nowSec,
        },
      ]);
      return toolTextResult(`记忆已软归档（archived）：id=${memoryId}`);
    }

    case "manage_alerts": {
      const action = String(args.action ?? "list");
      if (action === "clear") {
        const alertType = String(args.alert_type ?? "").trim();
        if (!alertType) {
          return toolTextResult("参数错误：action=clear 时必须提供 alert_type。", true);
        }
        await clearAlert(env, alertType);
        return toolTextResult(`已清除系统告警：${alertType}`);
      }
      const alerts = await listAlerts(env);
      if (alerts.length === 0) {
        return toolTextResult("当前没有任何待处理的系统告警，系统状态正常。");
      }
      return toolTextResult(
        alerts
          .map(
            (a) =>
              `- [${a.type}] (${a.severity}) ${a.message} (updated=${new Date(a.updated_at * 1000).toISOString()})`
          )
          .join("\n")
      );
    }

    default:
      return toolTextResult(`未知工具：${name}`, true);
  }
}

async function processSingleRpc(
  env: Env,
  ctx: ExecutionContext,
  msg: JsonRpcRequest
): Promise<JsonRpcResponse | null> {
  // Notifications have no id -> no JSON-RPC response body
  const isNotification = msg.id === undefined;

  if (msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
    if (isNotification) return null;
    return {
      jsonrpc: "2.0",
      id: msg.id ?? null,
      error: { code: -32600, message: "Invalid JSON-RPC Request" },
    };
  }

  if (msg.method.startsWith("notifications/")) {
    return null;
  }

  try {
    switch (msg.method) {
      case "initialize": {
        const clientVersion = String(msg.params?.protocolVersion ?? "");
        const negotiated = SUPPORTED_PROTOCOL_VERSIONS.includes(clientVersion)
          ? clientVersion
          : SUPPORTED_PROTOCOL_VERSIONS[0];
        return {
          jsonrpc: "2.0",
          id: msg.id ?? null,
          result: {
            protocolVersion: negotiated,
            capabilities: {
              tools: { listChanged: false },
            },
            serverInfo: {
              name: "second-brain-mcp",
              version: "1.0.0",
            },
          },
        };
      }

      case "ping":
        return { jsonrpc: "2.0", id: msg.id ?? null, result: {} };

      case "tools/list":
        return {
          jsonrpc: "2.0",
          id: msg.id ?? null,
          result: { tools: TOOLS_DEFINITION },
        };

      case "tools/call": {
        const toolName = String(msg.params?.name ?? "");
        const toolArgs = (msg.params?.arguments ?? {}) as Record<string, unknown>;
        const result = await handleToolCall(env, ctx, toolName, toolArgs);
        return {
          jsonrpc: "2.0",
          id: msg.id ?? null,
          result,
        };
      }

      default:
        if (isNotification) return null;
        return {
          jsonrpc: "2.0",
          id: msg.id ?? null,
          error: { code: -32601, message: `Method not found: ${msg.method}` },
        };
    }
  } catch (err) {
    if (isNotification) return null;
    const message = err instanceof Error ? err.message : String(err);
    return {
      jsonrpc: "2.0",
      id: msg.id ?? null,
      error: { code: -32603, message: `Internal error: ${message}` },
    };
  }
}

export async function handleMcpRequest(
  request: Request,
  env: Env,
  ctx: ExecutionContext
): Promise<Response> {
  if (request.method === "GET") {
    // Stateless Streamable HTTP server does not open unsolicited SSE streams
    return new Response("Method Not Allowed (stateless Streamable HTTP MCP)", {
      status: 405,
      headers: { Allow: "POST, DELETE, OPTIONS" },
    });
  }

  if (request.method === "DELETE") {
    return new Response(null, { status: 200 });
  }

  if (request.method !== "POST") {
    return new Response("Method Not Allowed", { status: 405 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return Response.json(
      {
        jsonrpc: "2.0",
        id: null,
        error: { code: -32700, message: "Parse error: invalid JSON" },
      },
      { status: 400 }
    );
  }

  const accept = request.headers.get("Accept") || "";
  const preferSseOnly =
    accept.includes("text/event-stream") && !accept.includes("application/json");

  const formatResponse = (payload: unknown): Response => {
    if (preferSseOnly) {
      return new Response(`event: message\ndata: ${JSON.stringify(payload)}\n\n`, {
        status: 200,
        headers: {
          "Content-Type": "text/event-stream; charset=utf-8",
          "Cache-Control": "no-cache",
        },
      });
    }
    return Response.json(payload, { status: 200 });
  };

  if (Array.isArray(body)) {
    const responses = (
      await Promise.all(body.map((item) => processSingleRpc(env, ctx, item as JsonRpcRequest)))
    ).filter((r): r is JsonRpcResponse => r !== null);

    if (responses.length === 0) {
      return new Response(null, { status: 202 });
    }
    return formatResponse(responses);
  }

  const response = await processSingleRpc(env, ctx, body as JsonRpcRequest);
  if (response === null) {
    return new Response(null, { status: 202 });
  }
  return formatResponse(response);
}
