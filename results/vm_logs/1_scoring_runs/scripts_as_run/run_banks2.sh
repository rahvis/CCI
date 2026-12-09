#!/usr/bin/env bash
# Runs ON the VM. Usage: ccr_run_banks.sh dev|main   (sequential, resumable; stop with: touch ~/ccr/STOP)
set -uo pipefail
cd ~/ccr
mkdir -p out/banks
run() {
  local b="$1" t="$2"
  mkdir -p "out/banks/$b"
  echo "[banks] start $b $t $(date -u +%T)" >> out/banks.log
  python3 ccr_scorer.py --queries "data/banks/$b/tasks/$t.jsonl" --labels "data/banks/$b/scoring_labels.json" \
    --out "out/banks/$b/$t.jsonl" --stop-file ~/ccr/STOP >> out/banks.log 2>&1
}
case "${1:-main}" in
  dev)   # K=50 dev_cal (formal gate G1 of the K=50 design), then the dev slices of the two dev banks
    python3 ccr_scorer.py --queries data/tasks/dev_cal.jsonl --labels data/scoring_labels.json --out out/dev_cal.jsonl \
      --stop-file ~/ccr/STOP >> out/dev.log 2>&1
    for b in banking travel; do for t in dev_cal dev_eval dev_oos; do run "$b" "$t"; done; done
    echo "[banks] DEV_DONE $(date -u +%FT%TZ)" >> out/banks.log ;;
  main)  # the demo bank (travel) and the other two pool banks first (pool_train feeds the selection-attack analysis), then the other seven banks
    for b in travel banking credit_cards; do
      for t in cal_val test_in test_oos_native test_oos_unknown pool_train; do run "$b" "$t"; done
    done
    for b in home auto_and_commute kitchen_and_dining meta small_talk utility work; do
      for t in cal_val test_in test_oos_native test_oos_unknown; do run "$b" "$t"; done
    done
    echo "[banks] MAIN_DONE $(date -u +%FT%TZ)" >> out/banks.log ;;
esac
