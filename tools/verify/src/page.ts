// Offline single-file verifier page: paste an exported proof, get the same checks. Registry pinned at build time.
import { verifyAll, type Registry } from "../../../src/webapp/lib/ccr/verify";
import pinned from "../registry.json";

const $ = (id: string) => document.getElementById(id) as HTMLElement;
const ICON: Record<string, string> = { pass: "✅", warn: "⚠️", fail: "❌", info: "ℹ️" };

async function run() {
  const out = $("out");
  out.textContent = "checking…";
  try {
    const proof = JSON.parse(($("proof") as HTMLTextAreaElement).value);
    if (proof.v !== "ccr-proof/1" || !proof.evidence || !proof.table) throw new Error("not a complete ccr-proof/1 export");
    let jwks = null;
    if (proof.evidence.maa_jwt && (pinned as Registry).issuers.includes(proof.evidence.maa_endpoint)) {   // never contact a URL named only by the proof
      try { const r = await fetch(`${proof.evidence.maa_endpoint}/certs`); if (r.ok) jwks = await r.json(); } catch { /* V1 reports it */ }
    }
    const res = await verifyAll({
      cert: proof.certificate, sig: proof.signature, reply: proof.reply, query: proof.query ?? undefined,
      evidence: proof.evidence, table: proof.table, registry: pinned as Registry, registrySource: "pinned",
      jwks, jwksSource: jwks ? "maa" : "none",
    });
    out.innerHTML = "";
    const h = document.createElement("h2");
    h.textContent = `Result: ${res.state.toUpperCase()}` + (res.view ? ` · decision ${res.view.decision}` : "");
    out.appendChild(h);
    for (const c of res.checks) {
      const d = document.createElement("div");
      d.className = "c";
      d.textContent = `${ICON[c.status]} ${c.id} ${c.label} — ${c.detail}`;
      out.appendChild(d);
    }
  } catch (e) {
    out.textContent = `error: ${e instanceof Error ? e.message : String(e)}`;
  }
}
$("go").addEventListener("click", run);
