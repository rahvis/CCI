"""Compute time of the reported experiments, read from the logs the VM runs left behind (no number is typed by hand).

The scorer prints one line per job:   [scorer] finished: wrote 300 q, 600 passes, 10798 tok, 28.9 tok/s in 6.2 min
A "pass" is one teacher-forced forward pass over one prompt (K + 1 prompts per request). `vm_banks_main.log` is the complete log of the
domain-bank queue and begins with its development jobs, so `vm_banks_dev.log` (its prefix) is not added a second time.
Live part: the request times of the live evaluation (`raw.jsonl`) plus the standalone verification of every response, and the calibration
ceremony of the final deployment. Failed or repeated attempts that are not part of the reported results are not counted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

_FINISHED = re.compile(r"\[scorer\] finished: wrote (\d+) q, (\d+) passes, (\d+) tok, ([\d.]+) tok/s in ([\d.]+) min")


def scorer_totals(text: str) -> dict:
    """Jobs, queries, prompts (passes), tokens and scorer minutes summed over every finished job in a scorer log."""
    rows = [(int(q), int(p), int(t), float(m)) for q, p, t, _tps, m in _FINISHED.findall(text)]
    return {"jobs": len(rows), "queries": sum(r[0] for r in rows), "prompts": sum(r[1] for r in rows), "tokens": sum(r[2] for r in rows),
            "minutes": round(sum(r[3] for r in rows), 1)}


def live_minutes(raw_jsonl: Path, verify_wall_ms: float) -> float:
    """Request time of the live evaluation (as measured by the client, monotonic clock) plus one standalone verification per response."""
    rs = [json.loads(line) for line in raw_jsonl.read_text().splitlines() if line.strip()]
    seconds = sum(r["t_total"] for r in rs if r.get("t_total") is not None) + len(rs) * verify_wall_ms / 1000.0
    return seconds / 60.0


def runtime_summary(logs_dir: Path, live: Optional[dict] = None, live_dir: Optional[Path] = None) -> dict:
    logs_dir = Path(logs_dir)
    k50 = scorer_totals((logs_dir / "vm_k50_dev.log").read_text())
    main = (logs_dir / "vm_banks_main.log").read_text()
    dev_path = logs_dir / "vm_banks_dev.log"
    banks = scorer_totals(main)
    if dev_path.exists() and not main.startswith(dev_path.read_text()):      # the queue was logged in two separate files
        extra = scorer_totals(dev_path.read_text())
        banks = {k: (round(banks[k] + extra[k], 1) if k == "minutes" else banks[k] + extra[k]) for k in banks}
    out = {"k50_gate": k50, "banks": banks,
           "scoring_queries": k50["queries"] + banks["queries"], "scoring_prompts": k50["prompts"] + banks["prompts"],
           "scoring_minutes": round(k50["minutes"] + banks["minutes"], 1)}
    total = out["scoring_minutes"]
    if live:
        out["ceremony_minutes"] = round(float(live["calibration_minutes"]), 2)
        total += out["ceremony_minutes"]
        raw = Path(live_dir) / "raw.jsonl" if live_dir else None
        if raw is not None and raw.exists():
            out["live_minutes"] = round(live_minutes(raw, float(live["verify_ms_wall_p50"])), 1)
            total += out["live_minutes"]
    out["total_minutes"] = round(total, 1)
    out["total_hours"] = round(total / 60.0, 2)
    return out
