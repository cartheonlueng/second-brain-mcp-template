import { handleMcpRequest } from "./mcp";
import {
  clearAlert,
  deleteInboxItem,
  enqueueInboxItem,
  listAlerts,
  listInboxItems,
  setAlert,
} from "./state";
import type { Env, KnowledgeChunkInput, SystemAlert } from "./types";
import { pingZilliz, upsertKnowledgeChunks } from "./zilliz";

function timingSafeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
  if (ab.length !== bb.length) return false;
  let diff = 0;
  for (let i = 0; i < ab.length; i++) {
    diff |= ab[i] ^ bb[i];
  }
  return diff === 0;
}

function checkBearerToken(request: Request, expectedToken: string): boolean {
  if (!expectedToken) return false;
  const auth = request.headers.get("Authorization") || "";
  if (!auth.startsWith("Bearer ")) return false;
  const provided = auth.slice(7).trim();
  return timingSafeEqual(provided, expectedToken);
}

function withCors(resp: Response): Response {
  const headers = new Headers(resp.headers);
  headers.set("Access-Control-Allow-Origin", "*");
  headers.set("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS");
  headers.set(
    "Access-Control-Allow-Headers",
    "Authorization, Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version"
  );
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

export default {
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    if (request.method === "OPTIONS") {
      return withCors(new Response(null, { status: 204 }));
    }

    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    try {
      // Public liveness check (no secrets exposed)
      if (path === "/health" && request.method === "GET") {
        return withCors(
          Response.json({
            ok: true,
            service: "second-brain-mcp",
            timestamp: Math.floor(Date.now() / 1000),
          })
        );
      }

      // 1. Remote MCP Endpoint (Streamable HTTP)
      if (path === "/mcp") {
        if (!checkBearerToken(request, env.MCP_TOKEN)) {
          return withCors(Response.json({ error: "Unauthorized" }, { status: 401 }));
        }
        return withCors(await handleMcpRequest(request, env, ctx));
      }

      // All endpoints below require INGEST_TOKEN
      if (path === "/ingest" || path === "/inbox" || path.startsWith("/inbox/") || path === "/alerts" || path.startsWith("/alerts/")) {
        if (!checkBearerToken(request, env.INGEST_TOKEN)) {
          return withCors(Response.json({ error: "Unauthorized" }, { status: 401 }));
        }
      }

      // 2. Unified Knowledge Ingest Endpoint
      if (path === "/ingest" && request.method === "POST") {
        const body = (await request.json()) as { chunks?: KnowledgeChunkInput[] } | KnowledgeChunkInput;
        const chunks = Array.isArray((body as { chunks?: KnowledgeChunkInput[] }).chunks)
          ? (body as { chunks: KnowledgeChunkInput[] }).chunks
          : [body as KnowledgeChunkInput];

        if (chunks.length === 0 || !chunks[0]?.content || !chunks[0]?.doc_id) {
          return withCors(
            Response.json(
              { error: "Body must contain chunk(s) with doc_id and content" },
              { status: 400 }
            )
          );
        }

        const result = await upsertKnowledgeChunks(env, chunks);
        return withCors(Response.json({ ok: true, ...result }));
      }

      // 3. Mobile Inbox Queue Endpoints (supports JSON, plain text, form-urlencoded, and ?url= query)
      if (path === "/inbox" && request.method === "POST") {
        const contentType = (request.headers.get("Content-Type") || "").toLowerCase();
        const rawBody = await request.text();
        let rawInput = (url.searchParams.get("url") || "").trim();
        let noteInput: string | undefined;
        let rawContentInput: string | undefined;

        if (!rawInput && rawBody.trim()) {
          if (contentType.includes("application/x-www-form-urlencoded")) {
            const params = new URLSearchParams(rawBody);
            rawInput = (params.get("url") || params.get("text") || rawBody).trim();
            noteInput = params.get("note") || undefined;
            rawContentInput = params.get("raw_content") || undefined;
          } else {
            try {
              const parsed = JSON.parse(rawBody) as {
                url?: string;
                text?: string;
                note?: string;
                raw_content?: string;
              };
              if (parsed && typeof parsed === "object") {
                rawInput = String(parsed.url || parsed.text || "").trim();
                noteInput = parsed.note ? String(parsed.note) : undefined;
                rawContentInput = parsed.raw_content ? String(parsed.raw_content) : undefined;
              } else {
                rawInput = rawBody.trim();
              }
            } catch {
              // Treat non-JSON body as plain text containing a URL
              rawInput = rawBody.trim();
            }
          }
        }

        const urlMatch = rawInput.match(/https?:\/\/[^\s"'<>]+/i);
        const extractedUrl = urlMatch ? urlMatch[0].replace(/[),.;!?，。；！？]+$/, "") : "";
        if (!extractedUrl) {
          return withCors(
            Response.json(
              {
                error: "Valid http(s) url is required",
                debug: {
                  content_type: contentType || "(empty)",
                  body_length: rawBody.length,
                  body_preview: rawBody.slice(0, 120),
                },
              },
              { status: 400 }
            )
          );
        }
        // Guardrail: reject accidentally pasted self-Worker curl snippets to avoid storing secrets in KV
        try {
          if (new URL(extractedUrl).hostname.toLowerCase() === url.hostname.toLowerCase()) {
            return withCors(
              Response.json(
                { error: "Self Worker URL rejected to prevent accidental token leakage" },
                { status: 400 }
              )
            );
          }
        } catch {
          return withCors(
            Response.json({ error: "Invalid URL format" }, { status: 400 })
          );
        }
        const extraNote =
          noteInput?.trim() ||
          (rawInput !== extractedUrl ? rawInput.replace(extractedUrl, "").trim() : undefined);
        const res = await enqueueInboxItem(env, {
          url: extractedUrl,
          note: extraNote || undefined,
          raw_content: rawContentInput,
        });
        return withCors(
          Response.json({
            ok: true,
            deduplicated: res.deduplicated,
            new_channel_alerted: res.newChannelAlerted,
            item: res.item,
          })
        );
      }

      if (path === "/inbox" && request.method === "GET") {
        const items = await listInboxItems(env);
        return withCors(Response.json({ ok: true, count: items.length, items }));
      }

      if (path.startsWith("/inbox/") && request.method === "DELETE") {
        const id = decodeURIComponent(path.slice("/inbox/".length));
        await deleteInboxItem(env, id);
        return withCors(Response.json({ ok: true, deleted: id }));
      }

      // 4. System Alerts Endpoints (used by GitHub Actions / local scripts)
      if (path === "/alerts" && request.method === "GET") {
        const alerts = await listAlerts(env);
        return withCors(Response.json({ ok: true, alerts }));
      }

      if (path === "/alerts" && request.method === "POST") {
        const body = (await request.json()) as Partial<SystemAlert>;
        if (!body.type || !body.message) {
          return withCors(
            Response.json({ error: "type and message are required" }, { status: 400 })
          );
        }
        await setAlert(env, {
          type: body.type,
          severity: body.severity ?? "warning",
          message: body.message,
          updated_at: Math.floor(Date.now() / 1000),
          meta: body.meta,
        });
        return withCors(Response.json({ ok: true, type: body.type }));
      }

      if (path.startsWith("/alerts/") && request.method === "DELETE") {
        const type = decodeURIComponent(path.slice("/alerts/".length));
        await clearAlert(env, type);
        return withCors(Response.json({ ok: true, cleared: type }));
      }

      return withCors(Response.json({ error: "Not Found" }, { status: 404 }));
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      return withCors(Response.json({ error: message }, { status: 500 }));
    }
  },

  async scheduled(_controller: ScheduledController, env: Env, _ctx: ExecutionContext): Promise<void> {
    try {
      const res = await pingZilliz(env);
      console.log("Zilliz keepalive OK:", JSON.stringify(res));
      await clearAlert(env, "zilliz_keepalive_failed");
    } catch (err) {
      console.error("Zilliz keepalive failed:", err);
      await setAlert(env, {
        type: "zilliz_keepalive_failed",
        severity: "error",
        message: `每日 Zilliz 保活检查失败：${err instanceof Error ? err.message : String(err)}`,
        updated_at: Math.floor(Date.now() / 1000),
      });
    }
  },
} satisfies ExportedHandler<Env>;
