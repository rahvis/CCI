import assert from "node:assert/strict";
import { test } from "node:test";
import { SignJWT, generateKeyPair } from "jose";
import { certBytes } from "./core";
import { generateSessionKey, signBytes } from "./server/session";
import { verifyAll } from "./verify";

import { ISS, world } from "./testing";

const status = (r: Awaited<ReturnType<typeof verifyAll>>, id: string) => r.checks.find((c) => c.id === id)?.status;

test("an honest response verifies green and the view is recomputed", async () => {
  const { input } = await world();
  const r = await verifyAll(input);
  assert.equal(r.state, "green", JSON.stringify(r.checks));
  assert.equal(r.view?.decision, "answer");
  assert.equal(r.view?.intent, 0);
  assert.equal(status(r, "V6"), "info");
});

test("pinned registry: matching release passes, unknown release fails", async () => {
  const { input } = await world();
  const ok = await verifyAll({ ...input, registry: { v: "ccr-registry/1", issuers: [ISS], entries: [{ cfg: input.evidence.cfg }] }, registrySource: "pinned" });
  assert.equal(status(ok, "V6"), "pass");
  const no = await verifyAll({ ...input, registry: { v: "ccr-registry/1", issuers: [ISS], entries: [{ cfg: "00" }] }, registrySource: "pinned" });
  assert.equal(status(no, "V6"), "fail");
  assert.equal(no.state, "red");
  const iss = await verifyAll({ ...input, registry: { v: "ccr-registry/1", issuers: ["https://other"], entries: [{ cfg: input.evidence.cfg }] }, registrySource: "pinned" });
  assert.equal(status(iss, "V1"), "fail");
});

test("tampering with scores, decision, reply or query is detected", async () => {
  const { input } = await world();
  const t1 = await verifyAll({ ...input, cert: { ...input.cert, s: [9_000_000, ...input.cert.s.slice(1)] } });
  assert.equal(t1.state, "red");
  assert.equal(status(t1, "S1"), "fail");
  assert.equal(status(t1, "V5"), "fail");
  const t2 = await verifyAll({ ...input, cert: { ...input.cert, decision: "escalate", set: [], intent: -1 } });
  assert.equal(status(t2, "V5"), "fail");
  assert.equal(t2.state, "red");
  assert.equal(status(await verifyAll({ ...input, reply: "something else" }), "R1"), "fail");
  assert.equal(status(await verifyAll({ ...input, query: "a different question" }), "R1"), "fail");
});

test("a swapped or edited calibration table fails V4 (and V5 may differ)", async () => {
  const { input } = await world();
  const bad = structuredClone(input.table);
  bad.intents[0].s[bad.intents[0].s.length - 1] = 99_999_999;
  assert.equal(status(await verifyAll({ ...input, table: bad }), "V4"), "fail");
});

test("a key not bound in the attestation is rejected (the response never supplies its own key)", async () => {
  const { input } = await world();
  const other = generateSessionKey();
  const forged = await verifyAll({ ...input, evidence: { ...input.evidence, pk: other.publicKeyHex } });
  assert.equal(forged.state, "red");
  assert.equal(status(forged, "V3"), "fail");
  assert.equal(status(forged, "S1"), "fail");
});

test("attestation token checks: wrong binding, debug VM, expired, bad signature, no keys, no token", async () => {
  const w = await world();
  const wrongBinding = await w.sign(w.claimsFor("0".repeat(64)));
  assert.equal(status(await verifyAll({ ...w.input, evidence: { ...w.input.evidence, maa_jwt: wrongBinding } }), "V2"), "fail");
  const debug = await w.sign(w.claimsFor(w.binding, { "x-ms-sevsnpvm-is-debuggable": true }));
  assert.equal(status(await verifyAll({ ...w.input, evidence: { ...w.input.evidence, maa_jwt: debug } }), "V1"), "fail");
  const expired = await w.sign(w.claimsFor(w.binding), w.now - 1000);
  assert.equal(status(await verifyAll({ ...w.input, evidence: { ...w.input.evidence, maa_jwt: expired } }), "V1"), "fail");
  const other = await generateKeyPair("RS256");
  const forgedJwt = await new SignJWT(w.claimsFor(w.binding)).setProtectedHeader({ alg: "RS256", kid: "k1" }).setIssuer(ISS).setIssuedAt(w.now - 10).setExpirationTime(w.now + 3600).sign(other.privateKey);
  assert.equal(status(await verifyAll({ ...w.input, evidence: { ...w.input.evidence, maa_jwt: forgedJwt } }), "V1"), "fail");
  const nokeys = await verifyAll({ ...w.input, jwks: null, jwksSource: "none" });
  assert.equal(nokeys.state, "yellow");
  assert.equal(status(nokeys, "V1"), "warn");
  const relayed = await verifyAll({ ...w.input, jwksSource: "provider" });
  assert.equal(status(relayed, "V1"), "warn");
  const none = await world("none");
  const r = await verifyAll(none.input);
  assert.equal(r.state, "yellow");
  assert.equal(status(r, "V1"), "warn");
});

