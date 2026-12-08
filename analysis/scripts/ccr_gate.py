#!/usr/bin/env python3
"""Design gate G1 of the FIRST design (K = 50 intents) on the development split (never on test data).
Usage: ccr_gate.py SCORES_DIR OUT.json   (needs dev_eval and dev_cal score files; dev_oos is optional)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import analysis  # noqa: E402

K = 50
GATE_ACC, GATE_SET = 0.45, 8.0


def main(d: str, out: str) -> int:
    d = Path(d)
    ev = analysis.load_full(d / "dev_eval.jsonl", K)
    oos = analysis.load_full(d / "dev_oos.jsonl", K) if (d / "dev_oos.jsonl").exists() else None
    cal = analysis.load_true(d / "dev_cal.jsonl", K)
    res = analysis.gate(ev, oos, cal, K, 0.1)
    order = ["llr_mean", "llr_sum", "plain_mean", "plain_sum"]
    verdict = {"gate": {"min_top1_accuracy": GATE_ACC, "max_mean_set_size_at_alpha_0.1": GATE_SET}, "variants": res}
    chosen = None
    for v in ("llr_mean", "llr_sum"):   # pre-registered fallback order
        if res[v]["top1_accuracy"] >= GATE_ACC and res[v]["mean_set_size"] <= GATE_SET:
            chosen = v
            break
    verdict["chosen_variant"] = chosen
    verdict["passed"] = chosen is not None
    Path(out).write_text(json.dumps(verdict, indent=1))
    print(f"top-1 accuracy (dev, K={K}): {res['llr_mean']['top1_accuracy']:.3f}   n_eval={res['llr_mean']['n_eval']}  n_cal={res['llr_mean']['n_cal']}")
    print(f"{'variant':12s} {'cover':>6s} {'|C|':>6s} {'med|C|':>6s} {'single':>6s} {'falseEsc':>8s} {'OOSrecall':>9s}")
    for v in order:
        r = res[v]
        print(f"{v:12s} {r['coverage']:6.3f} {r['mean_set_size']:6.2f} {r['median_set_size']:6.1f} {r['singleton_rate']:6.3f} {r['false_escalation']:8.3f} {(r['oos_recall'] if r['oos_recall'] is not None else float('nan')):9.3f}")
    print("G1:", "PASS" if verdict["passed"] else "FAIL", "chosen:", chosen)
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
