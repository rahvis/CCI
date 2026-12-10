# Reproducing the results

All steps are CPU-only. Numbers from different hardware differ in the last digits of the log-probabilities; the conclusions
(per-intent coverage, the floor, selection attack) do not depend on them.

## 0. Layout of the released data
Check the data first: `cd data/clinc150 && sha256sum -c SHA256SUMS` (all 90 files, macOS: `shasum -a 256 -c SHA256SUMS`).

* `data/clinc150/raw/{data_full.json,domains.json,LICENSE}` - official CLINC150 (sha256 in `data/clinc150/SHA256SUMS`).
* `data/clinc150/banks/<domain>/` - one bank per CLINC150 domain (15 intents): `tasks/*.jsonl` (calibration = the whole official val split,
  test, OOS, and for the dev/pool banks the dev and pool tasks), `intents.json`, `labels.json`, `scoring_labels.json`; `banks/meta.json` has counts and hashes.
  Rebuild and compare: `python analysis/scripts/ccr_prepare_banks.py data/clinc150/raw /tmp/banks && diff -r /tmp/banks data/clinc150/banks`.
* `data/clinc150/k50_gate/` - the first design (K = 50 intents, 5 per domain): only its development tasks, kept because its pre-declared gate failed
  (`ccr_prepare_data.py` rebuilds them, `ccr_gate.py` evaluates the gate).
* `results/scores/banks/<domain>/*.jsonl` - raw teacher-forced log-probabilities from the confidential VM (one line per query; `cands`,
  `s` = summed token log-probs of the query span, `n` = span length). Label index 15 is the generic prompt.

## 1. Re-analysis (seconds, any laptop; verified from fresh clones on a MacBook (arm64, Python 3.14) and on the confidential VM (x86_64, Python 3.10))
```bash
cd analysis && python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest -q                                              # p-values, floor, selection attack, data builder, pipeline
python scripts/ccr_analyze_banks.py --scores ../results/scores/banks --meta ../data/clinc150/banks/meta.json \
       --gate ../results/ccr/gate_banks.json --gate-k50 ../results/ccr/gate_k50.json --live ../results/ccr/live/live.json --logs ../results/logs \
       --out /tmp/ccr_out --paper /tmp/ccr_paper --boot 1000
python scripts/ccr_compare_results.py /tmp/ccr_out/results.json ../results/ccr/results.json     # exit 0 = reproduced
```
The analysis is deterministic (fixed seeds). On the same platform the output is byte-identical; across platforms every count, rate and decision is identical
and only iteratively fitted quantities move in the last digits (the fitted temperature of one bank differs by about 1e-11 between the MacBook and the VM),
which is why the comparison script uses a relative tolerance of 1e-9. `/tmp/ccr_paper` receives the LaTeX macros, table and figure that a manuscript would include.

## 2. Re-scoring with Gemma (hours; any vLLM server, e.g. the CVM)
The reported scoring took 9.9 h on the 4-vCPU CVM (95,860 prompts for 12,860 queries: the K = 50 gate 1.0 h, the ten banks with development slices and
selection-attack pools 9.0 h); with the live evaluation (22 min) and the calibration ceremony (5.5 min) the experiments took 10.4 h of VM time.
These numbers are computed from `results/logs/` by the analysis (`results/ccr/results.json`, key `runtime`).
```bash
# server: vllm serve <gemma-3-1b-it dir> --served-model-name gemma-1b --dtype float32 --max-model-len 4096 --enforce-eager
python analysis/scripts/ccr_scorer.py --queries data/clinc150/banks/travel/tasks/test_in.jsonl \
       --labels data/clinc150/banks/travel/scoring_labels.json --out /tmp/test_in.jsonl      # ~6 s per query on 4 vCPUs
```
The task order and batching are fixed in `ccr_scorer.py`; `analysis/scripts/ccr_run_banks.sh` is the VM runner used for the paper
(`results/logs/` has their logs).

