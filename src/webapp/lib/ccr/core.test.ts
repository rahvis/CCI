import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { canon } from "./canon";
import { buildTable, routeScores, tableRoot, toFixed, type Table } from "./core";
import { sha256Hex } from "./hash";
import { SPEC } from "./spec";
import { normalizeText } from "./text";

const parity = JSON.parse(readFileSync(new URL("./parity.json", import.meta.url), "utf8"));

test("canonical JSON and hashes match Python byte for byte", async () => {
  for (const v of parity.canon) {
    assert.equal(canon(v.value), v.canon);
    assert.equal(await sha256Hex(v.canon), v.sha256);
  }
});

test("canon rejects non-integers and undefined fields are skipped", () => {
  assert.throws(() => canon({ a: 0.5 }));
  assert.throws(() => canon({ a: NaN }));
  assert.equal(canon({ b: 1, a: undefined }), '{"b":1}');
});

test("text normalisation matches Python", () => {
  for (const t of parity.text) assert.equal(normalizeText(t.in), t.out);
});

test("fixed-point conversion matches Python (round half up)", () => {
  for (const f of parity.fixed) assert.equal(toFixed(f.x), f.fixed);
});

test("p-values, sets and decisions match the Python reference exactly", () => {
  assert.equal(SPEC.alpha_num / SPEC.alpha_den, SPEC.alpha);
  for (const r of parity.route) {
    const table: Table = buildTable(r.table, "t");
    const got = routeScores(table, r.s);
    assert.deepEqual(got.p.map((f) => [f.num, f.den]), r.p);
    assert.deepEqual(got.set, r.set);
    assert.equal(got.decision, r.decision);
    assert.equal(got.intent, r.intent);
  }
});

test("table root matches Python", async () => {
  for (const t of parity.table_root) assert.equal(await tableRoot(t.table), t.root);
});

test("conformal validity: per-intent miscoverage <= alpha on exchangeable data", () => {
  let seed = 12345;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 2 ** 32);
  const n = 20;
  let misses = 0;
  const trials = 20000;
  for (let t = 0; t < trials; t++) {
    const cal = Array.from({ length: n }, () => Math.floor(rnd() * 1e6)).sort((a, b) => a - b);
    const x = Math.floor(rnd() * 1e6);
    const table = buildTable([cal], "v");
    if (routeScores(table, [x]).decision === "escalate") misses++;
  }
  // P(escalate) = P(p <= alpha) <= alpha for a fresh exchangeable score
  assert.ok(misses / trials <= SPEC.alpha + 0.012, `escalation rate ${misses / trials}`);
});

test("menu shows the most plausible intents first and counts the rest", async () => {
  const { menuView } = await import("./core");
  const p = [0.3, 0.9, 0.5, 0.2, 0.15, 0.6, 0.45].map((x) => ({ num: x, den: 1 }));
  const m = menuView([0, 1, 2, 3, 4, 5, 6], p);
  assert.deepEqual(m.items, [1, 5, 2, 6, 0]);
  assert.equal(m.more, 2);
  assert.deepEqual(menuView([3, 4], p), { items: [3, 4], more: 0 });
});
