// Boot-time calibration ceremony. The service computes the conformal calibration table ITSELF, inside
// the confidential VM, from the WHOLE official CLINC150 val split of the known intents. There is no
// provider-supplied score file and no subset choice: a partial table is never served.
import { readFileSync } from "node:fs";
import path from "node:path";
import { sha256Hex } from "../hash";
import { buildTable, type Config, type Table } from "../core";
import { INTENT_LABELS } from "../intents";
import { normalizeText } from "../text";
import { scoreTrue } from "./scorer";

export interface CalResult {
  table: Table;
  pool: Config["pool"];
}

const CAL_DIR = process.env.CCR_CAL_DIR || path.join(process.cwd(), "calibration", "ccr");

export async function runCalibration(onProgress: (done: number, total: number) => void): Promise<CalResult> {
  const file = path.join(CAL_DIR, "cal_val.jsonl");
  const bytes = readFileSync(file);
  const tasksSha = await sha256Hex(new Uint8Array(bytes));
  const manifest = JSON.parse(readFileSync(path.join(CAL_DIR, "pool.json"), "utf8")) as {
    name: string;
    raw_sha256: string;
  };
  let rows = bytes
    .toString("utf8")
    .split("\n")
    .filter((l) => l.trim())
    .map((l) => JSON.parse(l) as { id: string; text: string; y: number });
  const limit = Number(process.env.CCR_CAL_LIMIT || 0);
  let poolName = manifest.name;
  if (limit > 0) {
    rows = rows.slice(0, limit); // development only: the digest then differs from every pinned release
    poolName = `${manifest.name}#DEV-LIMIT-${limit}`;
  }
  const K = INTENT_LABELS.length;
  const per: number[][] = Array.from({ length: K }, () => []);
  let done = 0;
  let next = 0;
  const worker = async () => {
    while (true) {
      const i = next++;
      if (i >= rows.length) return;
      const r = rows[i];
      if (!(r.y >= 0 && r.y < K)) throw new Error(`bad label in calibration record ${r.id}`);
      per[r.y].push(await scoreTrue(normalizeText(r.text), r.y));
      onProgress(++done, rows.length);
    }
  };
  await Promise.all(Array.from({ length: 3 }, worker));
  const table = buildTable(per, poolName);
  return {
    table,
    pool: { name: poolName, raw_sha256: manifest.raw_sha256, tasks_sha256: tasksSha, n_per_intent: table.intents.map((t) => t.n) },
  };
}
