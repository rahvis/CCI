#!/usr/bin/env bash
# Runs ON the confidential VM.  Gemma-3-1B-it via the local vLLM server, CPU only, no GPU.
# Alternates datasets in rounds so that an early STOP leaves both balanced.  Fails loudly.
set -u
cd ~/cil
LOG=out/main.log
rm -f STOP
echo "[main] waiting for the pilot to finish: $(date -u +%FT%TZ)" >> $LOG
while ! grep -q PILOT_DONE out/pilot.log 2>/dev/null; do sleep 20; done
echo "[main] start: $(date -u +%FT%TZ)" >> $LOG
run() {   # dataset, number of NEW queries to score this round
  python3 vm_scorer.py --queries data/$1/queries.jsonl --labels data/$1/labels.json --fmt channel \
      --out out/main_$1_channel.jsonl --batch 8 --parallel 3 --window 2 --limit $2 --stop-file STOP >> $LOG 2>&1
  rc=$?
  if [ $rc -ne 0 ]; then echo "[main] FAILED rc=$rc on $1: $(date -u +%FT%TZ)" >> $LOG; exit $rc; fi
}
for r in 1 2 3 4; do
  [ -e STOP ] && break
  run clinc150 $([ $r -lt 4 ] && echo 220 || echo 215)     # totals 875 = 700 in-scope + 175 OOS
  [ -e STOP ] && break
  run banking77 175                                         # totals 700 = 525 known + 175 unknown
done
echo "[main] MAIN_DONE: $(date -u +%FT%TZ)" >> $LOG
