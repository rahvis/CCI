#!/usr/bin/env bash
# Runs ON the VM: dev scoring for gate G1 (dev_cal, dev_eval, dev_oos). Sequential, resumable.
set -uo pipefail
cd ~/ccr
mkdir -p out
for t in dev_eval dev_cal dev_oos; do
  python3 ccr_scorer.py --queries data/tasks/$t.jsonl --labels data/scoring_labels.json --out out/$t.jsonl \
    --stop-file ~/ccr/STOP >> out/dev.log 2>&1
done
echo "[dev] DEV_DONE: $(date -u +%FT%TZ)" >> out/dev.log
