"""Compare two results.json files leaf by leaf: everything must be equal except floating-point noise.

Different CPUs and numpy/scipy builds change the last digits of iteratively fitted quantities (the fitted temperature of the
normalised baseline moves by about 1e-11); counts, rates and decisions do not change. `diff_leaves` returns the differences
that are NOT explained by such noise."""
from __future__ import annotations

import math
from typing import Any, List, Tuple


def diff_leaves(a: Any, b: Any, rtol: float = 1e-9, atol: float = 1e-9, path: str = "") -> List[Tuple[str, Any, Any]]:
    out: List[Tuple[str, Any, Any]] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append((f"{path}/{k}", a.get(k, "<missing>"), b.get(k, "<missing>")))
            else:
                out += diff_leaves(a[k], b[k], rtol, atol, f"{path}/{k}")
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((path, f"len {len(a)}", f"len {len(b)}"))
        else:
            for i, (u, v) in enumerate(zip(a, b)):
                out += diff_leaves(u, v, rtol, atol, f"{path}[{i}]")
    elif isinstance(a, float) or isinstance(b, float):
        try:
            same = math.isclose(float(a), float(b), rel_tol=rtol, abs_tol=atol) or (math.isnan(float(a)) and math.isnan(float(b)))
        except (TypeError, ValueError):
            same = False
        if not same:
            out.append((path, a, b))
    elif a != b:
        out.append((path, a, b))
    return out
