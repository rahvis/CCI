// Test/fixture helper: builds a complete, internally consistent CCR world (key, table, evidence with a
// locally signed stand-in for the MAA token, signed certificate). Used by the unit tests and by
// scripts/test-verifier.ts. Never imported by the service.
import { exportJWK, generateKeyPair, SignJWT, type JSONWebKeySet } from "jose";
import { buildTable, bindingOf, certBytes, cfgDigest, configSpec, queryHash, routeScores, tableRoot, userDataHex, type Certificate, type Config } from "./core";
import { sha256Hex } from "./hash";
import { normalizeText } from "./text";
import { generateSessionKey, signBytes } from "./server/session";
import type { Evidence, VerifyInput } from "./verify";

export const ISS = "https://maa.example.test";

export async function world(path: "hardware-user-data" | "maa-client-payload" | "none" = "hardware-user-data") {
  const key = generateSessionKey();
  const per = Array.from({ length: 4 }, (_, y) => Array.from({ length: 20 }, (_, i) => (y * 100 + i) * 1000 - 500_000));
  const table = buildTable(per, "unit-pool");
  const root = await tableRoot(table);
  const config: Config = {
    v: "ccr-config/1", spec: configSpec(),
    model: { id: "m", revision: "r", weights_sha256: "w", served_name: "gemma-1b", dtype: "float32" },
    vllm: "v", intents_sha256: "i",
    pool: { name: "unit-pool", raw_sha256: "a", tasks_sha256: "b", n_per_intent: table.intents.map((t) => t.n) },
    code: { git_tree: "t" },
  };
  const cfg = await cfgDigest(config);
  const binding = await bindingOf(key.publicKeyHex, cfg, root);
  const rsa = await generateKeyPair("RS256", { extractable: true });
  const jwk = { ...(await exportJWK(rsa.publicKey)), kid: "k1", alg: "RS256", use: "sig" };
  const jwks: JSONWebKeySet = { keys: [jwk] };
  const now = Math.floor(Date.now() / 1000);
  const claimsFor = (b: string, over: Record<string, unknown> = {}) => ({
    "x-ms-isolation-tee": {
      "x-ms-attestation-type": "sevsnpvm", "x-ms-compliance-status": "azure-compliant-cvm", "x-ms-sevsnpvm-is-debuggable": false,
      "x-ms-sevsnpvm-reportdata": "ab".repeat(32),
      "x-ms-runtime": { "user-data": userDataHex(b).toUpperCase() }, ...over,
    },
    "x-ms-runtime": { "client-payload": { nonce: Buffer.from(b).toString("base64") } },
  });
  const sign = (claims: Record<string, unknown>, exp = now + 3600, iss = ISS) =>
    new SignJWT(claims).setProtectedHeader({ alg: "RS256", kid: "k1" }).setIssuer(iss).setIssuedAt(now - 10).setNotBefore(now - 10).setExpirationTime(exp).sign(rsa.privateKey);
  const jwt = path === "none" ? null : await sign(claimsFor(binding));
  const evidence: Evidence = { v: "ccr-evidence/1", binding_path: path, maa_endpoint: ISS, maa_jwt: jwt, pk: key.publicKeyHex, config, cfg, root, binding };
  const query = "freeze my account please";
  const nonce = "0123456789abcdef0123456789abcdef";
  const s = [-2_000_000, 9_000_000, 9_000_000, 9_000_000]; // small nonconformity for intent 0 only -> answer
  const routed = routeScores(table, s);
  const reply = "I will freeze your account.";
  const cert: Certificate = {
    v: "ccr/1", nonce, qh: await queryHash(nonce, normalizeText(query)), s, decision: routed.decision, set: routed.set,
    intent: routed.intent, reply_h: await sha256Hex(reply), cfg, root, bind: binding, ts: now,
  };
  const sig = signBytes(key, certBytes(cert));
  const input: VerifyInput = { cert, sig, reply, query, evidence, table, jwks, jwksSource: "maa", registry: null, registrySource: "none" };
  return { input, key, sign, claimsFor, rsa, jwks, now, binding, table };
}

