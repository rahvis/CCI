# Audit trail: how to check that the experiments really ran

The numbers in this repository were produced by one complete, **audited execution** of the experiment on the Azure confidential VM
(AMD SEV-SNP, 4 vCPUs, **no GPU**, Gemma-3-1B-it served by vLLM in float32). While it ran, the driver `analysis/scripts/ccr_audited_run.py` wrote a
tamper-evident log of everything it did and tied that log to Microsoft-signed hardware attestation tokens. This page says what is logged, what that
proves, what it does not prove, and how to check it with `tools/audit/verify_run.py` (Python standard library; `cryptography` for the signatures).

> The experiment was executed twice. The first execution (2026-12-08) was not logged this way; the second (2026-12-10) is the audited one and is the one
> reported. Code and design are the same (only logging was added, Section 7). Because all test queries had been scored in the first execution, the audited one is a
> **replication of a frozen design**, not a new pre-registered test (Deviation 7 of the pre-registration). `results/run1/` keeps the first execution and
> `results/audit/<run>.COMPARISON.md` compares the two.

## 1. What an auditor can conclude, and where it is checked by machine

| question | evidence | checked by `verify_run.py` |
|---|---|---|
| Which code ran? | git commit and tree, SHA-256 of every file that executes, clean checkout, compared again at the end | yes: `identity`, `code` (files equal this repository's) |
| On which data? | `data/clinc150/SHA256SUMS` verified at the start and the end (90 files); every task file hashed | yes: `data` (also: your SHA256SUMS = the one the run verified) |
| With which model? | SHA-256 of weights, config, tokenizer; the same weights hash is inside the attested configuration of the live service | yes: `model`, `live` |
| CPU only? On which server? | no GPU device node, no `nvidia-smi`, no GPU PCI device; vLLM version, command line, unit file, engine-start lines (device cpu, dtype float32) | GPU evidence: yes (`cpu-only`); server lines: recorded for reading (`env/`) |
| On which hardware? | Microsoft Azure Attestation tokens: SEV-SNP, compliant confidential VM, not debuggable, one launch measurement and one VM from the first to the last token | yes: `anchors`, `anchor-signatures` |
| When, for how long? | every record lies between two signed times; the tokens span the run (first token before any work, last token after the end, never more than 40 minutes apart); scorer seconds, request durations and tokens per second must fit into that span | yes: `anchor-coverage`, `plausibility` |
| What went to Gemma and what came back? | every HTTP request: prompt texts, returned tokens and token log-probabilities, hash of the raw response, timings, retries and errors | yes: `requests` (prompts rebuilt from the released data, span sums recomputed) |
| Are the score files what the model returned? | each score-file line equals a logged query record (SHA-256), each query record is the sum of its logged requests; every released query id is scored exactly once | yes: `score-files`, `completeness` |
| Was test data touched before the design was frozen? | gates, then the freeze record, then a token requested after the freeze, then the first test query | yes: `freeze` |
| Are the reported numbers those of the scores? | the router is recomputed from the score files in plain Python (calibration tables, counts, sets, decisions) and compared with `results.json` for the pooled result and each of the ten banks; the reported compute time is compared with the chain | yes: `decisions`, `trace`, `runtime`; the full analysis again with `--rederive` |
| Was the live service what the paper says? | calibration ceremony, 200 live requests, standalone-verifier verdicts, attested configuration digest | yes: `live` (digest pinned in `tools/verify/registry.json`; a sample of the proofs is re-verified with the Node verifier) |
| Did anyone interfere? | resource samples every minute, canary prompts at 6 points of the run (bit-identical), seeded replay of finished queries, the model server's own request journal and token counter, the sudo log | yes: `samples`, `boot`, `canary`, `replay` (recomputed from the chain), `journal`, `vllm-tokens`, `sudo-trail` (every token's nonce appears in the machine's own sudo log) |

Recorded for you to read, not machine-checked: `lscpu`, OS and kernel, memory-encryption and vTPM lines of `dmesg`, systemd units, `pip freeze` and
`dpkg` lists, vLLM's engine-start lines, ssh logins, the list of boots, package changes during the run, the kernel journal.

## 2. How the log is built

* **One hash chain.** A record is `{seq, t, mono_ns, type, d, prev, hash}`; `hash` is the SHA-256 of the canonical JSON of the record without it, `prev` is the
  hash of the previous record. Editing, deleting, inserting, reordering or cutting off records breaks a hash or a link. One process writes it (the driver; the
  scorer runs inside it). Segments (`chain/events-NNNN-<phase>.jsonl.gz`) continue each other. A crash leaves at worst a raw segment plus an incomplete
  compressed twin; resume repairs that and re-verifies the whole chain before it appends anything.
* **Anchors.** Every 20 minutes and at the end of every phase and bank the driver writes `anchor_request`, passes the *hash of that record* as the nonce to Azure's
  `AttestationClient` (vTPM quote and SEV-SNP report), and stores the returned token (`anchors/NNNN.jwt`); the next record contains the token's SHA-256. A token says
  that at its `iat` this SEV-SNP VM was asked to attest that nonce. So everything before the request existed when the token was issued (rewriting the log changes the
  hashes the tokens name), and everything after the token was written after `iat`. The clock is Microsoft's. The driver refuses to resume an attested run without attestation.
* **Trust anchors.** The tokens are verified against the issuer's public signing certificates in `tools/audit/trust_anchors.json`. They were fetched over TLS from
  `https://sharedeus2.eus2.attest.azure.net/certs` **before the run** and committed with the code; the key `J0pAPd...` also signed a token that has been public in this
  repository's history since 2026-12-09 (`results/vm_logs/8_attestation_evidence/jwt.txt`). The key set inside the bundle is used only for keys that are not pinned, and the verdict is then
  INCOMPLETE. `--online` uses the issuer's current key set instead; `--jwks FILE` one you obtained yourself.
* **Sanitised at source.** Text artifacts (environment, journals, sudo/ssh trail) pass through the redactor before they are hashed and written, so the published bytes are exactly
  what the chain hashes; free text from outside (error messages, command lines) is scrubbed in the same way, prompts, tokens and numbers never are. Redacted: public IP addresses, MAC
  addresses, SSH fingerprints, GUIDs, e-mail addresses (`<redacted-KIND-NNNN>`), VCS URLs in `pip freeze`, systemd invocation ids and boot ids (replaced by a short hash).
  Kept: the VM's host name (`cci-gemma-vm`), its default administrator name (`azureuser`) and paths below `/home/azureuser` in the sudo trail (they were public in the earlier export,
  and the sudo trail needs the command lines intact for the nonce check). The attestation tokens are public by design: like every token the live service gives to a client they carry the
  Azure VM id and the AMD chip id.