## 3. The service
```bash
cd src/webapp && npm ci && npm test && npm run test:verifier && npm run build
```
On the confidential VM: `sudo infra/deploy-ccr.sh <git-ref>` clones this repository, builds on the VM, runs the calibration
ceremony (331 s = 5.5 minutes for the travel bank on the 4-vCPU CVM) and prints the attested configuration digest. `infra/ccr-spike-user-data.sh` reproduces the
hardware-binding spike. `analysis/scripts/ccr_live_eval.py` drives the live HTTPS endpoint, verifies every response with
`tools/verify` and compares with the offline pipeline (E6). The reported run (`results/ccr/live/`) used a client on the VM itself and takes about 25 minutes
(200 requests, resumable: responses are appended to `raw.jsonl`):
```bash
python analysis/scripts/ccr_live_eval.py --base https://127.0.0.1 --cert /opt/cci/tls/cert.pem \
       --scores results/scores/banks/travel --data data/clinc150/banks/travel --out ~/live \
       --verifier tools/verify/dist/ccr-verify.mjs --registry tools/verify/registry.json --deploy-json /opt/cci/release/last-deploy.json
```
`tools/verify/registry.json` pins the configuration digest of the deployment the paper reports; a new deployment of the same commit gives the same digest
(the table root was identical in two independent ceremonies), a different commit of `src/webapp` gives a new one (`release/pin_release.py` adds it).

The demo sits behind an optional access password that the TLS front end checks (`src/tls-proxy/server.js`, installed by `deploy-ccr.sh`). Its SHA-256 is set once on the VM with
`sudo infra/ccr-gate-domain.sh gate` (the same script sets up a public domain with a Let's Encrypt certificate), stays in `/etc/cci/tls-proxy.env` across redeploys, and is not in this repository.
`bash src/tls-proxy/test-proxy.sh` tests the gate, the certificates (SNI), the ACME challenges, the redirects and streaming locally with throw-away certificates (needs node, curl and openssl).
None of this touches the attested service (`src/webapp`) or its configuration digest.
Deployments are done by hand (no CI/CD) and recorded in `results/deploy/<date>/`: the commit, the tree and proxy hashes compared with GitHub, the gate checked from outside and a short live evaluation verified with the standalone verifier.

## 4. Python <-> TypeScript parity
`analysis/scripts/ccr_parity_vectors.py` writes `src/webapp/lib/ccr/parity.json`; `npm test` checks that the TypeScript
service reproduces canonical JSON, hashes, text normalisation, fixed-point conversion, p-values and decisions exactly.

## 5. Logs and evidence of the VM runs
`results/vm_logs/` holds the logs of everything that ran on the confidential VM (scoring queues, deployments, the live evaluation, service journals, system logs, configuration as
deployed, attestation artifacts) as a sanitised copy: see its `README.md` and `REDACTIONS.md`; `results/vm_logs/audited_run_<run>/` has the VM's own system logs around the audited run. Two checks:
```bash
cd results/scores && sha256sum -c ../vm_logs/1_scoring_runs/score_files.sha256       # the released score files are what the VM produced
mkdir /tmp/proofs && tar xzf results/vm_logs/3_live_evaluation_E6/live_outputs/proofs.tar.gz -C /tmp/proofs
node tools/verify/dist/ccr-verify.mjs /tmp/proofs/proofs/0101.json --registry tools/verify/registry.json   # one of the 200 live responses: result: GREEN
```

## 6. The audited execution
`results/audit/<run>/` is the bundle of the execution reported in the paper; `docs/AUDIT.md` explains what it contains and what it proves. To check it:
`python tools/audit/verify_run.py results/audit/<run> [--rederive]` (standard library; `pip install cryptography` also verifies the signatures of the attestation tokens).
To produce your own audited execution on a confidential VM with a local vLLM server: `python analysis/scripts/ccr_audited_run.py --repo . --out ~/audit_runs/mine
--analysis-python /path/to/venv/bin/python` (about 10.5 hours; `--smoke 1` first; `--resume` continues an interrupted run). To spot-check the logged log-probabilities on your own
Gemma-3-1B-it server: `python tools/audit/spotcheck.py results/audit/<run> --url http://127.0.0.1:8000/v1/completions`.
`results/run1/` holds the first execution (not audited); `results/audit/<run>.COMPARISON.md` compares the two.
