"""Synthetic score generator with the same record format as the VM scorer (for tests and dry runs)."""
from __future__ import annotations

import numpy as np


def make_records(K=6, per=30, n_oos=40, seed=0, sep=3.0, kind_in="in", tok=9):
    """Gaussian log-likelihood model: the true intent explains the query `sep` nats better than generic."""
    rng = np.random.default_rng(seed)
    def rec(i, y, kind, cands):
        n = int(rng.integers(5, 14))
        base = -3.0 * n + rng.normal(0, 1.5)           # query-intrinsic log-likelihood (same for all candidates)
        gen = base + rng.normal(0, 0.3)
        s = []
        for c in cands:
            if c == K:
                s.append(gen)
            else:
                bonus = sep * (1 if (y == c and kind == "in") else 0) + rng.normal(0, 0.8) - 0.4
                s.append(gen + bonus)
        return {"id": f"{kind}:{i}", "kind": kind, "y": y, "cands": list(cands), "s": [round(float(v), 6) for v in s],
                "n": [n] * len(cands), "tok": 0}
    full = list(range(K + 1))
    out = {"cal_true": [], "test_in": [], "oos": []}
    i = 0
    for y in range(K):
        for _ in range(per):
            out["cal_true"].append(rec(i, y, "in", [y, K])); i += 1
            out["test_in"].append(rec(i, y, "in", full)); i += 1
    for _ in range(n_oos):
        out["oos"].append(rec(i, -1, "oos_native", full)); i += 1
    return out


def write_synthetic_banks(root, names=("a", "b", "c"), K=15, seed=0, pool_banks=("a",), dev_banks=("a",)):
    """Writes the same file layout as the VM runner (results/scores/banks/<bank>/<task>.jsonl)."""
    import json
    from pathlib import Path

    root = Path(root)
    for bi, nm in enumerate(names):
        d = root / nm
        d.mkdir(parents=True, exist_ok=True)
        r = make_records(K=K, per=20, n_oos=0, seed=seed + 10 * bi)          # cal: 20 per intent (true + generic), plus full test-like
        rr = make_records(K=K, per=15, n_oos=130, seed=seed + 10 * bi + 1)   # test: 15 per intent, OOS 130
        calfull = make_records(K=K, per=6, n_oos=0, seed=seed + 10 * bi + 2)["test_in"]
        cal_rows = [x for x in calfull] + r["cal_true"]
        # keep only 6 full records per intent first (the all-K subset), then the [y, K] records
        def dump(rows, path):
            with open(path, "w") as fh:
                for x in rows:
                    fh.write(json.dumps(x) + "\n")
        dump(cal_rows, d / "cal_val.jsonl")
        dump(rr["test_in"], d / "test_in.jsonl")
        dump(rr["oos"][:60], d / "test_oos_native.jsonl")
        dump([dict(x, kind="oos_unknown") for x in rr["oos"][60:120]], d / "test_oos_unknown.jsonl")
        if nm in pool_banks:
            dump(make_records(K=K, per=100, n_oos=0, seed=seed + 10 * bi + 3)["cal_true"], d / "pool_train.jsonl")
        if nm in dev_banks:
            dump(rr["test_in"][: K * 3], d / "dev_eval.jsonl")
            dump(rr["oos"][120:], d / "dev_oos.jsonl")
            dump(r["cal_true"], d / "dev_cal.jsonl")
