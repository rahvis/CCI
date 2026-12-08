// Short intent-conditioned reply, generated only for ANSWER outcomes. The reply is not part of the
// statistical guarantee (the routing is); its hash is nevertheless committed in the certificate.
import { readSSELines } from "@/lib/vllm/stream";
import { INTENTS, domainName } from "../intents";
import { VLLM_MODEL } from "./scorer";

const VLLM_CHAT_URL = process.env.VLLM_CHAT_URL || "http://127.0.0.1:8000/v1/chat/completions";

export const ESCALATE_TEXT =
  "I can't route this request reliably, so I'm handing it to a human agent rather than guessing.";
export const CLARIFY_TEXT = "I want to be sure I help with the right thing. Could you tell me which of these you mean?";

export async function* streamReply(intent: number, query: string): AsyncGenerator<string> {
  const it = INTENTS[intent];
  const system =
    `You are a concise customer-support assistant. The user's request was routed to the intent "${it.label}" ` +
    `in the "${domainName(it.domain)}" area. In at most two short sentences, acknowledge the request and say ` +
    `what you will do next. Do not invent account data, numbers, dates or policies.`;
  const resp = await fetch(VLLM_CHAT_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model: VLLM_MODEL,
      messages: [
        { role: "system", content: system },
        { role: "user", content: query },
      ],
      max_tokens: 48,
      temperature: 0.2,
      stream: true,
    }),
  });
  if (!resp.ok || !resp.body) throw new Error(`vLLM chat ${resp.status}`);
  for await (const line of readSSELines(resp)) {
    if (!line.startsWith("data: ")) continue;
    const chunk = line.slice(6).trim();
    if (chunk === "[DONE]") break;
    if (!chunk) continue;
    try {
      const piece = JSON.parse(chunk)?.choices?.[0]?.delta?.content;
      if (typeof piece === "string" && piece) yield piece;
    } catch {
      /* ignore malformed frames */
    }
  }
}
