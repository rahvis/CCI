# Deployment of 2026-12-10: the VM runs exactly what `main` holds

The service on the confidential VM was redeployed from this repository, by hand: `sudo bash /tmp/deploy-ccr.sh main` on the VM (the script of `main`, copied to `/tmp`
first so that the checkout it performs cannot replace the file it is running from), started over ssh. The VM cloned this repository, built the service, restarted vLLM, the web service and the proxy,
and ran the calibration ceremony. **No CI/CD pipeline was involved**: GitHub Actions only ran the tests on the push (CI was green before the deployment started).

Why it was done: the access gate and the proxy of the demo had been put on the VM by hand and were not in the repository, so a redeployment from the repository would have replaced them with the
older proxy and removed the gate. Commit `b36a9b6` published them; this deployment shows that deploying from the repository keeps the gate and leaves everything else as it was.

| | |
|---|---|
| commit deployed | `b36a9b6df94851d5eaa51554cc2ffdb3a7d21e98` (`main` at the time) |
| times (UTC) | started 20:16:52; web service and vLLM stopped 20:17:05; vLLM restarted 20:18:05 (serving 20:18:53); web service and proxy restarted 20:18:56 (the gate is on from then on); ceremony finished and release record written 20:24:18. The demo answered nothing for 7 min 13 s: it is not available while it is rebuilt and calibrates |
| `src/webapp` tree | `e153dc47bba5d76bd0a400f52b5236828f7c3464`: the same in the checkout, in the service's systemd unit and in the attestation the running service returns, and the same as before the deployment |
| attested configuration | digest `ae5fbf1cdfa08664...` (pinned in `tools/verify/registry.json`) and table root `2801b196698fb688...`, both identical to the previous deployment and to the audited run's live phase; binding in the hardware-signed user data; calibration 322 s |
| proxy | the installed file has the SHA-256 of `src/tls-proxy/server.js` in the repository (`10289f03...`), which is also the file that ran before |
| gate | its settings (`/etc/cci/tls-proxy.env`: password hash, session secret, public name and certificate directory) survived the deployment; checked from a different machine over the public address: 14 of 14 checks (below) |

## Files

| file | content |
|---|---|
| `deploy.log` | the output of `deploy-ccr.sh` (clone, build, tests, restart, ceremony, release record) |
| `last-deploy.json`, `last-deploy.before.json` | the release record written by this deployment, and the one of the previous deployment (commit `c6cf84d`, 2026-12-09) |
| `before.txt` | state of the VM just before: services, previous commit, proxy hash, the service's systemd drop-in |
| `sync_check.txt` | the VM against GitHub, asked from the VM: `main`, the checkout (0 modified files), the three tree hashes, the proxy hashes, the gate script, whether the stored password hash is that of the demo password, the services |
| `gate_check.txt` | black-box check of the access gate from outside, over the public address: page and API without cookie (303, 401), login page, one wrong password (401), the right password (303 and a cookie that is `HttpOnly; Secure; SameSite=Lax`), the app with the cookie, a tampered cookie (401), `robots.txt`, and the public name with its CA-issued certificate. The password was read from the environment of the machine that ran it and is not in this record |
| `live/` | a short live evaluation of the redeployed service (`ccr_live_eval.py`, 6 supported, 3 native and 3 unknown-intent out-of-scope requests of the travel bank): `live.json` (12 requests, 0 errors, 12 verdicts GREEN, decisions equal to the offline pipeline, attested digest and root), `raw.jsonl`, `responses.jsonl`, `proofs.tar.gz` (the 12 complete proof files) |
| `REDACTIONS.md`, `SHA256SUMS`, `RAW_SHA256SUMS` | nothing in these files needed redacting; hashes of the published and of the raw files |

## Check it yourself

```bash
mkdir /tmp/proofs && tar xzf results/deploy/2026-12-10/live/proofs.tar.gz -C /tmp/proofs
for f in /tmp/proofs/proofs/*.json; do node tools/verify/dist/ccr-verify.mjs "$f" --registry tools/verify/registry.json | tail -1; done      # result: GREEN (12 times)
git rev-parse b36a9b6:src/webapp                                    # e153dc47...: the tree that the proofs attest (field config.code.git_tree)
sha256sum src/tls-proxy/server.js                                   # 10289f03...: the proxy that the VM runs
```

The 12 proofs verify with the hash-pinned standalone verifier on a machine other than the VM (Microsoft's attestation keys are fetched online), their configuration is a pinned release,
and the verifier recomputes every decision from the signed scores. What this does not show: that the VM's binary is the source (Azure measures the firmware, not the service; see `docs/AUDIT.md` section 5).
