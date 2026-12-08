// Verification of one CCR response. Pure (no network): the caller supplies the evidence, the
// calibration table, the attestation key set and an optional pinned registry. The same module runs in
// the browser (convenience badge) and inside the standalone verifier (authoritative check).
//
// Checks (see the paper, Sec. IV-D):
//   V1  attestation token: Microsoft-signed, SEV-SNP, not debuggable, valid when the response was made
//   V2  binding: the hardware report data / runtime user-data carries sha256(cfg, pk, table root)
//   V3  the response was produced under exactly that configuration, table and key
//   S1  the response signature verifies under the attested key (never a key taken from the response)
//   V4  the calibration table hashes to the attested root
//   V5  p-values and the decision are RECOMPUTED here and equal what was displayed
//   V6  the configuration digest matches a pinned release
//   R1  the reply text and the query are the ones the certificate commits to
import { createLocalJWKSet, decodeJwt, jwtVerify, type JSONWebKeySet } from "jose";
import { canon } from "./canon";
import {
  bindingOf,
  certBytes,
  cfgDigest,
  fracToNumber,
  queryHash,
  routeScores,
  tableRoot,
  userDataHex,
  type Certificate,
  type Config,
  type Decision,
  type Table,
} from "./core";
import { hexToBytes, sha256Hex } from "./hash";
import { normalizeText } from "./text";

export interface Evidence {
  v: "ccr-evidence/1";
  binding_path: "hardware-user-data" | "maa-client-payload" | "none";
  maa_endpoint: string;
  maa_jwt: string | null;
  pk: string;
  config: Config;
  cfg: string;
  root: string;
  binding: string;
  issued_at?: number;
  expires_at?: number;
}

export interface Registry {
  v: "ccr-registry/1";
  issuers: string[];
  entries: { cfg: string; note?: string }[];
}

export type CheckStatus = "pass" | "warn" | "fail" | "info";
export interface Check {
  id: string;
  label: string;
  status: CheckStatus;
  detail: string;
}

export interface VerifyView {
  decision: Decision;
  set: number[];
  /** conformal p-value of every intent (recomputed locally) */
  p: number[];
  intent: number;
}

export interface VerifyResult {
  state: "green" | "yellow" | "red";
  checks: Check[];
  view: VerifyView | null;
}

export interface VerifyInput {
  cert: Certificate;
  sig: string;
  reply: string;
  query?: string;
  evidence: Evidence;
  table: Table;
  registry?: Registry | null;
  jwks?: JSONWebKeySet | null;
  /** "maa": fetched directly from the attestation service; "provider": relayed by the service under test */
  jwksSource?: "maa" | "provider" | "none";
  /** "pinned": the registry ships with the verifier (independent); "provider": relayed by the service */
  registrySource?: "pinned" | "provider" | "none";
}

const ok = (id: string, label: string, detail: string): Check => ({ id, label, status: "pass", detail });
const warn = (id: string, label: string, detail: string): Check => ({ id, label, status: "warn", detail });
const bad = (id: string, label: string, detail: string): Check => ({ id, label, status: "fail", detail });
const info = (id: string, label: string, detail: string): Check => ({ id, label, status: "info", detail });

export async function verifyEcdsa(pkHex: string, sigHex: string, bytes: Uint8Array): Promise<boolean> {
  try {
    const key = await crypto.subtle.importKey(
      "raw",
      hexToBytes(pkHex) as BufferSource,
      { name: "ECDSA", namedCurve: "P-256" },
      false,
      ["verify"],
    );
    return await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      key,
      hexToBytes(sigHex) as BufferSource,
      bytes as BufferSource,
    );
  } catch {
    return false;
  }
}

type Claims = Record<string, any>;

async function checkAttestation(
  ev: Evidence,
  ts: number,
  jwks: JSONWebKeySet | null | undefined,
  src: "maa" | "provider" | "none",
  registry: Registry | null | undefined,
): Promise<Check[]> {
  const out: Check[] = [];
  const L1 = "Attestation token (Azure MAA, AMD SEV-SNP)";
  const L2 = "Binding committed in the hardware report";
  if (!ev.maa_jwt) {
    out.push(warn("V1", L1, "no attestation token: not running inside a confidential VM"));
    out.push(warn("V2", L2, "nothing to check without an attestation token"));
    return out;
  }
  let claims: Claims;
  let sigVerified = false;
  try {
    claims = decodeJwt(ev.maa_jwt) as Claims;
  } catch (e) {
    out.push(bad("V1", L1, "attestation token is malformed"));
    out.push(bad("V2", L2, "attestation token is malformed"));
    return out;
  }
  let v1: Check | null = null;
  if (jwks) {
    try {
      await jwtVerify(ev.maa_jwt, createLocalJWKSet(jwks), {
        issuer: ev.maa_endpoint,
        algorithms: ["RS256"],
        currentDate: new Date(ts * 1000),
      });
      sigVerified = true;
    } catch (e) {
      v1 = bad("V1", L1, `token signature/time check failed: ${e instanceof Error ? e.message : String(e)}`);
    }
  }
  if (registry && registry.issuers.length > 0 && !registry.issuers.includes(ev.maa_endpoint)) {
    v1 = bad("V1", L1, `issuer ${ev.maa_endpoint} is not in the pinned registry`);
  }
  const tee: Claims = claims["x-ms-isolation-tee"] ?? {};
  const claimsOk =
    tee["x-ms-attestation-type"] === "sevsnpvm" &&
    tee["x-ms-compliance-status"] === "azure-compliant-cvm" &&
    tee["x-ms-sevsnpvm-is-debuggable"] === false;
  if (!v1) {
    if (!claimsOk) v1 = bad("V1", L1, "claims are not SEV-SNP / azure-compliant-cvm / non-debuggable");
    else if (!jwks) v1 = warn("V1", L1, "claims look right but the token signature could not be checked (no MAA keys)");
    else if (src !== "maa") v1 = warn("V1", L1, "signature verified with keys relayed by the service itself (not independent)");
    else v1 = ok("V1", L1, "signed by Microsoft MAA; SEV-SNP, azure-compliant-cvm, not debuggable");
  }
  out.push(v1);

  // V2: where did our binding end up?
  let v2: Check;
  if (ev.binding_path === "hardware-user-data") {
    const ud = String(tee["x-ms-runtime"]?.["user-data"] ?? "").toLowerCase();
    const want = userDataHex(ev.binding);
    if (ud === want) {
      const rd = String(tee["x-ms-sevsnpvm-reportdata"] ?? "").slice(0, 16);
      v2 = sigVerified
        ? ok("V2", L2, `user-data in the SNP report data (REPORT_DATA ${rd}…) equals sha256(cfg, key, table root)`)
        : warn("V2", L2, "binding matches in the token claims, but the token signature was not verified");
    } else v2 = bad("V2", L2, "user-data in the attested report does not equal the claimed binding");
  } else if (ev.binding_path === "maa-client-payload") {
    const nonce = claims["x-ms-runtime"]?.["client-payload"]?.nonce;
    let dec = "";
    try {
      dec = typeof nonce === "string" ? atob(nonce) : "";
    } catch {
      dec = "";
    }
    v2 = dec === ev.binding
      ? warn("V2", L2, "binding is only in the MAA client-payload claim, not in the hardware REPORT_DATA")
      : bad("V2", L2, "client-payload nonce does not equal the claimed binding");
  } else v2 = warn("V2", L2, "no binding path recorded");
  out.push(v2);
  return out;
}

