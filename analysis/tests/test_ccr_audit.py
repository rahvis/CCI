"""The audit log (hash chain) and the audit hooks of the scorer: tamper evidence, resume, byte-identical scoring output."""
import gzip
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from ccr import audit  # noqa: E402
from ccr.scoring import build_prompt, span_logprob  # noqa: E402
from mock_vllm import MockVLLM  # noqa: E402

spec = importlib.util.spec_from_file_location("ccr_scorer", HERE.parent / "scripts" / "ccr_scorer.py")
scorer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scorer)


def make_log(tmp_path, n=30):
    log = audit.AuditLog(tmp_path / "chain", "t1")
    log.segment("a")
    for i in range(n // 2):
        log.event("x", i=i, text="ü\n\"q\"", f=0.1 * i, none=None)
    log.segment("b")
    for i in range(n // 2, n):
        log.event("y", i=i)
    log.close()
    return tmp_path / "chain"


def test_chain_roundtrip_and_segments(tmp_path):
    d = make_log(tmp_path)
    rep = audit.verify_dir(d)
    assert rep["ok"] and rep["records"] == 30 and rep["types"] == {"x": 15, "y": 15}
    assert [p.name for p in audit.segment_files(d)] == ["events-0000-a.jsonl.gz", "events-0001-b.jsonl.gz"]
    recs = list(audit.iter_records(d))
    assert recs[0]["prev"] == audit.GENESIS and recs[15]["prev"] == recs[14]["hash"]          # the segment continues the chain


@pytest.mark.parametrize("how", ["edit", "delete", "swap", "truncate_tail", "drop_segment", "forge_hash"])
def test_tampering_is_detected(tmp_path, how):
    d = make_log(tmp_path)
    seg0 = d / "events-0000-a.jsonl.gz"
    lines = gzip.decompress(seg0.read_bytes()).decode().split("\n")[:-1]
    if how == "edit":
        lines[3] = lines[3].replace('"i":3', '"i":4')
    elif how == "delete":
        del lines[3]
    elif how == "swap":
        lines[3], lines[4] = lines[4], lines[3]
    elif how == "truncate_tail":                       # remove the last record of the whole chain
        seg1 = d / "events-0001-b.jsonl.gz"
        l1 = gzip.decompress(seg1.read_bytes()).decode().split("\n")[:-1]
        seg1.write_bytes(gzip.compress(("\n".join(l1[:-1]) + "\n").encode()))
        # a shorter chain is still a valid chain; the head hash changes, which is what anchors pin
        assert audit.verify_dir(d)["records"] == 29
        return
    elif how == "drop_segment":
        (d / "events-0000-a.jsonl.gz").unlink()
    elif how == "forge_hash":                          # edit a record AND recompute its hash: the next record's prev no longer matches
        rec = json.loads(lines[3])
        rec["d"]["i"] = 99
        rec["hash"] = audit.record_hash(rec)
        lines[3] = audit.canon(rec)
    if how != "drop_segment":
        seg0.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
    assert not audit.verify_dir(d)["ok"]


def test_resume_after_crash_with_torn_line(tmp_path):
    log = audit.AuditLog(tmp_path / "c", "r")
    log.segment("s")
    for i in range(5):
        log.event("e", i=i)
    head5 = log.head
    # simulate a crash in the middle of writing record 6 (no close(), partial line)
    log._fh.write(b'{"seq":5,"t":"2026')
    log._fh.flush()
    del log
    log2 = audit.AuditLog(tmp_path / "c", "r")
    assert log2.trimmed_bytes > 0 and log2.seq == 4 and log2.head == head5
    log2.event("e", i=5)
    log2.close()
    assert audit.verify_dir(tmp_path / "c")["records"] == 6


def test_resume_refuses_a_broken_chain(tmp_path):
    d = make_log(tmp_path)
    seg = d / "events-0001-b.jsonl.gz"
    lines = gzip.decompress(seg.read_bytes()).decode().split("\n")[:-1]
    lines[2] = lines[2].replace('"i":17', '"i":18')
    seg.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode()))
    with pytest.raises(audit.ChainError):
        audit.AuditLog(d, "t1")


def test_canonical_json_is_strict():
    with pytest.raises(ValueError):
        audit.canon({"x": float("nan")})
    assert audit.canon({"b": 1, "a": [1, 2]}) == '{"a":[1,2],"b":1}'


