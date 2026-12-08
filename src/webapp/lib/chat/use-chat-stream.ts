"use client";

import type { CcrProof, ChatRole } from "@/lib/chat/types";

// Hand-rolled fetch + ReadableStream SSE client. The server emits `status`, `token`, `proof`, `done`
// and `error` frames; the `proof` frame carries the signed certificate.

export type ChatStreamEvent =
  | { type: "status"; phase: string }
  | { type: "token"; text: string }
  | { type: "proof"; proof: CcrProof }
  | { type: "done"; tokens: number; elapsedSeconds: number; tokensPerSecond: number | null }
  | { type: "error"; error: string };

export function randomNonce(): string {
  const b = new Uint8Array(16);
  crypto.getRandomValues(b);
  return Array.from(b)
    .map((x) => x.toString(16).padStart(2, "0"))
    .join("");
}

export async function* streamChat(
  message: string,
  history: { role: ChatRole; content: string }[],
): AsyncGenerator<ChatStreamEvent> {
  const nonce = randomNonce();
  let resp: Response;
  try {
    resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, nonce, history }),
    });
  } catch (err) {
    yield { type: "error", error: err instanceof Error ? err.message : "network error" };
    return;
  }
  if (!resp.ok || !resp.body) {
    yield { type: "error", error: `HTTP ${resp.status}` };
    return;
  }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      const lines = frame.split("\n");
      const eventLine = lines.find((l) => l.startsWith("event: "));
      const dataLine = lines.find((l) => l.startsWith("data: "));
      if (!eventLine || !dataLine) continue;
      const event = eventLine.slice(7).trim();
      let data: any;
      try {
        data = JSON.parse(dataLine.slice(6));
      } catch {
        continue;
      }
      if (event === "status") yield { type: "status", phase: String(data.phase) };
      else if (event === "token" && typeof data.t === "string") yield { type: "token", text: data.t };
      else if (event === "proof") {
        const cert = data?.certificate;
        // A replayed response carries someone else's nonce: refuse it here, before anything is shown as verified.
        if (!cert || cert.nonce !== nonce) yield { type: "error", error: "response does not carry this request's nonce" };
        else yield { type: "proof", proof: { certificate: cert, signature: String(data.signature) } };
      } else if (event === "done")
        yield { type: "done", tokens: data.tokens, elapsedSeconds: data.elapsed_seconds, tokensPerSecond: data.tokens_per_second };
      else if (event === "error") yield { type: "error", error: String(data.error) };
    }
  }
}
