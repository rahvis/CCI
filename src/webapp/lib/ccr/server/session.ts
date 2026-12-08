// Session key, hardware binding and attestation evidence.
//
// The service generates an ephemeral ECDSA P-256 key at start-up. After calibration it writes
// sha256(cfg, pk, table root) into the vTPM user-data NV index (0x1400002). Azure's HCL folds that
// value into the runtime data whose hash is the SEV-SNP REPORT_DATA, so the AMD-signed report -- and
// the MAA token derived from it -- commits to the binding (verified on this VM; see infra/spike).
// If the NV write is unavailable the binding still travels as the MAA client-payload nonce, and the
// evidence says so (binding_path), instead of claiming more than was achieved.
import { execFile, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { promisify } from "node:util";
import { createPrivateKey, createPublicKey, generateKeyPairSync, sign as nodeSign, type KeyObject } from "node:crypto";
import { createRemoteJWKSet, decodeJwt, jwtVerify } from "jose";
import { userDataHex } from "../core";
import type { Evidence } from "../verify";

const execFileAsync = promisify(execFile);
export const ATTESTATION_BIN = process.env.ATTESTATION_BIN || "/usr/local/bin/AttestationClient";
export const MAA_ENDPOINT = process.env.MAA_ENDPOINT || "https://sharedeus2.eus2.attest.azure.net";
const NV_INDEX = "0x1400002";

export interface SessionKey {
  privateKey: KeyObject;
  publicKeyHex: string; // 65-byte uncompressed point
}

export function generateSessionKey(): SessionKey {
  const { publicKey, privateKey } = generateKeyPairSync("ec", { namedCurve: "prime256v1" });
  const jwk = publicKey.export({ format: "jwk" }) as { x: string; y: string };
  const fix32 = (b64u: string) => {
    const buf = Buffer.from(b64u.replace(/-/g, "+").replace(/_/g, "/"), "base64");
    if (buf.length === 32) return buf;
    const p = Buffer.alloc(32);
    buf.copy(p, 32 - buf.length);
    return p;
  };
  const publicKeyHex = Buffer.concat([Buffer.from([0x04]), fix32(jwk.x), fix32(jwk.y)]).toString("hex");
  return { privateKey, publicKeyHex };
}

export function signBytes(key: SessionKey, bytes: Uint8Array): string {
  return nodeSign("sha256", Buffer.from(bytes), { key: key.privateKey, dsaEncoding: "ieee-p1363" }).toString("hex");
}

function runWithStdin(cmd: string, args: string[], input: Buffer): Promise<void> {
  return new Promise((resolve, reject) => {
    const p = spawn(cmd, args, { stdio: ["pipe", "ignore", "pipe"] });
    let err = "";
    p.stderr.on("data", (d) => (err += d));
    p.on("error", reject);
    p.on("close", (code) => (code === 0 ? resolve() : reject(new Error(`${cmd} exited ${code}: ${err.slice(0, 200)}`))));
    p.stdin.end(input);
  });
}

/** Writes the 64-byte user-data (hex) into the vTPM so the next HCL report commits to it. */
export async function writeUserData(hex64: string): Promise<void> {
  try {
    await execFileAsync("tpm2_nvreadpublic", [NV_INDEX], { timeout: 15_000 });
  } catch {
    await execFileAsync(
      "tpm2_nvdefine",
      [NV_INDEX, "-C", "o", "-s", "64", "-a", "ownerread|ownerwrite|authread|authwrite|no_da"],
      { timeout: 15_000 },
    );
  }
  await runWithStdin("tpm2_nvwrite", [NV_INDEX, "-C", "o", "-i", "-"], Buffer.from(hex64, "hex"));
}

export interface AttestationResult {
  jwt: string | null;
  bindingPath: Evidence["binding_path"];
  jwtVerified: boolean;
  error: string | null;
  issuedAt: number | null;
  expiresAt: number | null;
}

export async function attest(binding: string): Promise<AttestationResult> {
  const none = (error: string): AttestationResult => ({
    jwt: null,
    bindingPath: "none",
    jwtVerified: false,
    error,
    issuedAt: null,
    expiresAt: null,
  });
  if (!existsSync(ATTESTATION_BIN)) return none("attestation client not present (not a confidential VM)");
  let nvError: string | null = null;
  try {
    await writeUserData(userDataHex(binding));
  } catch (e) {
    nvError = e instanceof Error ? e.message : String(e);
  }
  try {
    const { stdout } = await execFileAsync(ATTESTATION_BIN, ["-a", MAA_ENDPOINT, "-n", binding, "-o", "token"], {
      timeout: 90_000,
    });
    const jwt = stdout.trim();
    if (jwt.split(".").length !== 3) throw new Error("unexpected attestation client output");
    const claims = decodeJwt(jwt) as Record<string, any>;
    const tee = claims["x-ms-isolation-tee"] ?? {};
    const ud = String(tee["x-ms-runtime"]?.["user-data"] ?? "").toLowerCase();
    let nonce = "";
    try {
      nonce = Buffer.from(String(claims["x-ms-runtime"]?.["client-payload"]?.nonce ?? ""), "base64").toString("utf8");
    } catch {
      nonce = "";
    }
    const bindingPath: Evidence["binding_path"] =
      ud === userDataHex(binding) ? "hardware-user-data" : nonce === binding ? "maa-client-payload" : "none";
    let jwtVerified = false;
    try {
      await jwtVerify(jwt, createRemoteJWKSet(new URL(`${claims.iss}/certs`)), { algorithms: ["RS256"] });
      jwtVerified = true;
    } catch {
      jwtVerified = false;
    }
    return {
      jwt,
      bindingPath,
      jwtVerified,
      error: bindingPath === "hardware-user-data" ? null : (nvError ?? "binding not found in hardware user-data"),
      issuedAt: typeof claims.iat === "number" ? claims.iat : null,
      expiresAt: typeof claims.exp === "number" ? claims.exp : null,
    };
  } catch (e) {
    return none(e instanceof Error ? e.message : String(e));
  }
}
