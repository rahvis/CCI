#!/usr/bin/env bash
# Runs ON the VM. Pilot to choose a prompt format on the held-out dev sets (never the evaluation pools).
set -u
cd ~/cil
for ds in clinc150 banking77; do
  for fmt in channel direct channel_desc; do
    out=out/pilot_${ds}_${fmt}.jsonl
    python3 vm_scorer.py --queries data/$ds/dev_queries.jsonl --labels data/$ds/dev_labels.json \
        --fmt $fmt --out $out --batch 8 --parallel 3 --window 2 >> out/pilot.log 2>&1
  done
done
echo "PILOT_DONE $(date -u +%FT%TZ)" >> out/pilot.log