# ---- scorer hooks -------------------------------------------------------------------------------------------------------
LABELS = ["book flight", "book hotel", "car rental", "general request"]


def write_task(tmp_path, n=7):
    q = tmp_path / "q.jsonl"
    rows = [{"id": f"q{i}", "kind": "in", "y": i % 3, "text": f"book a flight to city number {i}", "cands": [i % 3, 3] if i % 2 else None} for i in range(n)]
    q.write_text("\n".join(json.dumps({k: v for k, v in r.items() if v is not None}) for r in rows) + "\n")
    lab = tmp_path / "labels.json"
    lab.write_text(json.dumps(LABELS))
    return q, lab


def run_scorer(tmp_path, name, url, log=None, **kw):
    q, lab = write_task(tmp_path)
    out = tmp_path / f"{name}.jsonl"
    args = scorer.parse_args(["--queries", str(q), "--labels", str(lab), "--out", str(out), "--url", url, "--stop-file", str(tmp_path / "NOSTOP"),
                              "--batch", "2", "--parallel", "3", "--window", "2"])
    for k, v in kw.items():
        setattr(args, k, v)
    assert scorer.run(args, log, job=name) == 0
    return out


def test_audit_hooks_do_not_change_the_output(tmp_path):
    with MockVLLM() as m:
        plain = run_scorer(tmp_path, "plain", m.url)
        log = audit.AuditLog(tmp_path / "chain", "t")
        log.segment("job")
        audited = run_scorer(tmp_path, "audited", m.url, log)
        log.close()
    a = [json.loads(l) for l in plain.read_text().splitlines()]
    b = [json.loads(l) for l in audited.read_text().splitlines()]
    assert sorted(a, key=lambda r: r["id"]) == sorted(b, key=lambda r: r["id"])        # same records (completion order may differ between runs)
    rep = audit.verify_dir(tmp_path / "chain")
    assert rep["ok"]
    recs = list(audit.iter_records(tmp_path / "chain"))
    kinds = [r["type"] for r in recs]
    assert kinds[0] == "job_start" and kinds[-1] == "job_end" and kinds.count("qdone") == 7
    lines = audited.read_text().splitlines(keepends=True)
    assert [hashlib.sha256(l.encode()).hexdigest() for l in lines] == [r["d"]["line_sha256"] for r in recs if r["type"] == "qdone"]
    # every logged request: prompts are the ones built from the data, and the span sums can be recomputed from the logged tokens and log-probs
    n_prompts = 0
    for r in (x for x in recs if x["type"] == "req"):
        d = r["d"]
        assert d["status"] == 200 and d["resp_id"].startswith("cmpl-mock") and d["m1"] >= d["m0"]
        for cand, pr in zip(d["cands"], d["prompts"]):
            qtext = next(json.loads(l)["text"] for l in plain.parent.joinpath("q.jsonl").read_text().splitlines() if json.loads(l)["id"] == d["qid"])
            text, start = build_prompt("channel", qtext, LABELS[cand])
            assert pr["text"] == text and pr["span_start"] == start
            s, n = span_logprob(pr["tokens"], pr["logprobs"], text, start)
            assert (s, n) == (pr["span_sum"], pr["span_n"])
            n_prompts += 1
    end = recs[-1]["d"]
    assert end["passes"] == n_prompts and end["complete"] is True and end["out_sha256"] == hashlib.sha256(audited.read_bytes()).hexdigest()


def test_retries_are_logged_and_do_not_change_the_result(tmp_path, monkeypatch):
    monkeypatch.setattr(scorer.time, "sleep", lambda s: None)
    with MockVLLM() as clean:
        ref = run_scorer(tmp_path, "ref", clean.url)
    with MockVLLM(fail_first=2) as flaky:
        log = audit.AuditLog(tmp_path / "chain", "t")
        log.segment("job")
        out = run_scorer(tmp_path, "flaky", flaky.url, log, parallel=1, window=1)
        log.close()
    assert sorted(ref.read_text().splitlines()) == sorted(out.read_text().splitlines())
    recs = list(audit.iter_records(tmp_path / "chain"))
    errs = [r for r in recs if r["type"] == "req_error"]
    assert len(errs) == 2 and all("HTTPError" in e["d"]["error"] for e in errs) and [e["d"]["attempt"] for e in errs] == [1, 2]
    assert any(r["type"] == "req" and r["d"]["attempt"] == 3 for r in recs)


