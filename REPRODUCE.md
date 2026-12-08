# Reproducing the results

All steps are CPU-only. Numbers from different hardware differ in the last digits of the log-probabilities; the conclusions
(per-intent coverage, the floor, selection attack) do not depend on them.

## 0. Layout of the released data
* `data/clinc150/raw/{data_full.json,domains.json,LICENSE}` - official CLINC150 (sha256 in `data/clinc150/SHA256SUMS`).
* `data/clinc150/banks/<domain>/` - one bank per CLINC150 domain (15 intents): `tasks/*.jsonl` (calibration = the whole official val split,
  test, OOS, and for the dev/pool banks the dev and pool tasks), `intents.json`, `labels.json`, `scoring_labels.json`; `banks/meta.json` has counts and hashes.
  Rebuild and compare: `python analysis/scripts/ccr_prepare_banks.py data/clinc150/raw /tmp/banks && diff -r /tmp/banks data/clinc150/banks`.
* `data/clinc150/k50_gate/` - the first design (K = 50 intents, 5 per domain): only its development tasks, kept because its pre-declared gate failed
  (`ccr_prepare_data.py` rebuilds them, `ccr_gate.py` evaluates the gate).
* `results/scores/banks/<domain>/*.jsonl` - raw teacher-forced log-probabilities from the confidential VM (one line per query; `cands`,
  `s` = summed token log-probs of the query span, `n` = span length). Label index 15 is the generic prompt.

## 1. Re-analysis (minutes, any laptop)
```bash
cd analysis && python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest -q                                              # 30+ tests: p-values, floor, selection attack, data builder, pipeline
python scripts/ccr_analyze_banks.py --scores ../results/scores/banks --gate ../results/ccr/gate_banks.json \
       --gate-k50 ../results/ccr/gate_k50.json --live ../results/ccr/live.json --out /tmp/ccr_out --paper /tmp/ccr_paper
diff <(python -c "import json;print(json.load(open('/tmp/ccr_out/results.json'))['table']['ours'])") \
     <(python -c "import json;print(json.load(open('../results/ccr/results.json'))['table']['ours'])")
```

## 2. Re-scoring with Gemma (hours; any vLLM server, e.g. the CVM)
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
ceremony (about 4 minutes for the travel bank) and prints the attested configuration digest. `infra/ccr-spike-user-data.sh` reproduces the
hardware-binding spike. `analysis/scripts/ccr_live_eval.py` drives the live HTTPS endpoint, verifies every response with
`tools/verify` and compares with the offline pipeline (E6).

## 4. Python <-> TypeScript parity
`analysis/scripts/ccr_parity_vectors.py` writes `src/webapp/lib/ccr/parity.json`; `npm test` checks that the TypeScript
service reproduces canonical JSON, hashes, text normalisation, fixed-point conversion, p-values and decisions exactly.