## 3. The bundle (`results/audit/<run>/`)

```
chain/                  the hash chain (all phases)                 anchors/   tokens (*.jwt), jwks.json (the key set fetched at start and end)
env/                    machine, OS, pip freeze (vLLM and analysis environments), systemd units, engine-start lines, git file list
scores/                 the score files of the run (banks/<bank>/<task>.jsonl, k50/)      logs/   console logs of the scorer jobs, step logs, freeze
analysis/               gate verdicts, results.json, LaTeX macros, table, figure, trace/ (per-query decisions, calibration tables)
live/                   service evidence, calibration table, E6 outputs (raw.jsonl, responses.jsonl, live.json, proofs.tar.gz)
replay/                 the seeded replay      evidence/   vLLM, webapp and proxy journals, sudo/ssh trail, kernel log, boots, package changes, service state
SHA256SUMS  FINAL.json  RUN_ID.json
```

The bundle is sealed: every file in it is listed in `SHA256SUMS` and in the chain, so nothing is added to the directory afterwards. Written after the run and kept NEXT to it, not inside it
(`results/audit/`): `<run>.COMPARISON.md` and `.json` (this execution against the first one, score by score), `<run>.VERIFICATION_REPORT.txt` (the output of `verify_run.py --online --rederive` on the day of
publication) and `<run>.azure_activity_log.json` (Azure's own control-plane record of operations on the VM during the run: start, stop, redeploy, resize; reduced to time, operation and status;
exported with the Azure CLI by the account owner, not hash-chained).

