// Shared types for the chat protocol (hand-authored SSE frames, see lib/sse.ts).
import type { Certificate } from "@/lib/ccr/core";

export type ChatRole = "user" | "assistant";

/** What the enclave returns with every response: the signed certificate. Everything the UI shows
 *  (decision, p-values, badge) is recomputed from it in the browser; nothing is taken on trust. */
export interface CcrProof {
  certificate: Certificate;
  signature: string;
}

export interface ChatMessage {
  id: string;
  role: ChatRole;
  content: string;
  createdAt: number;
  /** the user's raw text for an assistant message (needed to check the query hash) */
  query?: string;
  ccr?: CcrProof;
  error?: string;
  /** legacy fields from earlier deployments: tolerated when loading old history, never rendered */
  conformalPrediction?: unknown;
  confidentialProof?: unknown;
}

export interface ChatSession {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: ChatMessage[];
  eProcess?: unknown;
}

export interface ChatRequestBody {
  message: string;
  nonce: string;
  history?: { role: ChatRole; content: string }[];
}
