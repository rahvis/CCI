#!/usr/bin/env python3
"""Design gate G1 of the domain-bank design (Plan B): pooled over the dev banks, development data only.
Usage: ccr_gate_banks.py BANKS_SCORES_DIR OUT.json [bank1 bank2 ...]   (default dev banks: banking travel)"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import analysis, scores  # noqa: E402

K = 15
GATE_ACC, GATE_SET = 0.45, 8.0


def main(d: str, out: str, names) -> int:
    d = Path(d)
    per = {}
    for n in names:
        ev = analysis.load_full(d / n / "dev_eval.jsonl", K)
        oos = analysis.load_full(d / n / "dev_oos.jsonl", K)
        cal = analysis.load_true(d / n / "dev_cal.jsonl", K)
        per[n] = analysis.gate(ev, oos, cal, K, 0.1)
    pooled = {}
    for v in scores.VARIANTS:
        w = np.array([per[n][v]["n_eval"] for n in names], float)
        wo = np.array([per[n][v]["n_oos"] for n in names], float)
        pooled[v] = {k: float(np.sum([per[n][v][k] * w[i] for i, n in enumerate(names)]) / w.sum())
                     for k in ("top1_accuracy", "coverage", "mean_set_size", "singleton_rate", "false_escalation")}
        pooled[v]["oos_recall"] = float(np.sum([per[n][v]["oos_recall"] * wo[i] for i, n in enumerate(names)]) / wo.sum())
        pooled[v]["n_eval"] = int(w.sum())
        pooled[v]["n_oos"] = int(wo.sum())
    chosen = next((v for v in ("llr_mean", "llr_sum") if pooled[v]["top1_accuracy"] >= GATE_ACC and pooled[v]["mean_set_size"] <= GATE_SET), None)
    verdict = {"design": "domain-banks", "dev_banks": list(names), "gate": {"min_top1_accuracy": GATE_ACC, "max_mean_set_size_at_alpha_0.1": GATE_SET},
               "variants": pooled, "per_bank": per, "chosen_variant": chosen, "passed": chosen is not None}
    Path(out).write_text(json.dumps(verdict, indent=1))
    print(f"{'variant':12s} {'acc':>6s} {'cover':>6s} {'|C|':>6s} {'single':>6s} {'falseEsc':>8s} {'OOSrecall':>9s}")
    for v in ("llr_mean", "llr_sum", "plain_mean", "plain_sum"):
        r = pooled[v]
        print(f"{v:12s} {r['top1_accuracy']:6.3f} {r['coverage']:6.3f} {r['mean_set_size']:6.2f} {r['singleton_rate']:6.3f} {r['false_escalation']:8.3f} {r['oos_recall']:9.3f}")
    print("G1 (banks):", "PASS" if verdict["passed"] else "FAIL", "chosen:", chosen)
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:] or ["banking", "travel"]))