def test_resume_scoring_skips_finished_queries(tmp_path):
    with MockVLLM() as m:
        out = run_scorer(tmp_path, "r", m.url, limit=3)
        assert len(out.read_text().splitlines()) == 3
        out2 = run_scorer(tmp_path, "r", m.url)               # same output file: resumes
        assert len(out2.read_text().splitlines()) == 7


# ---- crash states found by the independent review ------------------------------------------------------------------------
def test_a_zero_byte_compressed_twin_does_not_hide_the_raw_segment(tmp_path):
    """SIGKILL while the closed segment is being compressed leaves an empty .gz next to the intact raw file: resume must use the raw file."""
    log = audit.AuditLog(tmp_path / "c", "r")
    log.segment("a")
    for i in range(40):
        log.event("x", i=i)
    log._fh.flush()
    head, raw = log.head, log._cur
    (raw.with_name(raw.name + ".gz")).write_bytes(b"")                   # the half-written twin
    del log
    log2 = audit.AuditLog(tmp_path / "c", "r")
    assert log2.seq == 39 and log2.head == head and not list((tmp_path / "c").glob("*.gz"))
    log2.event("x", i=40)
    log2.close()
    assert audit.verify_dir(tmp_path / "c")["records"] == 41


def test_a_truncated_compressed_twin_is_ignored_and_a_complete_one_is_accepted(tmp_path):
    log = audit.AuditLog(tmp_path / "c", "r")
    log.segment("a")
    for i in range(10):
        log.event("x", i=i)
    log._fh.flush()
    raw = log._cur
    data = gzip.compress(raw.read_bytes())
    (raw.with_name(raw.name + ".gz")).write_bytes(data[: len(data) // 2])   # truncated twin
    del log
    assert audit.AuditLog(tmp_path / "c", "r").seq == 9
    # a complete twin next to the raw file (crash between compressing and deleting): the raw file is redundant
    d2 = tmp_path / "d"
    log = audit.AuditLog(d2, "r")
    log.segment("a")
    for i in range(10):
        log.event("x", i=i)
    log._fh.flush()
    raw = log._cur
    raw.with_name(raw.name + ".gz").write_bytes(gzip.compress(raw.read_bytes()))
    del log
    log3 = audit.AuditLog(d2, "r")
    assert log3.seq == 9 and not list(d2.glob("*.jsonl"))


def test_twins_that_disagree_are_an_error(tmp_path):
    log = audit.AuditLog(tmp_path / "c", "r")
    log.segment("a")
    log.event("x", i=1)
    log._fh.flush()
    raw = log._cur
    raw.with_name(raw.name + ".gz").write_bytes(gzip.compress(b"something else\n"))
    del log
    with pytest.raises(audit.ChainError):
        audit.AuditLog(tmp_path / "c", "r")


def test_an_empty_segment_leaves_no_gap_in_the_numbering(tmp_path):
    log = audit.AuditLog(tmp_path / "c", "r")
    log.segment("a")
    log.event("x", i=1)
    log.segment("empty")
    log.segment("b")                                                     # the empty segment disappears; b takes its number
    log.event("x", i=2)
    log.close()
    names = [p.name for p in audit.segment_files(tmp_path / "c")]
    assert names == ["events-0000-a.jsonl.gz", "events-0001-b.jsonl.gz"]


def test_scrub_touches_only_free_text_fields(tmp_path):
    log = audit.AuditLog(tmp_path / "c", "r", scrub=lambda s: s.replace("/home/someone", "~"))
    log.segment("a")
    rec = log.event("job_error", error="FileNotFoundError: /home/someone/x", prompts=["Intent: /home/someone\nQuery:"], argv=["/home/someone/y", "z"])
    log.close()
    assert rec["d"]["error"] == "FileNotFoundError: ~/x" and rec["d"]["argv"] == ["~/y", "z"]
    assert rec["d"]["prompts"] == ["Intent: /home/someone\nQuery:"]          # evidence (prompts, tokens, numbers) is never rewritten
