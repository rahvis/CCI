// Standalone verifier for one exported CCR proof ("Copy full proof JSON" in the demo).
//   node ccr-verify.mjs proof.json [--jwks keys.json] [--registry reg.json] [--dataset data_full.json] [--offline]
// Exit code 0 only if every check passes (green). Its code and its pinned registry do not come from the service.
import { readFileSync } from "node:fs";
import type { JSONWebKeySet } from "jose";
import { verifyAll, type Registry } from "../../../src/webapp/lib/ccr/verify";
import { auditPool } from "./audit";
import pinned from "../registry.json";

const ICON = { pass: "OK  ", warn: "WARN", fail: "FAIL", info: "INFO" } as const;

async function main(): Promise<number> {
  const a = process.argv.slice(2);
  const valued = new Set(["--jwks", "--registry", "--dataset"]);
  const flag = (n: string) => { const i = a.indexOf(n); return i >= 0 ? a[i + 1] : undefined; };
  let file: string | undefined;
  for (let i = 0; i < a.length; i++) {
    if (valued.has(a[i])) i++;
    else if (!a[i].startsWith("--")) { file = a[i]; break; }
  }
  if (!file) {
    console.error("usage: ccr-verify proof.json [--jwks keys.json] [--registry reg.json] [--dataset data_full.json] [--offline]");
    return 2;
  }
  const proof = JSON.parse(readFileSync(file, "utf8"));
  if (proof.v !== "ccr-proof/1" || !proof.evidence || !proof.table) {
    console.error("not a complete ccr-proof/1 file (evidence and table are required; export it from the demo while the session is current)");
    return 2;
  }
  const registry: Registry = flag("--registry") ? JSON.parse(readFileSync(flag("--registry")!, "utf8")) : (pinned as Registry);
  let jwks: JSONWebKeySet | null = null;
  let src: "maa" | "none" = "none";
  if (proof.evidence.maa_jwt) {
    if (flag("--jwks")) { jwks = JSON.parse(readFileSync(flag("--jwks")!, "utf8")); src = "maa"; }
    else if (!a.includes("--offline") && registry.issuers.includes(proof.evidence.maa_endpoint)) {   // never contact a URL named only by the proof
      try {
        const r = await fetch(`${proof.evidence.maa_endpoint}/certs`);
        if (r.ok) { jwks = (await r.json()) as JSONWebKeySet; src = "maa"; }
      } catch { /* reported by V1 */ }
    }
  }
  const res = await verifyAll({
    cert: proof.certificate, sig: proof.signature, reply: proof.reply, query: proof.query ?? undefined,
    evidence: proof.evidence, table: proof.table, registry, registrySource: "pinned", jwks, jwksSource: src,
  });
  for (const c of res.checks) console.log(`[${ICON[c.status]}] ${c.id}  ${c.label}\n        ${c.detail}`);
  let auditOk = true;
  if (flag("--dataset")) {
    const bytes = readFileSync(flag("--dataset")!);
    const au = await auditPool(proof.evidence, bytes.toString("utf8"), new Uint8Array(bytes));
    auditOk = au.ok;
    console.log(`\npool audit (${au.ok ? "OK" : "FAIL"}):`);
    for (const l of au.lines) console.log(`  - ${l}`);
  }
  if (res.view) console.log(`\ndecision (recomputed): ${res.view.decision}${res.view.intent >= 0 ? `, intent #${res.view.intent}` : ""}, |C|=${res.view.set.length}`);
  console.log(`result: ${res.state.toUpperCase()}`);
  return res.state === "green" && auditOk ? 0 : 1;
}

main().then((c) => process.exit(c), (e) => { console.error(e); process.exit(2); });
