// Process-wide service state: key -> calibration ceremony -> configuration -> binding -> attestation.
// Held on globalThis because Next.js may load instrumentation and route handlers in separate module graphs.
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { canon } from "../canon";
import {
  bindingOf,
  cfgDigest,
  configSpec,
  tableRoot,
  type Config,
  type Table,
} from "../core";
import { INTENTS } from "../intents";
import type { Evidence } from "../verify";
import { runCalibration } from "./calibrate";
import { attest, generateSessionKey, MAA_ENDPOINT, type SessionKey } from "./session";

export type Phase = "starting" | "calibrating" | "attesting" | "ready" | "error";

export interface CcrState {
  phase: Phase;
  done: number;
  total: number;
  error: string | null;
  key: SessionKey;
  table: Table | null;
  tableText: string | null;
  config: Config | null;
  cfg: string | null;
  root: string | null;
  binding: string | null;
  evidence: Evidence | null;
  jwtVerified: boolean;
  attestError: string | null;
  initPromise: Promise<void> | null;
  timer: NodeJS.Timeout | null;
}

const g = globalThis as unknown as { __ccr?: CcrState };
const REFRESH_MS = 6 * 60 * 60 * 1000;

export function getState(): CcrState {
  if (!g.__ccr) {
    g.__ccr = {
      phase: "starting", done: 0, total: 0, error: null, key: generateSessionKey(), table: null, tableText: null,
      config: null, cfg: null, root: null, binding: null, evidence: null, jwtVerified: false, attestError: null,
      initPromise: null, timer: null,
    };
  }
  return g.__ccr;
}

function readModelManifest() {
  const p = process.env.CCR_MODEL_MANIFEST || "/opt/cci/model/ccr-model.json";
  if (existsSync(p)) return JSON.parse(readFileSync(p, "utf8"));
  return { id: "unknown", revision: "unknown", weights_sha256: "unknown" };
}

async function refreshAttestation(st: CcrState): Promise<void> {
  const res = await attest(st.binding as string);
  st.jwtVerified = res.jwtVerified;
  st.attestError = res.error;
  st.evidence = {
    v: "ccr-evidence/1",
    binding_path: res.bindingPath,
    maa_endpoint: MAA_ENDPOINT,
    maa_jwt: res.jwt,
    pk: st.key.publicKeyHex,
    config: st.config as Config,
    cfg: st.cfg as string,
    root: st.root as string,
    binding: st.binding as string,
    issued_at: res.issuedAt ?? undefined,
    expires_at: res.expiresAt ?? undefined,
  };
}

async function boot(st: CcrState): Promise<void> {
  try {
    st.phase = "calibrating";
    const { table, pool } = await runCalibration((d, t) => {
      st.done = d;
      st.total = t;
    });
    const m = readModelManifest();
    const config: Config = {
      v: "ccr-config/1",
      spec: configSpec(),
      model: {
        id: m.id, revision: m.revision, weights_sha256: m.weights_sha256,
        served_name: process.env.VLLM_MODEL || "gemma-1b", dtype: process.env.CCR_DTYPE || "float32",
      },
      vllm: process.env.CCR_VLLM_VERSION || "unknown",
      intents_sha256: createHash("sha256").update(canon(INTENTS)).digest("hex"),
      pool,
      code: { git_tree: process.env.CCR_CODE_TREE || "unknown" },
    };
    st.table = table;
    st.tableText = canon(table);
    st.config = config;
    st.root = await tableRoot(table);
    st.cfg = await cfgDigest(config);
    st.binding = await bindingOf(st.key.publicKeyHex, st.cfg, st.root);
    st.phase = "attesting";
    await refreshAttestation(st);
    st.phase = "ready";
    st.timer = setInterval(() => void refreshAttestation(st).catch(() => {}), REFRESH_MS);
    st.timer.unref?.();
  } catch (e) {
    st.phase = "error";
    st.error = e instanceof Error ? e.message : String(e);
  }
}

export function initCcr(): Promise<void> {
  const st = getState();
  if (!st.initPromise) st.initPromise = boot(st);
  return st.initPromise;
}
