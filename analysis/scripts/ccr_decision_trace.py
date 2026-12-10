#!/usr/bin/env python3
"""Per-query decision trace of the CCR router, derived from the score files with the released analysis code.

    ccr_decision_trace.py --scores DIR_OF_BANK_DIRS --meta data/clinc150/banks/meta.json --out TRACE_DIR

Writes (deterministic bytes):
  calibration_tables.json   per bank and intent: the sorted calibration nonconformity scores (the "table" the p-values are counted against)
  decisions.jsonl.gz        one line per test query of the CCR router: bank, set (in / nat / unk), id, true intent, nonconformity score per intent
                            ("nc"), the count of calibration scores at least as large ("cnt"), set size, decision, hit
  trace_summary.json        the headline metrics recomputed from those lines with plain Python (no numpy): what an auditor can compare with results.json

The trace uses the same functions as ccr_analyze_banks.py (ccr.banks.load_bank, ccr.pvalues.Mondrian); it adds no analysis choice. From the tables and
the scores alone, ``cnt`` (hence p = (1 + cnt) / (n + 1), the set {p > alpha} and the decision) can be recomputed with integer arithmetic.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr import analysis, banks, scores, spec  # noqa: E402
from ccr.pvalues import Mondrian  # noqa: E402
from ccr.router import ANSWER, ESCALATE, NAMES, decisions  # noqa: E402


def num(x):
    return None if x is None else int(x)


def summarize(lines):
    """Metrics from trace lines with plain Python (definitions as in ccr.banks.pooled_metrics)."""
    def rate(sel, f):
        sel = list(sel)
        return sum(1 for r in sel if f(r)) / len(sel) if sel else None
    ins = [r for r in lines if r["set"] == "in"]
    nat = [r for r in lines if r["set"] == "nat"]
    unk = [r for r in lines if r["set"] == "unk"]
    return {
        "coverage": rate(ins, lambda r: r["hit"]), "mean_set_size": sum(r["size"] for r in ins) / len(ins),
        "singleton_rate": rate(ins, lambda r: r["size"] == 1), "answer_rate": rate(ins, lambda r: r["decision"] == "answer"),
        "false_escalation": rate(ins, lambda r: r["decision"] == "escalate"), "wrong_answer_rate": rate(ins, lambda r: r["decision"] == "answer" and not r["hit"]),
        "oos_native_recall": rate(nat, lambda r: r["decision"] == "escalate"), "oos_unknown_recall": rate(unk, lambda r: r["decision"] == "escalate"),
        "oos_native_answered": rate(nat, lambda r: r["decision"] == "answer"), "oos_unknown_answered": rate(unk, lambda r: r["decision"] == "answer"),
        "oos_native_mean_set": sum(r["size"] for r in nat) / len(nat), "oos_unknown_mean_set": sum(r["size"] for r in unk) / len(unk),
        "n_in": len(ins), "n_native": len(nat), "n_unknown": len(unk)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scores", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    S = spec.load()
    alpha, variant = S["alpha"], S["score"]
    sd, out = Path(a.scores), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads(Path(a.meta).read_text())["banks"]
    names = sorted(n for n in meta if all((sd / n / f"{t}.jsonl").exists() for t in ("cal_val", "test_in", "test_oos_native", "test_oos_unknown")))
    tables, lines = {}, []
    for n in names:
        b = banks.load_bank(sd, n)
        nc_cal = scores.nonconf_true(variant, b.cal_true)
        m = Mondrian(nc_cal, b.cal_true["y"], b.K)
        tables[n] = {"n": [int(x) for x in m.n], "sorted_nc": [[float(v) for v in arr] for arr in m.sorted]}
        for tag, f in (("in", b.test_in), ("nat", b.nat), ("unk", b.unk)):
            nc = analysis.nc_matrix(f, variant, b.K)
            P = m.pvalues(nc)
            inset = P > alpha
            cnt = np.rint(P * (m.n[None, :] + 1.0) - 1.0).astype(int)
            dec = decisions(inset)
            for i in range(len(f.ids)):
                y = num(f.y[i]) if tag == "in" else None
                lines.append({"bank": n, "set": tag, "id": str(f.ids[i]), "y": y, "nc": [float(v) for v in nc[i]], "cnt": [int(v) for v in cnt[i]],
                              "size": int(inset[i].sum()), "decision": NAMES[int(dec[i])], "hit": bool(inset[i, y]) if y is not None else None})
    (out / "calibration_tables.json").write_text(json.dumps({"alpha": alpha, "variant": variant, "banks": tables}, sort_keys=True, separators=(",", ":")) + "\n")
    body = "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in lines).encode()
    with open(out / "decisions.jsonl.gz", "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        gz.write(body)
    summary = {"alpha": alpha, "variant": variant, "banks": names, "queries": len(lines), "decisions_sha256": hashlib.sha256(body).hexdigest(), "pooled": summarize(lines),
               "per_bank": {n: summarize([r for r in lines if r["bank"] == n]) for n in names}}
    (out / "trace_summary.json").write_text(json.dumps(summary, sort_keys=True, indent=1) + "\n")
    p = summary["pooled"]
    print(f"decision trace: {len(lines)} queries in {len(names)} banks; coverage {p['coverage']:.4f} mean |C| {p['mean_set_size']:.3f} "
          f"false escalation {p['false_escalation']:.4f} OOS escalated {p['oos_native_recall']:.3f}/{p['oos_unknown_recall']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
