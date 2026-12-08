# Standalone verifier for CCR proofs

The in-page badge in the demo is computed by a script that the service itself delivers, so it can only show that a response is
*consistent with the evidence the page presents*. This verifier is the independent check: its code is a single hash-pinned file,
its release registry is pinned at build time, and it fetches Microsoft's attestation keys itself.

```bash
# 1. in the demo: open the badge of a message -> "Copy full proof JSON" -> save as proof.json
sha256sum -c dist/SHA256SUMS                         # the verifier files are the published ones
node dist/ccr-verify.mjs proof.json                  # exit 0 only if every check passes (GREEN)
node dist/ccr-verify.mjs proof.json --dataset ../../data/clinc150/raw/data_full.json   # + audit: pool = whole official validation split
node dist/ccr-verify.mjs proof.json --offline --jwks keys.json                          # without network (keys saved earlier)
```
`dist/ccr-verify.html` is the same verifier as one offline page (paste the JSON).

## Checks

| id | what is verified |
|---|---|
| V1 | the attestation token is signed by Azure Attestation (keys fetched from the service), is SEV-SNP, azure-compliant-cvm, **not debuggable**, and was valid when the response was made |
| V2 | the token's `x-ms-isolation-tee.x-ms-runtime.user-data` equals `sha256(cfg, pk, table root)` - the value the VM wrote into the vTPM, which Azure folds into the SEV-SNP REPORT_DATA |
| V3 | the response was produced under exactly that configuration, table and key |
| S1 | the response signature verifies under the **attested** key (never a key supplied by the response) |
| V4 | the calibration table hashes to the attested root |
| V5 | p-values and the decision are **recomputed** from the signed scores and the table (exact integer arithmetic) |
| V6 | the configuration digest is in `registry.json` (pinned release) |
| R1 | reply text and query match the hashes in the certificate |

`--dataset` additionally checks that the dataset file hash equals the pool's `raw_sha256`, that the intent list is the bundled one,
and that the per-intent calibration counts equal the official validation split (nothing selected).

## Not covered (see the paper, Sec. IV-D)

Azure confidential VMs measure firmware, not our service: the code digest in the configuration (`code.git_tree`) is self-reported by
the service; recompute it from the repository (`git rev-parse <commit>:src/webapp`) and compare. Exchangeability of future traffic
with the calibration data cannot be verified by any protocol.

## Rebuild

```bash
cd ../../src/webapp && npm ci && npm run build:verifier && npm run test:verifier    # regenerates dist/ and SHA256SUMS (deterministic)
```
`registry.json` lists the pinned releases (`entries[].cfg`); a release adds its entry after `infra/deploy-ccr.sh` prints the digest.
