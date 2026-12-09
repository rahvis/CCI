#!/usr/bin/env python3
"""Plan B main analysis (ten domain banks): score files -> results.json, paper macros, Table I, Fig. 2.

    ccr_analyze_banks.py --scores DIR_OF_BANK_DIRS --out RESULTS_DIR --paper PAPER_DIR [--gate gate.json] [--gate-k50 g50.json] [--live live.json] [--logs LOGS_DIR]
    ccr_analyze_banks.py --synthetic ...
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import analysis, banks, report, runtime, scores, sim, spec  # noqa: E402
from ccr.io import write_json  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scores"); ap.add_argument("--out", required=True); ap.add_argument("--paper", required=True)
    ap.add_argument("--gate"); ap.add_argument("--gate-k50"); ap.add_argument("--live"); ap.add_argument("--variant")
    ap.add_argument("--logs", help="directory with the VM scorer logs (vm_k50_dev.log, vm_banks_main.log): compute time of the experiments")
    ap.add_argument("--synthetic", action="store_true"); ap.add_argument("--boot", type=int, default=500)
    ap.add_argument("--meta", help="data/ccr_banks/meta.json: expected task sizes; banks with incomplete score files are rejected")
    ap.add_argument("--allow-partial", action="store_true", help="analyse only the complete banks instead of failing")
    a = ap.parse_args()
    S = spec.load()
    alpha = S["alpha"]
    variant = a.variant or S["score"]
    out, paper = Path(a.out), Path(a.paper)
    if a.synthetic:
        sd = Path(tempfile.mkdtemp())
        sim.write_synthetic_banks(sd, names=("a", "b", "c"), pool_banks=("a", "b"), dev_banks=("a", "b"))
    else:
        sd = Path(a.scores)
    names = sorted(p.name for p in sd.iterdir() if (p / "test_in.jsonl").exists())
    if a.meta:
        meta = json.loads(Path(a.meta).read_text())["banks"]
        complete, incomplete = [], []
        for n in names:
            ok = all((sd / n / f"{task}.jsonl").exists() and sum(1 for _ in open(sd / n / f"{task}.jsonl")) == meta[n]["counts"][task]
                     for task in ("cal_val", "test_in", "test_oos_native", "test_oos_unknown"))
            (complete if ok else incomplete).append(n)
        if incomplete and not a.allow_partial:
            raise SystemExit(f"incomplete banks (use --allow-partial to skip them): {incomplete}")
        names = complete
    bl = [banks.load_bank(sd, n) for n in names]
    K = bl[0].K
    res: dict = {"design": "domain-banks", "variant": variant, "alpha": alpha, "banks": names,
                 "counts": {"K": K, "banks": len(bl), "cal_per_bank": int(len(bl[0].cal_true["y"])), "cal": int(sum(len(b.cal_true["y"]) for b in bl)),
                            "test_in": int(sum(len(b.test_in.y) for b in bl)), "oos_native": int(sum(len(b.nat.y) for b in bl)),
                            "oos_unknown": int(sum(len(b.unk.y) for b in bl))}}
    for key, arg in (("gate", a.gate), ("gate_k50", a.gate_k50)):
        if arg and Path(arg).exists():
            res[key] = json.loads(Path(arg).read_text())
    res["table_by_alpha"], res["per_bank"] = {}, {}
    for al in (0.05, 0.1, 0.2):
        rows, per_bank = banks.table_pooled(bl, variant, al)
        res["table_by_alpha"][str(al)] = rows
        if al == alpha:
            res["table"], res["per_bank"] = rows, per_bank
    res["floor"] = banks.floor_pooled(bl, alpha)
    res["ood"] = banks.ood_pooled(bl, variant)
    res["exploratory_gate"] = banks.input_gates(bl, variant)
    n_deploy = int(np.median([len(np.where(bl[0].cal_true["y"] == c)[0]) for c in range(K)]))
    res["n_deploy"] = n_deploy
    res["attack"], res["resplit"] = banks.attack_pooled(bl, variant, alpha, n_deploy, resplit_ny=tuple(sorted({n_deploy, 50, 120})))

    # bootstrap CIs for the headline CCR metrics (pooled test queries)
    hits, sizes, esc, nat, unk = [], [], [], [], []
    for b in bl:
        _, inset = analysis.mondrian_sets(scores.nonconf_true(variant, b.cal_true), b.cal_true["y"], analysis.nc_matrix(b.test_in, variant, K), K, alpha)
        hits.append(inset[np.arange(len(b.test_in.y)), b.test_in.y]); sizes.append(inset.sum(1)); esc.append(inset.sum(1) == 0)
        for f, lst in ((b.nat, nat), (b.unk, unk)):
            lst.append(analysis.mondrian_sets(scores.nonconf_true(variant, b.cal_true), b.cal_true["y"], analysis.nc_matrix(f, variant, K), K, alpha)[1].sum(1) == 0)
    cat = lambda x: np.concatenate(x).astype(float)
    res["ci95"] = {k: analysis.bootstrap_ci(np.mean, [cat(v)], a.boot) for k, v in
                   (("coverage", hits), ("mean_set_size", sizes), ("false_escalation", esc), ("oos_native_recall", nat), ("oos_unknown_recall", unk))}
    # spread across banks (the 10 replicates)
    ours = res["per_bank"]
    res["across_banks"] = {m: {"mean": float(np.mean([ours[n]["ours"][m] for n in names])), "sd": float(np.std([ours[n]["ours"][m] for n in names])),
                               "min": float(np.min([ours[n]["ours"][m] for n in names])), "max": float(np.max([ours[n]["ours"][m] for n in names]))}
                           for m in ("coverage", "min_class_coverage", "mean_set_size", "false_escalation", "oos_native_recall", "oos_unknown_recall", "wrong_answer_rate")}
    if a.live and Path(a.live).exists():
        res["live"] = json.loads(Path(a.live).read_text())
    if a.logs and (Path(a.logs) / "vm_banks_main.log").exists():
        res["runtime"] = runtime.runtime_summary(Path(a.logs), res.get("live"), Path(a.live).parent if a.live else None)
    gen = paper / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    (gen / "ccr_macros.tex").write_text(report.macros(res))
    (gen / "table1.tex").write_text(report.table1(res["table"]))
    report.figure(res, paper / "figures" / "fig_results.pdf")
    res["ood"].pop("_curves")
    write_json(out / "results.json", res)
    o = res["table"]["ours"]
    print("banks:", names)
    print({k: round(float(o[k]), 3) for k in ("coverage", "min_class_coverage", "mean_set_size", "singleton_rate", "false_escalation", "wrong_answer_rate", "oos_native_recall", "oos_unknown_recall")})
    print("floor gamma (T=1) mean/min/max:", {k: round(res["floor"]["T1"][k], 3) for k in ("gamma", "gamma_min", "gamma_max")}, "banks with floor>alpha:", res["floor"]["T1"]["banks_floor_gt_alpha"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