## 4. Check it yourself

```bash
pip install cryptography                       # verifies the RS256 signatures of the attestation tokens
python tools/audit/verify_run.py results/audit/<run>                 # chain, files, anchors, order, requests, score files, decisions, corroboration
python tools/audit/verify_run.py results/audit/<run> --online        # also: the issuer's CURRENT key set must contain the keys that signed
python tools/audit/verify_run.py results/audit/<run> --rederive      # also runs the released analysis again and compares results.json and the paper's macros
```

`--rederive` runs the released analysis, so it needs that package's dependencies (`pip install -e analysis`: numpy, scipy, matplotlib). Without them the step reports an import error as a failed check
(and the verdict is `VERIFICATION FAILED`) although nothing is wrong with the run: install them and run it again.

Verdicts: `VERIFIED` (every load-bearing check ran and passed; exit 0), `INCOMPLETE` (nothing failed but a load-bearing check could not run, for example without `cryptography`; exit 2),
`VERIFICATION FAILED` (exit 1), `CONSISTENT` (a smoke or dry run: internally consistent, not evidence of an experiment). A report line is PASS / FAIL / WARN / INFO / SKIP.
The verifier imports nothing from the code it audits; the chain check, the prompt rebuild (`Intent: <label>\nQuery: <text>`, checked against `spec.json`), the span arithmetic (sum of the
log-probabilities of the query tokens), the calibration tables, the p-value counts, the decisions and the replay are written again from the specification.

To go further, `tools/audit/spotcheck.py` scores a sample of the logged prompts on **your own** Gemma-3-1B-it (float32, CPU) and compares the log-probabilities with the logged ones; the sample is
drawn from the final chain head and a random salt chosen when you start the check. The strongest check of all is to re-score: the whole experiment takes about 10 hours on 4 vCPUs.

## 5. What this does not prove

* **A root operator of the VM.** Logs cannot prove anything about a machine whose operator can run arbitrary code on it. The tokens show *which* hardware existed and *when*, and that the
  log was not rewritten afterwards; they do not show that the code on it was the published code (Azure measures firmware, not our service: assumption TA2 of the paper), nor that the compute happened
  there rather than elsewhere with the VM acting as a clock. What makes a fabricated log expensive: it must be consistent with the model server's own journal and token counter, with CPU-time samples
  that cannot be rewritten after a token, with the machine's own sudo log, with a replay and canaries computed after the fact, and with the **Microsoft-timed span of the run** (ten hours of waiting).
  The log-probabilities themselves can be spot-checked by anyone with Gemma.
* **Selective publication.** An operator could run the experiment twice and publish one chain. Nothing in the bundle prevents that; the mitigation is public commitment: the final head hash in `FINAL.json`
  (and in the paper), the single run id, and the pre-registration, which fixes the design before any run.
