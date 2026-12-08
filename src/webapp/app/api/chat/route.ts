export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { sseFrame } from "@/lib/sse";
import { certBytes, queryHash, routeScores, type Certificate } from "@/lib/ccr/core";
import { sha256Hex } from "@/lib/ccr/hash";
import { INTENTS } from "@/lib/ccr/intents";
import { scoreQuery } from "@/lib/ccr/server/scorer";
import { CLARIFY_TEXT, ESCALATE_TEXT, streamReply } from "@/lib/ccr/server/reply";
import { signBytes } from "@/lib/ccr/server/session";
import { getState, initCcr } from "@/lib/ccr/server/state";
import { normalizeText } from "@/lib/ccr/text";

const encoder = new TextEncoder();
const MAX_QUERY_CHARS = 400;
const g = globalThis as unknown as { __ccrInFlight?: number };

export async function POST(req: Request) {
  let body: { message?: unknown; nonce?: unknown };
  try {
    body = await req.json();
  } catch {
    return new Response(sseFrame("error", { error: "invalid JSON body" }), {
      status: 400,
      headers: { "Content-Type": "text/event-stream" },
    });
  }
  const message = typeof body.message === "string" ? normalizeText(body.message) : "";
  const nonce = typeof body.nonce === "string" ? body.nonce : "";

  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      const send = (event: string, data: unknown) => controller.enqueue(encoder.encode(sseFrame(event, data)));
      const fail = (error: string) => {
        send("error", { error });
        controller.close();
      };
      void initCcr();
      const st = getState();
      if (!message || message.length > MAX_QUERY_CHARS) return fail(`message must be 1-${MAX_QUERY_CHARS} characters`);
      if (!/^[0-9a-f]{32}$/.test(nonce)) return fail("missing or malformed request nonce");
      if (st.phase === "calibrating" || st.phase === "starting") {
        return fail(`The router is calibrating inside the enclave (${st.done}/${st.total || "…"}). Please retry in a few minutes.`);
      }
      if (st.phase !== "ready" || !st.table) return fail(`The router is unavailable: ${st.error ?? st.phase}`);
      if ((g.__ccrInFlight ?? 0) >= 2) return fail("The router is busy scoring another request; please retry in a moment.");
      g.__ccrInFlight = (g.__ccrInFlight ?? 0) + 1;
      const t0 = Date.now();
      try {
        send("status", { phase: "scoring" });
        const { s } = await scoreQuery(message);
        const routed = routeScores(st.table, s);
        send("status", { phase: "routed", decision: routed.decision });

        let reply = "";
        if (routed.decision === "answer") {
          for await (const piece of streamReply(routed.intent, message)) {
            reply += piece;
            send("token", { t: piece });
          }
          if (!reply.trim()) {
            reply = `Routed to "${INTENTS[routed.intent].label}".`;
            send("token", { t: reply });
          }
        } else {
          reply = routed.decision === "clarify" ? CLARIFY_TEXT : ESCALATE_TEXT;
          send("token", { t: reply });
        }

        const cert: Certificate = {
          v: "ccr/1",
          nonce,
          qh: await queryHash(nonce, message),
          s,
          decision: routed.decision,
          set: routed.set,
          intent: routed.intent,
          reply_h: await sha256Hex(reply),
          cfg: st.cfg as string,
          root: st.root as string,
          bind: st.binding as string,
          ts: Math.floor(Date.now() / 1000),
        };
        send("proof", { certificate: cert, signature: signBytes(st.key, certBytes(cert)) });
        const elapsed = (Date.now() - t0) / 1000;
        const tokens = reply.split(/\s+/).filter(Boolean).length;
        send("done", {
          tokens,
          elapsed_seconds: Math.round(elapsed * 10) / 10,
          tokens_per_second: elapsed > 0 ? Math.round((tokens / elapsed) * 100) / 100 : null,
        });
        controller.close();
      } catch (err) {
        fail(err instanceof Error ? err.message : String(err));
      } finally {
        g.__ccrInFlight = Math.max(0, (g.__ccrInFlight ?? 1) - 1);
      }
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    },
  });
}
