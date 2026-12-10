#!/usr/bin/env python3
"""Compare two executions of the experiment (score files and results): how reproducible is scoring with Gemma on this CPU?

    ccr_compare_runs.py --a-scores DIR --b-scores DIR --a-results results.json --b-results results.json [--a-k50 DIR --b-k50 DIR] --out COMPARISON.md

Reads score files (one JSON line per query: ``id``, ``cands``, ``s`` = summed log-probability of the scored span per candidate, ``n``, ``tok``) of two
executions, matches queries by id (file order differs between executions: requests finish in a different order), and reports how many scores are
identical, the size of the differences, and which published numbers changed. Standard library plus ``ccr.compare``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr.compare import diff_leaves  # noqa: E402

HEADLINE = ("coverage", "mean_set_size", "singleton_rate", "false_escalation", "wrong_answer_rate", "oos_native_recall", "oos_unknown_recall",
            "oos_native_answered", "oos_unknown_answered")


def load(path: Path):
    return {r["id"]: r for r in (json.loads(l) for l in path.read_text().splitlines() if l.strip())}


def compare_dirs(a: Path, b: Path):
    rows, tot = [], {"files": 0, "queries": 0, "prompts": 0, "identical": 0, "ids_only_a": 0, "ids_only_b": 0, "max": 0.0, "n_differs": 0, "tok_differs": 0}
    diffs = []
    for fb in sorted(b.rglob("*.jsonl")):
        rel = fb.relative_to(b)
        fa = a / rel
        if not fa.exists():
            rows.append((rel.as_posix(), "missing in A", 0, 0, 0.0))
            continue
        A, B = load(fa), load(fb)
        tot["files"] += 1
        tot["ids_only_a"] += len(set(A) - set(B))
        tot["ids_only_b"] += len(set(B) - set(A))
        same = n = 0
        mx = 0.0
        for i in sorted(set(A) & set(B)):
            x, y = A[i], B[i]
            tot["queries"] += 1
            if x["cands"] != y["cands"] or x["n"] != y["n"]:
                tot["n_differs"] += 1
            if x["tok"] != y["tok"]:
                tot["tok_differs"] += 1
            for u, v in zip(x["s"], y["s"]):
                n += 1
                tot["prompts"] += 1
                if u == v:
                    same += 1
                    tot["identical"] += 1
                else:
                    d = abs(u - v)
                    diffs.append(d)
                    mx = max(mx, d)
        tot["max"] = max(tot["max"], mx)
        rows.append((rel.as_posix(), "ok", n, same, mx))
    return rows, tot, sorted(diffs)


def quantile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    return sorted_vals[min(len(sorted_vals) - 1, int(q * len(sorted_vals)))]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a-scores", required=True, type=Path)
    ap.add_argument("--b-scores", required=True, type=Path)
    ap.add_argument("--a-k50", type=Path)
    ap.add_argument("--b-k50", type=Path)
    ap.add_argument("--a-results", required=True, type=Path)
    ap.add_argument("--b-results", required=True, type=Path)
    ap.add_argument("--a-name", default="first execution (2026-12-08, not audited)")
    ap.add_argument("--b-name", default="second execution (2026-12-10, audited)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--json", type=Path, help="also write the statistics as JSON (for the paper's macros)")
    a = ap.parse_args()
    stats = {}
    out = ["# The two executions of the experiment compared", "",
           f"A = {a.a_name}; B = {a.b_name}. Same code for scoring and analysis (B adds logging), same data, same model weights, same server settings, same VM.", ""]
    for label, da, db in (("domain banks (`scores/banks`)", a.a_scores, a.b_scores), ("first design, K = 50 gate (`scores/k50`)", a.a_k50, a.b_k50)):
        if not da or not db or not Path(da).exists() or not Path(db).exists():
            continue
        rows, t, diffs = compare_dirs(Path(da), Path(db))
        stats["banks" if "banks" in label else "k50"] = {**t, "differing": len(diffs), "median_abs_diff": quantile(diffs, .5), "p95_abs_diff": quantile(diffs, .95)}
        out += [f"## Scores: {label}", "",
                f"* {t['files']} files, {t['queries']} queries matched by id, {t['prompts']} prompt scores compared.",
                f"* **{t['identical']} of {t['prompts']} scores are bit-identical** ({100.0 * t['identical'] / max(t['prompts'], 1):.4f}%); {len(diffs)} differ.",
                f"* largest |difference| of a summed log-probability: {t['max']:.3e}"
                + (f"; median {quantile(diffs, .5):.1e}, 95th percentile {quantile(diffs, .95):.1e}" if diffs else ""),
                f"* queries only in A: {t['ids_only_a']}, only in B: {t['ids_only_b']}; span lengths or candidate lists that differ: {t['n_differs']}; token counts that differ: {t['tok_differs']}.", ""]
        bad = [r for r in rows if r[1] != "ok" or r[3] != r[2]]
        if bad:
            out += ["| file | status | scores | identical | max abs diff |", "|---|---|---|---|---|"] + [f"| `{r[0]}` | {r[1]} | {r[2]} | {r[3]} | {r[4]:.2e} |" for r in bad[:40]] + [""]
    ra, rb = json.loads(a.a_results.read_text()), json.loads(a.b_results.read_text())
    d = diff_leaves(rb, ra, rtol=1e-9, atol=1e-9)
    out += ["## results.json", "", f"* {len(d)} leaves differ beyond floating-point noise (relative tolerance 1e-9)." if d else "* every value of `results.json` is equal up to floating-point noise (relative tolerance 1e-9).", ""]
    ta, tb = ra["table"]["ours"], rb["table"]["ours"]
    out += ["| headline metric (CCR, pooled) | A | B |", "|---|---|---|"]
    for k in HEADLINE:
        out.append(f"| {k} | {ta[k]:.6f} | {tb[k]:.6f} |")
    if "ci95" in ra and "ci95" in rb:
        for k in ("coverage", "mean_set_size"):
            out.append(f"| 95% bootstrap CI of {k} | {ra['ci95'][k][0]:.4f} to {ra['ci95'][k][1]:.4f} | {rb['ci95'][k][0]:.4f} to {rb['ci95'][k][1]:.4f} |")
    out += ["", "The bootstrap resamples the test queries in file order; the order in which requests finish differs between executions, so intervals can differ in the last digits even when every score is identical.", ""]
    if d:
        out += ["### Differing values (first 40)", "", "| path | A | B |", "|---|---|---|"] + [f"| `{p}` | {y} | {x} |" for p, x, y in d[:40]] + [""]
    stats["results_differing_leaves"] = len(d)
    if a.json:
        a.json.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    a.out.write_text("\n".join(out) + "\n")
    print("\n".join(out[:14]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
