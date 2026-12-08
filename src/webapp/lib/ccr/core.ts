// Pure, dependency-free core of the certified conformal router (no Node-only APIs, so the very same
// code runs in the service, in the browser and in the standalone verifier).
//
//   score  s(x,y) = mean log P(x | generic) - mean log P(x | intent y)         (nonconformity)
//   p-value p_y(x) = (1 + #{i in intent-y calibration scores : s_i >= s(x,y)}) / (n_y + 1)
//   router C(x) = {y : p_y(x) > alpha}; empty -> escalate, one -> answer, several -> clarify
//
// All scores are fixed-point integers (spec.fixed_point_scale) and all comparisons are exact integer
// arithmetic, so there is no floating-point ambiguity between languages or machines.
import { canon, utf8 } from "./canon";
import { sha256Hex } from "./hash";
import { SPEC } from "./spec";

export type Decision = "answer" | "clarify" | "escalate";
export const SCALE = SPEC.fixed_point_scale;

/** floor(x*SCALE + 1/2): identical in Python (math.floor) and JS, unlike round-half-even. */
export const toFixed = (x: number): number => Math.floor(x * SCALE + 0.5);

/** s(x,y) in fixed point from the summed token log-probs of the query under the generic and the intent prompt. */
export const llrMeanFixed = (sumGeneric: number, sumIntent: number, nTok: number): number =>
  toFixed((sumGeneric - sumIntent) / nTok);

export interface Table {
  v: "ccr-table/1";
  scale: number;
  score: string;
  pool: string;
  /** one ascending array of fixed-point calibration scores per intent (index = intent id) */
  intents: { n: number; s: number[] }[];
}

export function buildTable(perIntent: number[][], pool: string): Table {
  return {
    v: "ccr-table/1",
    scale: SCALE,
    score: SPEC.score,
    pool,
    intents: perIntent.map((a) => {
      const s = [...a].sort((x, y) => x - y);
      return { n: s.length, s };
    }),
  };
}

export const tableRoot = (t: Table): Promise<string> => sha256Hex(canon(t));

/** index of the first element >= x in an ascending array */
export function lowerBound(a: number[], x: number): number {
  let lo = 0;
  let hi = a.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (a[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export interface Frac {
  num: number;
  den: number;
}

/** conservative conformal p-value as an exact fraction */
export function pvalue(sortedCal: number[], s: number): Frac {
  const n = sortedCal.length;
  return { num: 1 + (n - lowerBound(sortedCal, s)), den: n + 1 };
}

/** p > alpha  <=>  num * alpha_den > den * alpha_num (exact) */
export const inSetFrac = (p: Frac): boolean => p.num * SPEC.alpha_den > p.den * SPEC.alpha_num;

export interface Routed {
  p: Frac[];
  set: number[];
  decision: Decision;
  /** the routed intent for an answer, otherwise -1 */
  intent: number;
}

export function routeScores(table: Table, s: number[]): Routed {
  if (s.length !== table.intents.length) throw new Error("score vector length does not match the table");
  const p = s.map((v, y) => pvalue(table.intents[y].s, v));
  const set = p.map((q, y) => (inSetFrac(q) ? y : -1)).filter((y) => y >= 0);
  const decision: Decision = set.length === 0 ? "escalate" : set.length === 1 ? "answer" : "clarify";
  return { p, set, decision, intent: decision === "answer" ? set[0] : -1 };
}

export const fracToNumber = (p: Frac): number => p.num / p.den;

/** What a clarify card lists: the menu_max most plausible intents and how many more remain in the set.
 *  The coverage guarantee refers to the FULL set; the truncation is cosmetic. */
export function menuView(set: number[], p: Frac[]): { items: number[]; more: number } {
  const ordered = [...set].sort((a, b) => fracToNumber(p[b]) - fracToNumber(p[a]) || a - b);
  return { items: ordered.slice(0, SPEC.menu_max), more: Math.max(0, ordered.length - SPEC.menu_max) };
}

// ------------------------------------------------------------------------------------------------
// Certificate, configuration and binding
// ------------------------------------------------------------------------------------------------

export interface Certificate {
  v: "ccr/1";
  /** client-chosen request nonce (hex): freshness + query binding */
  nonce: string;
  /** sha256(nonce "\n" normalised query) */
  qh: string;
  /** s(x,y) in fixed point for every intent */
  s: number[];
  decision: Decision;
  set: number[];
  intent: number;
  /** sha256 of the reply text shown to the user */
  reply_h: string;
  /** configuration digest, table root and attested binding this response was produced under */
  cfg: string;
  root: string;
  bind: string;
  ts: number;
}

export const certBytes = (c: Certificate): Uint8Array => utf8(canon(c));
export const queryHash = (nonce: string, normalizedQuery: string): Promise<string> =>
  sha256Hex(`${nonce}\n${normalizedQuery}`);

export interface Config {
  v: "ccr-config/1";
  spec: {
    version: string;
    alpha_num: number;
    alpha_den: number;
    score: string;
    prompt_head: string;
    prompt_joiner: string;
    generic_label: string;
    scale: number;
    menu_max: number;
  };
  model: { id: string; revision: string; weights_sha256: string; served_name: string; dtype: string };
  vllm: string;
  intents_sha256: string;
  pool: { name: string; raw_sha256: string; tasks_sha256: string; n_per_intent: number[] };
  code: { git_tree: string };
}

export const configSpec = (): Config["spec"] => ({
  version: SPEC.version,
  alpha_num: SPEC.alpha_num,
  alpha_den: SPEC.alpha_den,
  score: SPEC.score,
  prompt_head: SPEC.prompt.head,
  prompt_joiner: SPEC.prompt.joiner,
  generic_label: SPEC.generic_label,
  scale: SPEC.fixed_point_scale,
  menu_max: SPEC.menu_max,
});

export const cfgDigest = (c: Config): Promise<string> => sha256Hex(canon(c));

/** The value written to the hardware: what the AMD-signed report (via MAA) commits to. */
export const bindingOf = (pk: string, cfg: string, root: string): Promise<string> =>
  sha256Hex(canon({ cfg, pk, root }));

/** 64-byte vTPM user-data: the 32-byte binding followed by 32 zero bytes. Lower-case hex. */
export const userDataHex = (binding: string): string => binding + "0".repeat(64);
