#!/usr/bin/env python3
"""Cross-language test vectors: Python computes, the TypeScript service must reproduce them exactly.
Usage: ccr_parity_vectors.py OUT.json"""
from __future__ import annotations

import json
import math
import random
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402

from ccr import spec  # noqa: E402
from ccr.canon import canon, sha256_hex  # noqa: E402
from ccr.pvalues import Mondrian  # noqa: E402
from ccr.text import normalize  # noqa: E402

SPEC = spec.load()
SCALE = SPEC["fixed_point_scale"]
A_NUM, A_DEN = SPEC["alpha_num"], SPEC["alpha_den"]


def to_fixed(x: float) -> int:
    return math.floor(x * SCALE + 0.5)


def main(out: str) -> None:
    rng = random.Random(20261208)
    vec: dict = {"canon": [], "text": [], "fixed": [], "route": [], "table_root": []}

    objs = [
        {"b": 1, "a": [3, 2, {"z": None, "y": True}], "c": "café “q”"},
        {"k": "line\nbreak\ttab", "n": -7, "e": [], "o": {}},
        [1, "x", False, None, {"é": 1, "a": 2}],
        {"s": "über \U0001F600 emoji", "n": 0},
    ]
    for o in objs:
        s = canon(o)
        vec["canon"].append({"value": o, "canon": s, "sha256": sha256_hex(s)})

    for t in ["what’s  the\tname ", "  “quoted” – dash… ", "café  nbsp", "plain text", "ＡＢＣ full-width", "é combining"]:
        vec["text"].append({"in": t, "out": normalize(t)})

    for _ in range(40):
        x = rng.uniform(-9.0, 9.0)
        vec["fixed"].append({"x": x, "fixed": to_fixed(x)})
    for x in (0.5e-6, 1.5e-6, -0.5e-6, 2.5e-6, 123456.7890125):
        vec["fixed"].append({"x": x, "fixed": to_fixed(x)})

    K = 6
    for case in range(60):
        tab = [sorted(rng.randint(-3_000_000, 8_000_000) for _ in range(rng.randint(5, 25))) for _ in range(K)]
        # score vectors: random, and some that tie exactly with table entries
        for _ in range(5):
            s = []
            for y in range(K):
                if rng.random() < 0.3:
                    s.append(rng.choice(tab[y]))
                else:
                    s.append(rng.randint(-4_000_000, 9_000_000))
            nd = [(1 + sum(1 for c in tab[y] if c >= s[y]), len(tab[y]) + 1) for y in range(K)]   # unreduced (num, den)
            p = [Fraction(a, b) for a, b in nd]
            inset = [y for y in range(K) if p[y] * A_DEN > A_NUM]
            dec = "escalate" if not inset else "answer" if len(inset) == 1 else "clarify"
            # the float analysis path must agree on the same integers
            mond = Mondrian(np.array([c for t in tab for c in t], float), np.repeat(np.arange(K), [len(t) for t in tab]), K)
            pf = mond.pvalues(np.array([s], float))[0]
            fset = [y for y in range(K) if pf[y] > SPEC["alpha"]]
            assert fset == inset, (case, fset, inset)
            vec["route"].append({
                "table": tab, "s": s, "p": [[a, b] for a, b in nd],
                "set": inset, "decision": dec, "intent": inset[0] if dec == "answer" else -1,
            })
    for _ in range(3):
        tab = {"v": "ccr-table/1", "scale": SCALE, "score": SPEC["score"], "pool": "unit-test",
               "intents": [{"n": len(t), "s": t} for t in [sorted(rng.randint(-10**6, 10**7) for _ in range(rng.randint(3, 9))) for _ in range(4)]]}
        vec["table_root"].append({"table": tab, "root": sha256_hex(canon(tab))})
    Path(out).write_text(json.dumps(vec, ensure_ascii=False, indent=1))
    print("wrote", out, {k: len(v) for k, v in vec.items()})


if __name__ == "__main__":
    main(sys.argv[1])
