// End-to-end test on any machine: mock vLLM -> built service (calibration ceremony, router, certificate) -> standalone verifier.
//   npm run build && npm run build:verifier && npm run test:e2e
import { spawn, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";

const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const standalone = path.join(root, ".next", "standalone");
const verifier = path.resolve(root, "../../tools/verify/dist/ccr-verify.mjs");
const mockServer = path.resolve(root, "../../tools/mock-vllm/server.mjs");
if (!existsSync(standalone)) throw new Error("run `npm run build` first");
for (const d of ["calibration", "public"]) cpSync(path.join(root, d), path.join(standalone, d), { recursive: true });
cpSync(path.join(root, ".next", "static"), path.join(standalone, ".next", "static"), { recursive: true });

const MOCK = 18123;
const PORT = 3123;
const base = `http://127.0.0.1:${PORT}`;
const kids = [];
const run = (cmd, args, opts) => { const k = spawn(cmd, args, { stdio: "ignore", ...opts }); kids.push(k); return k; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function chat(q) {
  const nonce = randomBytes(16).toString("hex");
  const r = await fetch(`${base}/api/chat`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: q, nonce }) });
  const text = await r.text();
  const frames = text.split("\n\n").filter(Boolean).map((f) => ({ ev: /event: (.*)/.exec(f)[1], data: JSON.parse(/data: (.*)/.exec(f)[1]) }));
  const reply = frames.filter((f) => f.ev === "token").map((f) => f.data.t).join("");
  const proof = frames.find((f) => f.ev === "proof")?.data;
  const err = frames.find((f) => f.ev === "error")?.data?.error;
  return { nonce, reply, proof, err };
}

try {
  run(process.execPath, [mockServer, String(MOCK), path.join(root, "calibration", "ccr", "cal_val.jsonl")]);   // the mock's domain vocabulary = the served bank's
  run(process.execPath, ["server.js"], {
    cwd: standalone,
    env: { ...process.env, PORT: String(PORT), HOSTNAME: "127.0.0.1", NODE_ENV: "production", ATTESTATION_BIN: "/nonexistent",
      VLLM_COMPLETIONS_URL: `http://127.0.0.1:${MOCK}/v1/completions`, VLLM_CHAT_URL: `http://127.0.0.1:${MOCK}/v1/chat/completions`, CCR_CODE_TREE: "e2e" },
  });
  let att;
  for (let i = 0; i < 120; i++) {
    await sleep(500);
    try { att = await (await fetch(`${base}/api/attestation`)).json(); if (att.phase === "ready") break; if (att.phase === "error") throw new Error(att.error); } catch (e) { if (i > 100) throw e; }
  }
  assert.equal(att.phase, "ready", "service did not become ready");
  assert.equal(att.evidence.binding_path, "none", "no TEE here, so no hardware binding may be claimed");
  const table = JSON.parse(await (await fetch(`${base}/api/calibration`)).text());
  assert.equal(table.intents.length, 15);
  assert.ok(table.intents.every((t) => t.n === 20), "calibration is the whole official split: 20 per intent");

  const dir = mkdtempSync(path.join(tmpdir(), "ccr-e2e-"));
  const reg = path.join(dir, "reg.json");
  writeFileSync(reg, JSON.stringify({ v: "ccr-registry/1", issuers: ["https://sharedeus2.eus2.attest.azure.net"], entries: [{ cfg: att.evidence.cfg }] }));
  // bank-agnostic: two in-scope requests (calibration texts of two different intents of the served bank) and one clearly unrelated one
  const cal = readFileSync(path.join(root, "calibration", "ccr", "cal_val.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l));
  const pick = (y) => cal.find((r) => r.y === y).text;
  const queries = [pick(0), "what is the capital of mongolia", pick(5)];
  const decisions = [];
  for (const [i, q] of queries.entries()) {
    const r = await chat(q);
    assert.ok(r.proof, `no proof for "${q}": ${r.err}`);
    const c = r.proof.certificate;
    decisions.push(c.decision);
    assert.equal(c.nonce, r.nonce);
    assert.ok(r.reply.length > 0);
    const file = path.join(dir, `p${i}.json`);
    writeFileSync(file, JSON.stringify({ v: "ccr-proof/1", certificate: c, signature: r.proof.signature, query: q, reply: r.reply, evidence: att.evidence, table }));
    const v = spawnSync(process.execPath, [verifier, file, "--offline", "--registry", reg], { encoding: "utf8" });
    for (const id of ["V3", "S1", "V4", "V5", "V6", "R1"]) assert.match(v.stdout, new RegExp(`\\[OK  \\] ${id}`), `${id} did not pass for "${q}":\n${v.stdout}`);
    assert.match(v.stdout, /\[WARN\] V1/, "without a TEE V1 must warn, never pass");
    assert.notEqual(v.status, 0, "without a TEE the verifier must not report GREEN");
    if (i === 0) {
      const bad = JSON.parse(JSON.stringify(JSON.parse(await (await import("node:fs")).promises.readFile(file, "utf8"))));
      bad.certificate.s[0] += 12345;
      writeFileSync(file + ".bad", JSON.stringify(bad));
      const vb = spawnSync(process.execPath, [verifier, file + ".bad", "--offline", "--registry", reg], { encoding: "utf8" });
      assert.match(vb.stdout, /\[FAIL\]/);
      assert.match(vb.stdout, /result: RED/);
    }
  }
  console.log("decisions:", decisions.join(", "));
  assert.ok(new Set(decisions).size >= 2, "the mock should produce at least two different outcomes");
  // the service refuses malformed requests
  const bad = await fetch(`${base}/api/chat`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: "x", nonce: "short" }) });
  assert.match(await bad.text(), /nonce/);
  console.log("e2e (mock vLLM -> service -> standalone verifier): ok");
} finally {
  for (const k of kids) k.kill();
}