export async function verifyAll(inp: VerifyInput): Promise<VerifyResult> {
  const { cert, sig, reply, query, evidence: ev, table } = inp;
  const checks: Check[] = [];
  checks.push(...(await checkAttestation(ev, cert.ts, inp.jwks, inp.jwksSource ?? "none", inp.registry)));

  // V3 + S1: the response is bound to this key, configuration and table.
  const binding = await bindingOf(ev.pk, ev.cfg, ev.root);
  const sameSession = binding === ev.binding && cert.bind === ev.binding && cert.cfg === ev.cfg && cert.root === ev.root;
  checks.push(
    sameSession
      ? ok("V3", "Response bound to the attested key, configuration and table", `binding ${ev.binding.slice(0, 16)}…`)
      : bad("V3", "Response bound to the attested key, configuration and table", "certificate, evidence and binding disagree"),
  );
  const sigOk = await verifyEcdsa(ev.pk, sig, certBytes(cert));
  checks.push(
    sigOk
      ? ok("S1", "Response signature (ECDSA P-256) under the attested key", "valid")
      : bad("S1", "Response signature (ECDSA P-256) under the attested key", "invalid"),
  );

  // V4: table integrity.
  const root = await tableRoot(table);
  checks.push(
    root === ev.root
      ? ok("V4", "Calibration table matches the attested root", `${table.intents.reduce((a, t) => a + t.n, 0)} calibration scores`)
      : bad("V4", "Calibration table matches the attested root", "table hash differs from the attested root"),
  );

  // V5: recompute p-values and the decision from the signed scores and the committed table.
  let view: VerifyView | null = null;
  try {
    const r = routeScores(table, cert.s);
    view = { decision: r.decision, set: r.set, p: r.p.map(fracToNumber), intent: r.intent };
    const same = r.decision === cert.decision && r.intent === cert.intent && canon(r.set) === canon(cert.set);
    checks.push(
      same
        ? ok("V5", "Decision recomputed locally from the signed scores", `${r.decision}, |C|=${r.set.length}`)
        : bad("V5", "Decision recomputed locally from the signed scores", "recomputed decision differs from the signed one"),
    );
  } catch (e) {
    checks.push(bad("V5", "Decision recomputed locally from the signed scores", e instanceof Error ? e.message : "error"));
  }

  // V6: configuration digest and pinned release. Only a registry that ships with the verifier is an
  // independent anchor; a registry relayed by the service under test is informational at best.
  const digest = await cfgDigest(ev.config);
  const L6 = "Configuration pinned to a release";
  if (digest !== ev.cfg) checks.push(bad("V6", L6, "configuration does not hash to the claimed digest"));
  else if (inp.registry && inp.registrySource === "pinned") {
    checks.push(
      inp.registry.entries.some((e) => e.cfg === ev.cfg)
        ? ok("V6", L6, `cfg ${ev.cfg.slice(0, 16)}… is a pinned release`)
        : bad("V6", L6, "configuration digest is not in the pinned registry"),
    );
  } else {
    checks.push(info("V6", L6, `cfg ${ev.cfg.slice(0, 16)}… (compare with the published release digest; the standalone verifier does this automatically)`));
  }

  // R1: reply and query.
  const replyOk = (await sha256Hex(reply)) === cert.reply_h;
  let queryOk = true;
  if (query !== undefined) queryOk = (await queryHash(cert.nonce, normalizeText(query))) === cert.qh;
  checks.push(
    replyOk && queryOk
      ? ok("R1", "Reply text and query are the ones the certificate commits to", query === undefined ? "reply checked" : "reply and query checked")
      : bad("R1", "Reply text and query are the ones the certificate commits to", replyOk ? "query hash mismatch" : "reply hash mismatch"),
  );

  const state = checks.some((c) => c.status === "fail") ? "red" : checks.some((c) => c.status === "warn") ? "yellow" : "green";
  return { state, checks, view };
}