test("binding only in the MAA client payload is reported as weaker, not as hardware-bound", async () => {
  const w = await world("maa-client-payload");
  const r = await verifyAll(w.input);
  assert.equal(status(r, "V2"), "warn");
  assert.equal(r.state, "yellow");
});

test("old tokens remain verifiable at the time the response was made", async () => {
  const w = await world();
  const t = w.now - 7200;
  const past = await new SignJWT(w.claimsFor(w.binding)).setProtectedHeader({ alg: "RS256", kid: "k1" }).setIssuer(ISS).setIssuedAt(t - 60).setNotBefore(t - 60).setExpirationTime(t + 3600).sign(w.rsa.privateKey);
  const key = generateSessionKey();
  void key;
  const cert = { ...w.input.cert, ts: t };
  const sig = signBytes(w.key, certBytes(cert));
  const r = await verifyAll({ ...w.input, cert, sig, evidence: { ...w.input.evidence, maa_jwt: past } });
  assert.equal(status(r, "V1"), "pass", JSON.stringify(r.checks));
});

test("fuzz: no single-field mutation of a valid proof ever verifies green, and the verifier never throws", async () => {
  const w = await world();
  const base = w.input;
  let seed = 424242;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 2 ** 32);
  const flipHex = (s: string) => {
    const i = Math.floor(rnd() * s.length);
    const c = s[i];
    const n = c === "0" ? "1" : "0";
    return s.slice(0, i) + n + s.slice(i + 1);
  };
  const mutations: [string, () => any][] = [
    ["sig", () => ({ ...base, sig: flipHex(base.sig) })],
    ["cert.nonce", () => ({ ...base, cert: { ...base.cert, nonce: flipHex(base.cert.nonce) } })],
    ["cert.qh", () => ({ ...base, cert: { ...base.cert, qh: flipHex(base.cert.qh) } })],
    ["cert.reply_h", () => ({ ...base, cert: { ...base.cert, reply_h: flipHex(base.cert.reply_h) } })],
    ["cert.cfg", () => ({ ...base, cert: { ...base.cert, cfg: flipHex(base.cert.cfg) } })],
    ["cert.root", () => ({ ...base, cert: { ...base.cert, root: flipHex(base.cert.root) } })],
    ["cert.bind", () => ({ ...base, cert: { ...base.cert, bind: flipHex(base.cert.bind) } })],
    ["cert.ts", () => ({ ...base, cert: { ...base.cert, ts: base.cert.ts + 1 } })],
    ["cert.s", () => { const s = [...base.cert.s]; s[Math.floor(rnd() * s.length)] += 1 + Math.floor(rnd() * 1000); return { ...base, cert: { ...base.cert, s } }; }],
    ["cert.set", () => ({ ...base, cert: { ...base.cert, set: [...base.cert.set, 3] } })],
    ["cert.decision", () => ({ ...base, cert: { ...base.cert, decision: "clarify" as const } })],
    ["cert.intent", () => ({ ...base, cert: { ...base.cert, intent: 2 } })],
    ["evidence.pk", () => ({ ...base, evidence: { ...base.evidence, pk: flipHex(base.evidence.pk) } })],
    ["evidence.cfg", () => ({ ...base, evidence: { ...base.evidence, cfg: flipHex(base.evidence.cfg) } })],
    ["evidence.root", () => ({ ...base, evidence: { ...base.evidence, root: flipHex(base.evidence.root) } })],
    ["evidence.binding", () => ({ ...base, evidence: { ...base.evidence, binding: flipHex(base.evidence.binding) } })],
    ["evidence.config", () => ({ ...base, evidence: { ...base.evidence, config: { ...base.evidence.config, vllm: "tampered" } } })],
    ["evidence.jwt", () => { const j = base.evidence.maa_jwt as string; const k = Math.floor(rnd() * (j.length - 10)) + 5; return { ...base, evidence: { ...base.evidence, maa_jwt: j.slice(0, k) + (j[k] === "A" ? "B" : "A") + j.slice(k + 1) } }; }],
    ["table", () => { const t = structuredClone(base.table); const y = Math.floor(rnd() * t.intents.length); t.intents[y].s[Math.floor(rnd() * t.intents[y].n)] += 7; return { ...base, table: t }; }],
    ["reply", () => ({ ...base, reply: base.reply + "!" })],
    ["query", () => ({ ...base, query: (base.query as string) + "?" })],
  ];
  for (let round = 0; round < 12; round++) {
    for (const [name, make] of mutations) {
      let res;
      try {
        res = await verifyAll(make());
      } catch (e) {
        assert.fail(`verifyAll threw on mutation ${name}: ${e}`);
      }
      assert.notEqual(res.state, "green", `mutation ${name} still verified green`);
    }
  }
});
