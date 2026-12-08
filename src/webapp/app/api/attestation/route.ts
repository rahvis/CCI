export const runtime = "nodejs";
export const dynamic = "force-dynamic";

import { getState, initCcr } from "@/lib/ccr/server/state";

// Evidence for the verifier: the attestation token, the attested key, the configuration and the table
// root. Never triggers a fresh attestation call (refreshed at boot and every 6 h).
export async function GET() {
  void initCcr();
  const st = getState();
  const ev = st.phase === "ready" ? st.evidence : null;
  return Response.json({
    phase: st.phase,
    calibration: { done: st.done, total: st.total },
    error: st.error,
    verified: !!ev && ev.binding_path === "hardware-user-data" && st.jwtVerified,
    enclave_pubkey: st.key.publicKeyHex,
    is_local_dev_placeholder: !!ev && ev.maa_jwt === null,
    attest_error: st.attestError,
    evidence: ev,
    note:
      "binding_path 'hardware-user-data' means sha256(cfg, key, table root) sits in the vTPM user-data " +
      "that Azure folds into the SEV-SNP REPORT_DATA. Whether this configuration is a trusted release, " +
      "and whether the code that runs matches its published source, are NOT proven by the hardware " +
      "report: Azure CVMs measure firmware, not our service. See the paper, Sec. IV-D.",
  });
}
