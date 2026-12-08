# Hardware-binding spike on the Azure confidential VM (DC4as_v5, AMD SEV-SNP)

Date: 2026-12-08. Reproduce with `infra/ccr-spike-user-data.sh`. Question: can the service commit its own bytes to the
SEV-SNP REPORT_DATA (instead of only to the attestation service's client-payload claim)?

1. `tpm2_nvreadpublic` lists the HCL report index `0x1400001` (2,900 bytes) but no user-data index. `tpm2_nvdefine 0x1400002 -C o -s 64`
   defines it (owner hierarchy).
2. Parsing the HCL report (`0x1400001`) before any write: runtime JSON keys `keys, vm-configuration, user-data` with
   `user-data = 0x00...00` (64 bytes), and `REPORT_DATA[:32] = SHA-256(runtime JSON)`, the remaining 32 bytes zero.
3. `tpm2_nvwrite 0x1400002` with `sha256("ccr-spike-1") || 32 zero bytes`, then re-reading `0x1400001`:
   * runtime JSON `user-data` = the 64 bytes written (upper-case hex in the JSON),
   * `REPORT_DATA` changed to the SHA-256 of the new runtime JSON (`af199c13d1fc00a2...06da`), i.e. the hardware report was regenerated,
   * `SHA-256(runtime JSON) == REPORT_DATA[:32]`: **True**.
4. `AttestationClient -a https://sharedeus2.eus2.attest.azure.net -n <nonce> -o token` (needs root for `/dev/tpmrm0`): the Microsoft-signed
   token carries, under `x-ms-isolation-tee`: `x-ms-attestation-type = sevsnpvm`, `x-ms-compliance-status = azure-compliant-cvm`,
   `x-ms-sevsnpvm-is-debuggable = false`, `x-ms-sevsnpvm-reportdata = af199c13d1fc00a2...06da` (equals the REPORT_DATA above) and
   `x-ms-runtime.user-data` = the bytes written in step 3. The MAA signing keys are readable cross-origin
   (`access-control-allow-origin: *` on `/certs`), so a browser can verify the token without the service's help.
5. A throw-away instance of the new service on the same VM then wrote `sha256(cfg, pk, table root)` this way, and the standalone
   verifier returned **GREEN** (V1 token signed by Microsoft, V2 user-data equals the binding, V3, S1, V4, V5, V6 with a pinned dev registry, R1).

Result: the binding is in the AMD-signed REPORT_DATA (via the runtime-data hash) and in the Microsoft-signed token; no fallback to the
client-payload claim was needed. Not shown by this spike, and stated as assumption TA2 in the paper: that the code running in the VM is the
published source (the SNP launch measurement covers Azure's firmware/HCL, not our service). Chip and VM identifiers are omitted here.
