// Optional audit of the calibration pool against the public dataset: is the table really built from
// the WHOLE official CLINC150 validation split of the known intents (nothing selected)?
import { canon } from "../../../src/webapp/lib/ccr/canon";
import { sha256Hex } from "../../../src/webapp/lib/ccr/hash";
import { INTENTS } from "../../../src/webapp/lib/ccr/intents";
import type { Evidence } from "../../../src/webapp/lib/ccr/verify";

export interface AuditResult {
  ok: boolean;
  lines: string[];
}

/** `rawText` is the content of the official clinc/oos-eval data_full.json. */
export async function auditPool(ev: Evidence, rawText: string, rawBytes: Uint8Array): Promise<AuditResult> {
  const lines: string[] = [];
  let ok = true;
  const rawSha = await sha256Hex(rawBytes);
  if (rawSha !== ev.config.pool.raw_sha256) {
    ok = false;
    lines.push(`dataset file hash ${rawSha.slice(0, 16)}… differs from the pool's raw_sha256 ${ev.config.pool.raw_sha256.slice(0, 16)}…`);
  } else lines.push("dataset file hash equals the pool's raw_sha256");
  const intentsSha = await sha256Hex(canon(INTENTS));
  if (intentsSha !== ev.config.intents_sha256) {
    ok = false;
    lines.push("intent list in the configuration is not the one bundled with this verifier");
  } else lines.push("intent list equals the bundled 50 known intents");
  const val: [string, string][] = JSON.parse(rawText).val;
  const count = new Map<string, number>();
  for (const [, intent] of val) count.set(intent, (count.get(intent) ?? 0) + 1);
  const official = INTENTS.map((i) => count.get(i.name) ?? 0);
  const same = official.length === ev.config.pool.n_per_intent.length && official.every((n, i) => n === ev.config.pool.n_per_intent[i]);
  if (!same) {
    ok = false;
    lines.push("per-intent calibration counts differ from the official validation split");
  } else lines.push(`per-intent counts equal the whole official validation split (${official.reduce((a, b) => a + b, 0)} queries, ${official[0]} per intent)`);
  return { ok, lines };
}
