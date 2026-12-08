// Teacher-forced intent scoring against the local vLLM server (Gemma-3-1B-it, CPU).
// The prompt layout, span extraction and chunking mirror CIL/src/scripts/ccr_scorer.py so that the
// live service and the offline experiments compute the same numbers.
import { llrMeanFixed } from "../core";
import { INTENT_LABELS } from "../intents";
import { SPEC } from "../spec";

export const VLLM_COMPLETIONS_URL = process.env.VLLM_COMPLETIONS_URL || "http://127.0.0.1:8000/v1/completions";
export const VLLM_MODEL = process.env.VLLM_MODEL || "gemma-1b";
export const K = INTENT_LABELS.length;
export const LABELS: string[] = [...INTENT_LABELS, SPEC.generic_label];
const CHUNK = 8;
const PARALLEL = 3;

export interface PromptSpan {
  prompt: string;
  spanStart: number;
}

export function buildPrompt(label: string, query: string): PromptSpan {
  const head = SPEC.prompt.head.replace("{label}", label);
  return { prompt: head + SPEC.prompt.joiner + query, spanStart: head.length };
}

/** Sum of token log-probs over the scored span (the query tokens) and their count; throws on any misalignment. */
export function spanLogprob(
  tokens: string[],
  tokenLogprobs: (number | null)[],
  prompt: string,
  spanStart: number,
): { sum: number; n: number } {
  let toks = tokens;
  let lps = tokenLogprobs;
  if (toks.length !== lps.length) throw new Error("tokens and token_logprobs differ in length");
  if (toks.length > 0 && toks[0] === "<bos>") {
    toks = toks.slice(1);
    lps = lps.slice(1);
  }
  if (toks.join("") !== prompt) throw new Error("token strings do not reproduce the prompt");
  let pos = 0;
  let start = -1;
  for (let i = 0; i < toks.length; i++) {
    if (pos === spanStart) {
      start = i;
      break;
    }
    if (pos > spanStart) break;
    pos += toks[i].length;
  }
  if (start < 0) throw new Error("no token boundary at the span start");
  const seg = lps.slice(start);
  if (seg.length === 0) throw new Error("empty scored span");
  let sum = 0;
  for (const v of seg) {
    if (v === null || v === undefined) throw new Error("missing log-prob inside the scored span");
    sum += v;
  }
  return { sum, n: seg.length };
}

async function postPrompts(prompts: string[]): Promise<{ tokens: string[]; token_logprobs: (number | null)[] }[]> {
  const resp = await fetch(VLLM_COMPLETIONS_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: VLLM_MODEL, prompt: prompts, max_tokens: 0, echo: true, logprobs: 1 }),
    signal: AbortSignal.timeout(600_000),
  });
  if (!resp.ok) throw new Error(`vLLM /v1/completions ${resp.status}: ${(await resp.text()).slice(0, 200)}`);
  const data = await resp.json();
  const choices = [...data.choices].sort((a: any, b: any) => a.index - b.index);
  if (choices.length !== prompts.length) throw new Error("vLLM returned a different number of choices than prompts");
  return choices.map((c: any) => c.logprobs);
}

async function mapLimit<T, R>(items: T[], limit: number, fn: (x: T, i: number) => Promise<R>): Promise<R[]> {
  const out: R[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (true) {
      const i = next++;
      if (i >= items.length) return;
      out[i] = await fn(items[i], i);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return out;
}

export async function scorePrompts(items: PromptSpan[]): Promise<{ sum: number; n: number }[]> {
  const chunks: PromptSpan[][] = [];
  for (let i = 0; i < items.length; i += CHUNK) chunks.push(items.slice(i, i + CHUNK));
  const results = await mapLimit(chunks, PARALLEL, async (ch) => {
    let lastErr: unknown;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const lps = await postPrompts(ch.map((c) => c.prompt));
        return lps.map((lp, j) => spanLogprob(lp.tokens, lp.token_logprobs, ch[j].prompt, ch[j].spanStart));
      } catch (e) {
        lastErr = e;
        await new Promise((r) => setTimeout(r, 1500 * (attempt + 1) ** 2));
      }
    }
    throw lastErr;
  });
  return results.flat();
}

/** Fixed-point nonconformity s(x,y) for every intent (query must already be normalised). */
export async function scoreQuery(query: string): Promise<{ s: number[]; nTok: number }> {
  const res = await scorePrompts(LABELS.map((l) => buildPrompt(l, query)));
  const nTok = res[0].n;
  if (!res.every((r) => r.n === nTok)) throw new Error("scored span length differs across candidates");
  const g = res[K].sum;
  return { s: INTENT_LABELS.map((_, y) => llrMeanFixed(g, res[y].sum, nTok)), nTok };
}

/** Calibration point: only the true intent and the generic prompt are scored. */
export async function scoreTrue(query: string, y: number): Promise<number> {
  const [a, g] = await scorePrompts([buildPrompt(INTENT_LABELS[y], query), buildPrompt(SPEC.generic_label, query)]);
  if (a.n !== g.n) throw new Error("scored span length differs between intent and generic prompt");
  return llrMeanFixed(g.sum, a.sum, a.n);
}
