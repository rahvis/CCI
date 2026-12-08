"use client";

// Browser-side verification plumbing: fetches the evidence and the calibration table, keeps them per
// attested binding (so history from earlier service sessions stays verifiable), gets the attestation
// key set DIRECTLY from the attestation service (MAA allows cross-origin reads), and runs verifyAll.
//
// Honest scope: this code is delivered by the service under test. It checks that a response is
// consistent with the attestation evidence the page presents; the standalone verifier (tools/verify)
// is the authoritative check because its code and pinned registry do not come from the provider.
import type { JSONWebKeySet } from "jose";
import type { Table } from "./core";
import { verifyAll, type Evidence, type VerifyResult } from "./verify";
import type { ChatMessage } from "@/lib/chat/types";

interface Bundle {
  evidence: Evidence;
  table: Table;
}

const LS_KEY = "ccr-evidence-v1";
const MAX_BUNDLES = 6;
const mem = new Map<string, Bundle>();
const jwksMem = new Map<string, JSONWebKeySet | null>();

function readLs(): Record<string, Bundle> {
  try {
    return JSON.parse(window.localStorage.getItem(LS_KEY) ?? "{}");
  } catch {
    return {};
  }
}

function writeLs(m: Record<string, Bundle>): void {
  try {
    const keys = Object.keys(m);
    for (const k of keys.slice(0, Math.max(0, keys.length - MAX_BUNDLES))) delete m[k];
    window.localStorage.setItem(LS_KEY, JSON.stringify(m));
  } catch {
    /* storage can be unavailable (private mode / quota); verification still works for this tab */
  }
}

export async function fetchCurrentBundle(): Promise<Bundle | null> {
  try {
    const a = await (await fetch("/api/attestation", { cache: "no-store" })).json();
    if (!a?.evidence) return null;
    const tr = await fetch("/api/calibration", { cache: "no-store" });
    if (!tr.ok) return null;
    return { evidence: a.evidence as Evidence, table: JSON.parse(await tr.text()) as Table };
  } catch {
    return null;
  }
}

/** Call right after a response arrives: remembers the evidence + table of the session that produced it. */
export async function rememberBundle(binding: string): Promise<void> {
  if (mem.has(binding)) return;
  const b = await fetchCurrentBundle();
  if (!b || b.evidence.binding !== binding) return;
  mem.set(binding, b);
  const ls = readLs();
  ls[binding] = b;
  writeLs(ls);
}

export async function bundleFor(binding: string): Promise<Bundle | null> {
  const hit = mem.get(binding) ?? readLs()[binding];
  if (hit) {
    mem.set(binding, hit);
    return hit;
  }
  const b = await fetchCurrentBundle();
  if (b && b.evidence.binding === binding) {
    mem.set(binding, b);
    return b;
  }
  return null;
}

/** The browser only ever contacts Azure Attestation endpoints, never a URL merely named by the service. */
function isAttestationEndpoint(endpoint: string): boolean {
  try {
    const u = new URL(endpoint);
    return u.protocol === "https:" && u.hostname.endsWith(".attest.azure.net");
  } catch {
    return false;
  }
}

async function fetchJwks(endpoint: string): Promise<JSONWebKeySet | null> {
  if (jwksMem.has(endpoint)) return jwksMem.get(endpoint) ?? null;
  if (!isAttestationEndpoint(endpoint)) return null;
  try {
    const r = await fetch(`${endpoint}/certs`, { cache: "force-cache" });
    const j = r.ok ? ((await r.json()) as JSONWebKeySet) : null;
    jwksMem.set(endpoint, j);
    return j;
  } catch {
    jwksMem.set(endpoint, null);
    return null;
  }
}

const unavailable = (detail: string): VerifyResult => ({
  state: "yellow",
  view: null,
  checks: [{ id: "V0", label: "Evidence for this response's session", status: "warn", detail }],
});

export async function verifyMessage(msg: ChatMessage): Promise<VerifyResult | null> {
  if (!msg.ccr) return null;
  if (typeof crypto === "undefined" || !crypto.subtle) {
    return unavailable("this page is not a secure context (use https://): Web Crypto is unavailable");
  }
  const { certificate, signature } = msg.ccr;
  const b = await bundleFor(certificate.bind);
  if (!b) {
    return unavailable(
      "the evidence for the session that produced this response is no longer available (the service restarted); " +
        "verify the exported proof JSON with the standalone verifier",
    );
  }
  const jwks = b.evidence.maa_jwt ? await fetchJwks(b.evidence.maa_endpoint) : null;
  return verifyAll({
    cert: certificate,
    sig: signature,
    reply: msg.content,
    query: msg.query,
    evidence: b.evidence,
    table: b.table,
    jwks,
    jwksSource: jwks ? "maa" : "none",
    registry: null,
    registrySource: "none",
  });
}

/** Self-contained proof for the standalone verifier ("Copy full proof JSON"). */
export async function exportProof(msg: ChatMessage): Promise<string | null> {
  if (!msg.ccr) return null;
  const b = await bundleFor(msg.ccr.certificate.bind);
  return JSON.stringify(
    {
      v: "ccr-proof/1",
      certificate: msg.ccr.certificate,
      signature: msg.ccr.signature,
      query: msg.query ?? null,
      reply: msg.content,
      evidence: b?.evidence ?? null,
      table: b?.table ?? null,
    },
    null,
    1,
  );
}