* **The nonce is hardware-bound by Microsoft's protocol**, not by anything in this repository: the nonce is hashed into the vTPM quote and returned in the signed token (claim `x-ms-runtime.client-payload`).
* **Model identity.** The weights are `unsloth/gemma-3-1b-it` (a mirror of Google's Gemma-3-1B-it), revision `5b11413a...`, weights SHA-256 `094af102...`. The logs prove which file was served; that it equals Google's release can be
  checked by comparing the SHA-256 of the file with the original.
* The first execution of the experiment was not audited; its score files are kept for comparison only.

## 6. The model server's own evidence

vLLM writes its own request journal (`evidence/journal_vllm.log.gz`: one line per completions request and throughput lines every 10 s) and exposes counters (`/metrics`: prompt tokens processed, CPU seconds), which the
driver samples every minute. The verifier requires that the server saw at least as many requests and tokens as the log claims. The counters include the live service's own scoring during the ceremony and the live evaluation.

## 7. What changed in the code for the audited execution

Only logging. `analysis/scripts/ccr_scorer.py` gained optional hooks that observe what it already does (what is sent, scored and written is byte-identical with and without them; a test checks this, and
`diff -w results/vm_logs/1_scoring_runs/scripts_as_run/ccr_scorer.py analysis/scripts/ccr_scorer.py` against the exact copy that ran in the first execution shows nothing but the added logging); the driver,
not the scorer, restarts a job after the model server failed. New files: `analysis/ccr/audit.py` (chain writer), `anchor.py` (attestation tokens), `sysinfo.py` (collectors),
`analysis/scripts/ccr_audited_run.py` (driver), `ccr_decision_trace.py`, `ccr_compare_runs.py`, `ccr_export_audit_run.sh`, `tools/audit/` (verifier, spot-check, trust anchors). The statistical code
(`analysis/ccr/*` other than these), `spec.json`, the pre-registration (one deviation appended, #7) and the data are unchanged.

## 8. Run it yourself

On a confidential VM with a local vLLM server for Gemma-3-1B-it (`--dtype float32`, served name `gemma-1b`), a clean checkout of this repository and the Python environment of `REPRODUCE.md`:

```bash
python analysis/scripts/ccr_audited_run.py --repo . --out ~/audit_runs/mine --analysis-python /path/to/venv/bin/python   # about 10.5 hours
python tools/audit/verify_run.py ~/audit_runs/mine
```

`--resume` continues an interrupted run (the log is verified in full first). `--smoke 1` runs one query per job to test the setup. Without `AttestationClient` (not an SEV-SNP VM) use `--no-attest`: the log is then
tamper-evident but not tied to hardware or a trusted clock, and the verifier says so. The live phase restarts the `cci-webapp` service (about 6 minutes without the demo).

## 9. The published audited run

| | |
|---|---|
| run id | `2026-12-10-e4f016ca` (`results/audit/2026-12-10-e4f016ca/`) |
| time | 2026-12-10 07:33:22 UTC to 2026-12-10 18:04:37 UTC (10.5 h of wall time; the attestation tokens span 10.52 h) |
| code | public commit `19b0b4cab5b03838061516404b0f72840e82a6f8` (clean checkout, CI green before the run started) |
| log | 32,444 records in 21 segments, final head `5cb1af5a2ddf632b9eed1e463641b50949508197f4a5d7c24da48e30a2948728`, 55 attestation tokens (longest gap 20 minutes), 631 resource samples |
| work | 96,964 prompts in 18,376 requests (95,860 prompts for the reported results, the rest is the replay), 12,950 query records, 0 failed requests |
| verdict | `verify_run.py --online --rederive`: **VERIFIED**, 47 checks passed, 0 failed, 0 warnings, 0 skipped (`<run>.VERIFICATION_REPORT.txt`) |
| first execution | all 95,860 prompt scores bit-identical to those of 2026-12-08; every statistic in `results.json` equal; only the bootstrap intervals (the records are in another order), timings and compute hours differ (`<run>.COMPARISON.md`) |
| replay, canaries | 90 seeded queries (1,104 prompts) re-scored after the run: all bit-identical; 6 canary evaluations bit-identical |
| Azure control plane | no management operation on the VM from 07:00 to 19:00 UTC (`<run>.azure_activity_log.json`) |
| the VM's own logs | `results/vm_logs/audited_run_2026-12-10-e4f016ca/`: `auth.log` (ssh and sudo), syslog, the journals of the model server, web service and proxy, `dmesg`, `dpkg.log`, sanitised afterwards (not hash-chained); all 55 attestation-request hashes occur in its sudo records |
| rehearsal | `results/audit_smoke/2026-12-10-79b94080/`: the smoke run on the VM just before the real one (verdict `CONSISTENT`, not evidence of an experiment); see its README |
