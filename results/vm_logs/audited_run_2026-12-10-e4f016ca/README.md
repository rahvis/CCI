# The VM's own logs around the audited execution (run `2026-12-10-e4f016ca`)

The log files of the confidential VM `cci-gemma-vm` as they were when the run ended (2026-12-10 18:05 UTC), copied off the VM and sanitised
afterwards (`REDACTIONS.md`). The run itself is `results/audit/2026-12-10-e4f016ca/` (2026-12-10 07:33 to 18:04 UTC). Times in these files are UTC.

| file | content | span (UTC) |
|---|---|---|
| `auth.log.gz` | the VM's own record of every ssh login attempt and of every command run with `sudo` (30,079 lines) | 2026-12-06 00:00 to 2026-12-10 18:05 |
| `journal_sudo.log` | the `sudo` records of the run window, from the systemd journal | 2026-12-10 07:33 to 18:05 |
| `journal_ssh.log` | the ssh daemon's records of the run window | 2026-12-10 07:34 to 18:05 |
| `syslog.gz` | the system log (58,871 lines) | 2026-12-06 00:00 to 2026-12-10 18:05 |
| `journal_vllm.log.gz` | journal of the model server (vLLM) during the run: engine start, one line per request batch (23,552 lines) | 2026-12-10 07:33 to 18:04 |
| `journal_cci-webapp.log` | journal of the web service during the run: it was restarted once, at the start of the live phase (the demo is offline while the service runs its calibration ceremony) | 2026-12-10 17:36 |
| `journal_cci-tls-proxy.log`, `journal_kernel.log` | no entries in the run window (the proxy and the kernel logged nothing) | |
| `dmesg.txt` | kernel ring buffer since boot, including the memory-encryption lines | |
| `dpkg.log` | package installs and upgrades | 2026-12-01 to 2026-12-10 |

## How this relates to the audit bundle

`results/audit/2026-12-10-e4f016ca/evidence/` holds copies of the same journals restricted to the run window. They were sanitised BEFORE they were
hashed, so the hash chain covers them. The files here are the complete logs, sanitised AFTERWARDS: they are not covered by the chain, and they are not needed
to verify the run. They are the machine's own record, which the run's software does not write, so they are worth reading next to the chain:

* every one of the 55 attestation requests of the run put the chain hash of the request on a command line (`anchor_request` record -> `hash`) and the VM logged
  that command: all 55 hashes occur in `auth.log.gz` and in `journal_sudo.log`. Check it yourself:
  ```bash
  python3 - <<'EOF'
  import gzip, json, glob
  recs = [json.loads(l) for f in sorted(glob.glob("results/audit/2026-12-10-e4f016ca/chain/events-*.jsonl.gz")) for l in gzip.open(f, "rt") if l.strip()]
  auth = gzip.open("results/vm_logs/audited_run_2026-12-10-e4f016ca/auth.log.gz", "rt").read()
  nonces = [r["hash"] for r in recs if r["type"] == "anchor_request"]
  print(len(nonces), "attestation requests;", sum(n in auth for n in nonces), "found in the VM's own sudo log")
  EOF
  ```
* `auth.log.gz` also shows who was logged in and what was run with `sudo` during the run (the audit driver's own calls, the live phase's service restart, and the
  operator's checks), and `journal_vllm.log.gz` shows the model server working through the requests.

## What is not here

* `auth.log.1`, `syslog.1`, `dpkg.log.1` (rotated files from before 2026-12-06): byte-identical to the files of the same names in the first export, which is published
  sanitised as `results/vm_logs/6_system_logs/`.
* `boots.txt` (boot identifiers): the bundle's `evidence/boots.txt` has them hashed.
* The raw files. They contain addresses and identifiers of third parties and of the operator and stay private.

## Sanitising

`analysis/scripts/ccr_publish_system_logs.py` applies the rules of the first export (addresses of scanners, visitors and the operator, MAC addresses, ssh key
fingerprints, Azure and disk ids; here also e-mail addresses in every file) and removes a short list of strings that the operator keeps out of public repositories
(the host name of the demo's public domain, names of people, and the hash of the demo's access password; they became `<redacted-domain>`, `<redacted-name>`,
`<redacted-secret>`). The list itself is private; `REDACTIONS.md` has counts only. `RAW_SHA256SUMS` lists the hashes of the raw files (the script first checks them
against the `SHA256SUMS` that was written on the VM when the files were collected), `SHA256SUMS` those of the published files. Compressed files: `gzip -dc FILE.gz | less`.
