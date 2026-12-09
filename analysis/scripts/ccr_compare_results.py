#!/usr/bin/env python3
"""Check that a re-run reproduces the released results: every number equal up to floating-point noise.

    ccr_compare_results.py /tmp/ccr/results.json ../results/ccr/results.json [--rtol 1e-9]
Exit status 0 if reproduced, 1 otherwise (the differing leaves are printed)."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ccr.compare import diff_leaves  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("new"); ap.add_argument("released"); ap.add_argument("--rtol", type=float, default=1e-9)
    a = ap.parse_args()
    d = diff_leaves(json.loads(Path(a.new).read_text()), json.loads(Path(a.released).read_text()), rtol=a.rtol, atol=a.rtol)
    if d:
        print(f"NOT reproduced: {len(d)} differing values")
        for p, x, y in d[:20]:
            print(f"  {p}: {x} vs {y}")
        return 1
    print(f"reproduced: all values equal up to rtol {a.rtol:g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
