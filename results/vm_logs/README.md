# Logs and evidence from the Azure confidential VM

Everything that ran on the VM for this project, exported on 2026-12-09 from `azureuser@20.127.95.200` (host `cci-gemma-vm`, Azure DC4as_v5
confidential VM, AMD SEV-SNP, CPU only, Gemma-3-1B-it on vLLM). **This is a sanitised copy**: addresses and identifiers of people and machines
(the operator's IP address, internet scanners and visitors of the first demo, MAC addresses, SSH key fingerprints, Azure ids) are replaced by
`<redacted-KIND-NNNN>`; nothing else was changed. `REDACTIONS.md` lists the counts per file and the rules; `analysis/scripts/ccr_sanitize_vm_logs.py`
rebuilds the copy from the raw export, which is kept private. Files above 1 MB are gzip-compressed (`zcat FILE.gz | less`).

| folder | content |
|---|---|
| `1_scoring_runs/` | console logs of the scoring queues (K = 50 development gate; domain banks dev + main, finished 2026-12-09 05:29 UTC), the scripts exactly as they ran, line counts and sha256 of every score file |
| `2_deployments/` | deploy log of the final deployment (commit c6cf84d), `last-deploy.json` (attested configuration digest, table root, binding, calibration time), tpm2-tools install log |
| `3_live_evaluation_E6/` | console log of the live evaluation, `live_outputs/` (`live.json` summary, `raw.jsonl` and `responses.jsonl` with every certificate, `proofs.tar.gz` with the 200 complete proof files) |
| `4_service_journals/` | systemd journals of `vllm`, `cci-webapp` and `cci-tls-proxy` (2026-09-21 to 2026-12-09), kernel log, memory-encryption / vTPM lines of `dmesg`, service status |
| `5_sudo_and_ssh_trail/` | every command run with sudo (from 2026-12-08, the start of the auth-log rotation window) and every accepted ssh login |
| `6_system_logs/` | syslog, auth.log, cloud-init, the original vLLM build log (`cci-bootstrap.log`), dpkg/apt history, dmesg, Azure agent log |
| `7_config_as_deployed/` | systemd units and drop-ins, model manifest, the public TLS certificate, the TLS proxy before and after the `Connection: close` fix (`sha256.txt`), the repository checkout on the VM |
| `8_attestation_evidence/` | hardware-binding spike artifacts (attestation tokens, `ccr_vm_proof`), the live attestation evidence at export time, the vTPM NV index listing |
| `9_earlier_pilot_runs_Nov2026/` | logs and scripts of the earlier pilot runs on the same VM (29-30 Nov 2026) |
| `10_environment/` | versions at export time: OS, CPU, Node, Python, `pip freeze` of the vLLM and analysis environments, listening sockets |

The VM's own system logs around the **audited execution of 2026-12-10** (`auth.log`, `syslog`, the journals of the model server, web service and proxy, `dmesg`, `dpkg.log`) are in
`audited_run_2026-12-10-e4f016ca/` (its own `README.md` and `REDACTIONS.md`); the run itself is `results/audit/2026-12-10-e4f016ca/`.

## Checks you can run

```bash
# the score files of this repository are exactly what the VM produced
cd results/scores && sha256sum -c ../vm_logs/1_scoring_runs/score_files.sha256        # macOS: shasum -a 256 -c

# every one of the 200 live responses verifies with the hash-pinned standalone verifier (hardware-bound attestation included)
mkdir /tmp/proofs && tar xzf results/vm_logs/3_live_evaluation_E6/live_outputs/proofs.tar.gz -C /tmp/proofs
node tools/verify/dist/ccr-verify.mjs /tmp/proofs/proofs/0101.json --registry tools/verify/registry.json         # ... result: GREEN
```

## Not in this folder

The raw binary HCL reports of the spike (`hcl_*.bin`: they contain the AMD chip id) and the 64-byte user-data blob (`ud.bin`); the TLS private key and ssh keys;
the binary login databases (`btmp`, `wtmp`, `lastlog`); the 2 GB model weights and the build output. The score data itself is in `results/scores/`.

## Known gaps

* The deploy log of the interim deployment (2026-12-08, commit 3228021) no longer exists: `/tmp/deploy.log` is rewritten by every deploy. Its trace is in the journals and the sudo trail.
* The two aborted attempts of the live evaluation from a laptop left no files on the VM besides their requests in the `vllm` and `cci-webapp` journals (`POST /api/chat`, `POST /v1/completions`).
* `dmesg` shows "Memory Encryption Features active: AMD SEV" only; the SEV-SNP evidence is the attestation token claim `x-ms-attestation-type = sevsnpvm` (see `8_attestation_evidence/` and the proof files).
