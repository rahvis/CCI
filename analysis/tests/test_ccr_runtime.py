import json

from ccr.runtime import live_minutes, runtime_summary, scorer_totals

JOB_A = "[scorer] queries=300 done=0 to_do=300 labels=16\n[scorer] 10/300 q  20 passes   28.7 tok/s  elapsed    0.2 min  eta  0.11 h\n" \
        "[scorer] finished: wrote 300 q, 600 passes, 10798 tok, 28.9 tok/s in 6.2 min\n"
JOB_B = "[banks] start banking test_in 20:21:00\n[scorer] finished: wrote 45 q, 720 passes, 12828 tok, 52.1 tok/s in 4.1 min\n"


def test_scorer_totals():
    t = scorer_totals("noise\n" + JOB_A + JOB_B)
    assert t == {"jobs": 2, "queries": 345, "prompts": 1320, "tokens": 23626, "minutes": 10.3}
    assert scorer_totals("nothing here")["jobs"] == 0


def test_live_minutes(tmp_path):
    raw = tmp_path / "raw.jsonl"
    raw.write_text("\n".join(json.dumps({"t_total": t}) for t in (6.0, 12.0, None)))
    assert abs(live_minutes(raw, 60.0) - (18.0 + 3 * 0.06) / 60.0) < 1e-12


def test_runtime_summary_counts_the_dev_prefix_once(tmp_path):
    (tmp_path / "vm_k50_dev.log").write_text(JOB_A)
    (tmp_path / "vm_banks_dev.log").write_text(JOB_B)
    (tmp_path / "vm_banks_main.log").write_text(JOB_B + JOB_A)                 # the main log starts with the dev log
    live_dir = tmp_path / "live"; live_dir.mkdir()
    (live_dir / "raw.jsonl").write_text(json.dumps({"t_total": 60.0}) + "\n")
    r = runtime_summary(tmp_path, {"calibration_minutes": 5.5, "verify_ms_wall_p50": 0.0}, live_dir)
    assert r["banks"]["jobs"] == 2 and r["banks"]["minutes"] == 10.3
    assert r["scoring_minutes"] == 16.5 and r["scoring_prompts"] == 600 + 720 + 600
    assert r["live_minutes"] == 1.0 and r["ceremony_minutes"] == 5.5
    assert r["total_minutes"] == 23.0 and r["total_hours"] == 0.38


def test_runtime_summary_adds_a_separate_dev_log(tmp_path):
    (tmp_path / "vm_k50_dev.log").write_text(JOB_A)
    (tmp_path / "vm_banks_dev.log").write_text(JOB_B)
    (tmp_path / "vm_banks_main.log").write_text(JOB_A)                         # not a continuation of the dev log
    r = runtime_summary(tmp_path)
    assert r["banks"]["jobs"] == 2 and r["banks"]["minutes"] == 10.3 and "live_minutes" not in r
