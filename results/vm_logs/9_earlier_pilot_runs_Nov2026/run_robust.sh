#!/usr/bin/env bash
# Runs ON the confidential VM (Gemma-3-1B-it, CPU only).  Waits for the main run, then scores channel_desc on the first
# 200 queries of each pool (Addendum 1 and 3).  Fails loudly.
set -u
cd ~/cil
LOG=out/robust.log
echo "[robust] waiting for MAIN_DONE: $(date -u +%FT%TZ)" >> $LOG
while ! grep -q "MAIN_DONE" out/main.log 2>/dev/null; do
  if grep -q "FAILED" out/main.log 2>/dev/null; then echo "[robust] main failed; not starting" >> $LOG; exit 1; fi
  sleep 30
done
echo "[robust] start: $(date -u +%FT%TZ)" >> $LOG
for ds in clinc150 banking77; do
  python3 vm_scorer.py --queries data/$ds/queries.jsonl --labels data/$ds/labels.json --fmt channel_desc \
      --out out/robust_${ds}_channel_desc.jsonl --batch 8 --parallel 3 --window 2 --limit 200 --stop-file STOP_ROBUST >> $LOG 2>&1
  rc=$?
  if [ $rc -ne 0 ]; then echo "[robust] FAILED rc=$rc on $ds: $(date -u +%FT%TZ)" >> $LOG; exit $rc; fi
done
echo "[robust] ROBUST_DONE: $(date -u +%FT%TZ)" >> $LOG
