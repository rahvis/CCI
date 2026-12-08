// Smoke test of the BUILT standalone verifier: an honest proof must exit 0, tampered ones must not.
//   npm run build:verifier && npm run test:verifier
import { spawnSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import assert from "node:assert/strict";
import { world } from "../lib/ccr/testing";

async function main() {
  const dir = mkdtempSync(path.join(tmpdir(), "ccr-verify-"));
  const cli = path.resolve(__dirname, "../../../tools/verify/dist/ccr-verify.mjs");
  const w = await world();
  const proof = { v: "ccr-proof/1", certificate: w.input.cert, signature: w.input.sig, query: w.input.query, reply: w.input.reply, evidence: w.input.evidence, table: w.input.table };
  const write = (n: string, o: unknown) => { const p = path.join(dir, n); writeFileSync(p, JSON.stringify(o)); return p; };
  const jwks = write("jwks.json", w.jwks);
  const reg = write("reg.json", { v: "ccr-registry/1", issuers: [w.input.evidence.maa_endpoint], entries: [{ cfg: w.input.evidence.cfg }] });
  const run = (file: string, registry = reg) => spawnSync("node", [cli, file, "--jwks", jwks, "--registry", registry], { encoding: "utf8" });

  const ok = run(write("ok.json", proof));
  assert.equal(ok.status, 0, ok.stdout + ok.stderr);
  assert.match(ok.stdout, /result: GREEN/);

  const tampered = run(write("bad.json", { ...proof, certificate: { ...proof.certificate, s: [9_000_000, ...proof.certificate.s.slice(1)] } }));
  assert.equal(tampered.status, 1);
  assert.match(tampered.stdout, /FAIL/);

  const unpinned = run(write("unpinned.json", proof), write("empty.json", { v: "ccr-registry/1", issuers: [], entries: [] }));
  assert.equal(unpinned.status, 1);
  assert.match(unpinned.stdout, /not in the pinned registry/);

  const noEvidence = run(write("noev.json", { ...proof, evidence: null }));
  assert.equal(noEvidence.status, 2);
  console.log("standalone verifier smoke test: ok");

}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
