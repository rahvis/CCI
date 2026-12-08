import json
import os
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from ccr import banks, data, sim

HERE = Path(__file__).resolve()
RAW = None
for up in HERE.parents:
    for rel in ("data/raw/clinc150", "data/clinc150/raw"):
        if (up / rel / "data_full.json").exists():
            RAW = up / rel
            break
    if RAW:
        break


@pytest.mark.skipif(RAW is None, reason="raw CLINC150 not present")
def test_bank_builder_is_deterministic_complete_and_disjoint():
    b1, b2 = data.build_banks(RAW), data.build_banks(RAW)
    assert b1 == b2
    assert b1["domains"] == sorted(b1["domains"]) and len(b1["domains"]) == 10
    nat_ids = set()
    for dom, bk in b1["banks"].items():
        t = bk["tasks"]
        assert bk["K"] == 15 and len(bk["labels"]) == 15
        assert len(t["cal_val"]) == 300 and set(Counter(r["y"] for r in t["cal_val"]).values()) == {20}   # whole official val split
        assert set(Counter(r["y"] for r in t["test_in"]).values()) == {15}
        assert len(t["test_oos_native"]) == 60 and len(t["test_oos_unknown"]) == 60
        cal_ids, test_ids = {r["id"] for r in t["cal_val"]}, {r["id"] for r in t["test_in"]}
        assert not cal_ids & test_ids
        names = {i["name"] for i in bk["intents"]}
        assert all(r["gold"] not in names for r in t["test_oos_unknown"])        # other domains only
        assert all(r["cands"] == [r["y"], 15] for r in t["cal_val"] if "cands" in r)
        assert sum(1 for r in t["cal_val"] if r.get("norm")) == 90
        n = {r["id"] for r in t["test_oos_native"]}
        assert not n & nat_ids                                                    # disjoint native OOS chunks across banks
        nat_ids |= n
        if dom in data.DEV_BANKS:
            dev = {r["id"] for r in t["dev_cal"]} | {r["id"] for r in t["dev_eval"]}
            assert not dev & (cal_ids | test_ids) and len(t["dev_cal"]) == 300 and len(t["dev_eval"]) == 45
        else:
            assert "dev_cal" not in t
        assert ("pool_train" in t) == (dom in data.POOL_BANKS)


def test_pooled_analysis_runs_and_respects_the_guarantees(tmp_path):
    sim.write_synthetic_banks(tmp_path, names=("a", "b"), pool_banks=("a", "b"), dev_banks=("a", "b"))
    bl = [banks.load_bank(tmp_path, n) for n in ("a", "b")]
    rows, per_bank = banks.table_pooled(bl, "llr_mean", 0.1)
    assert rows["ours"]["n_in"] == sum(len(b.test_in.y) for b in bl)
    assert rows["ours"]["false_escalation"] <= 0.1 + 0.05
    assert set(per_bank) == {"a", "b"}
    fl = banks.floor_pooled(bl, 0.1)
    assert fl["T1"]["floor_holds"] and fl["Tstar"]["floor_holds"]
    ood = banks.ood_pooled(bl, "llr_mean")
    assert "cicc_oos" in ood and 0 <= ood["summary"]["ours_credibility"]["auroc_native"] <= 1
    att, rs = banks.attack_pooled(bl, "llr_mean", 0.1, 20, resplit_ny=(20, 50, 120))
    assert att["easiest_n"] < att["whole_pool"] - 0.1
    assert rs["20"]["coverage_mean"] >= 0.85
