import copy
import json
import subprocess
import sys
from pathlib import Path

from ccr.compare import diff_leaves

BASE = {"table": {"ours": {"coverage": 0.894, "n": 2250}, "_meta": {"temperature_star": {"home": 4.536122335441655}}}, "banks": ["a", "b"], "ok": True}


def test_identical_and_noise_are_accepted():
    noisy = copy.deepcopy(BASE)
    noisy["table"]["_meta"]["temperature_star"]["home"] += 1.3e-11
    assert diff_leaves(BASE, BASE) == []
    assert diff_leaves(noisy, BASE) == []


def test_real_differences_are_reported():
    other = copy.deepcopy(BASE)
    other["table"]["ours"]["coverage"] = 0.895
    other["table"]["ours"]["n"] = 2249
    other["banks"] = ["a"]
    other["extra"] = 1
    paths = {p for p, _, _ in diff_leaves(other, BASE)}
    assert paths == {"/table/ours/coverage", "/table/ours/n", "/banks", "/extra"}


def test_cli_exit_status(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(BASE)); b.write_text(json.dumps(BASE))
    script = Path(__file__).resolve().parents[1] / "scripts" / "ccr_compare_results.py"
    assert subprocess.run([sys.executable, str(script), str(a), str(b)], capture_output=True).returncode == 0
    changed = copy.deepcopy(BASE); changed["ok"] = False
    a.write_text(json.dumps(changed))
    assert subprocess.run([sys.executable, str(script), str(a), str(b)], capture_output=True).returncode == 1
