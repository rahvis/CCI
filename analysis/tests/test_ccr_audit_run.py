"""End to end: the audited driver against a mock vLLM server, the independent verifier (tools/audit/verify_run.py), tampering and forgery.

Runs only in the public repository layout (needs data/clinc150 and git); the smoke bundle takes a few seconds.
"""
import base64
import gzip
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]                                    # repository root in the public layout (analysis/tests/...)
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from ccr import audit  # noqa: E402
from mock_vllm import MockVLLM  # noqa: E402

VERIFIER = ROOT / "tools" / "audit" / "verify_run.py"
pytestmark = pytest.mark.skipif(not (ROOT / "data" / "clinc150" / "banks" / "meta.json").exists() or not VERIFIER.exists() or shutil.which("git") is None,
                                reason="needs the public repository layout (data/clinc150, tools/audit) and git")


def load_verifier():
    spec = importlib.util.spec_from_file_location("verify_run", VERIFIER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def verify(run: Path, *extra):
    r = subprocess.run([sys.executable, str(VERIFIER), str(run), "--repo", str(ROOT), *extra], capture_output=True, text=True)
    return r.returncode, r.stdout


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    out = tmp_path_factory.mktemp("run") / "bundle"
    with MockVLLM() as m:
        cmd = [sys.executable, str(ROOT / "analysis" / "scripts" / "ccr_audited_run.py"), "--repo", str(ROOT), "--out", str(out), "--smoke", "1", "--no-attest",
               "--allow-dirty", "--analysis-python", sys.executable, "--vllm-url", m.url, "--vllm-base", m.url.rsplit("/v1", 1)[0], "--model-dir", "/nonexistent",
               "--vllm-python", "", "--sample-interval", "1", "--phases", "init,k50_gate,banks_dev,freeze,banks_main,replay,evidence,close"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]
    return out


def copy(bundle: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "b"
    shutil.copytree(bundle, dst)
    return dst


def segs(run: Path):
    return audit.segment_files(run / "chain")


def rechain(run: Path, edit):
    """Edit records and rebuild every hash and link after them (a forger with the writer's code), then fix FINAL.json and SHA256SUMS."""
    recs = []
    sizes = []
    for p in segs(run):
        lines = [json.loads(l) for l in gzip.decompress(p.read_bytes()).decode().splitlines() if l.strip()]
        sizes.append((p, len(lines)))
        recs += lines
    prev, out = audit.GENESIS, []
    for r in recs:
        edit(r)
        r["prev"] = prev
        r["hash"] = audit.record_hash(r)
        prev = r["hash"]
        out.append(r)
    k = 0
    for p, n in sizes:
        body = "".join(audit.canon(r) + "\n" for r in out[k:k + n])
        p.write_bytes(gzip.compress(body.encode()))
        k += n
    fin = run / "FINAL.json"
    if fin.exists():
        f = json.loads(fin.read_text())
        f["head"] = out[-1]["hash"]
        fin.write_text(json.dumps(f))
    (run / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(run).as_posix()}\n"
                                            for p in sorted(run.rglob("*")) if p.is_file() and p.name not in ("SHA256SUMS", "FINAL.json")))


def test_a_clean_smoke_bundle_is_consistent_but_not_called_verified(bundle):
    rc, out = verify(bundle)
    assert rc == 0 and "CONSISTENT (smoke or dry run" in out and "VERIFIED" not in out.splitlines()[-1], out
    for needle in ("every hash and link is valid", "consistent", "score files equal the logged query records", "bit-identical", "then the first test query"):
        assert needle in out


def test_editing_a_logged_logprob_breaks_the_chain(bundle, tmp_path):
    run = copy(bundle, tmp_path)
    p = next(p for p in segs(run) if "bank_travel" in p.name)
    text = gzip.decompress(p.read_bytes()).decode()
    i = text.index('"logprobs":[null,') + len('"logprobs":[null,')
    text = text[:i] + "9" + text[i + 1:]
    p.write_bytes(gzip.compress(text.encode()))
    rc, out = verify(run)
    assert rc == 1 and "FAIL" in out and "hash does not match" in out


def test_editing_a_score_file_is_detected(bundle, tmp_path):
    run = copy(bundle, tmp_path)
    f = next((run / "scores" / "banks" / "travel").glob("test_in.jsonl"))
    rec = json.loads(f.read_text().splitlines()[0])
    rec["s"][0] = round(rec["s"][0] + 0.5, 6)
    f.write_text(json.dumps(rec, separators=(",", ":")) + "\n")
    rc, out = verify(run)
    assert rc == 1 and ("SHA256SUMS" in out or "score files differ" in out)
    # even when the attacker also fixes SHA256SUMS the score file no longer equals the logged query records
    (run / "SHA256SUMS").write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(run).as_posix()}\n"
                                            for p in sorted(run.rglob("*")) if p.is_file() and p.name not in ("SHA256SUMS", "FINAL.json")))
    rc, out = verify(run)
    assert rc == 1 and "differ from the logged query records" in out


def test_dropping_the_end_of_the_log_is_detected(bundle, tmp_path):
    run = copy(bundle, tmp_path)
    segs(run)[-1].unlink()
    rc, out = verify(run)
    assert rc == 1


def test_editing_an_artifact_is_detected(bundle, tmp_path):
    run = copy(bundle, tmp_path)
    (run / "env" / "lscpu.txt").write_text("a different machine\n")
    rc, out = verify(run)
    assert rc == 1 and "artifacts" in out and "MODIFIED" in out


def test_a_consistent_rewrite_of_a_prompt_is_caught_by_the_released_data(bundle, tmp_path):
    """The forger re-computes every hash: the chain is valid again, but the prompt no longer equals the one rebuilt from the released task file."""
    run = copy(bundle, tmp_path)
    done = []

    def edit(r):
        if r["type"] == "req" and not done:
            done.append(1)
            r["d"]["prompts"][0]["text"] = r["d"]["prompts"][0]["text"].replace("Query:", "Query: please ", 1)
    rechain(run, edit)
    rc, out = verify(run)
    assert "every hash and link is valid" in out          # the chain itself is consistent after the forgery
    assert rc == 1 and ("do not reproduce the prompt" in out or "prompt differs" in out or "differ" in out)


def test_removing_the_freeze_is_caught(bundle, tmp_path):
    run = copy(bundle, tmp_path)
    rechain(run, lambda r: r.update(type="note") if r["type"] == "freeze" else None)
    rc, out = verify(run)
    assert rc == 1 and "freeze" in out


# ---- anchors with synthetic tokens ---------------------------------------------------------------------------------------
crypto = pytest.importorskip("cryptography")
ISS = "https://example.invalid"


def make_signed_log(tmp_path, tamper=None, labels=("genesis", "t1", "t2", "final"), gap=600, smoke=0, with_run_end=True):
    """A small chain with attestation tokens signed by a test key; returns (run dir, trust anchors dict pinning the test certificate)."""
    import datetime as dt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-issuer")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(dt.datetime(2026, 1, 1)).not_valid_after(dt.datetime(2036, 1, 1)).sign(key, hashes.SHA256()))
    cert_b64 = base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    trust = {"issuer": ISS, "keys": [{"kid": "k1", "x5c": [cert_b64]}]}
    run = tmp_path / "anch"
    (run / "anchors").mkdir(parents=True)
    log = audit.AuditLog(run / "chain", "anchor-test")
    log.segment("a")
    log.event("run_start", smoke=smoke, dry_run=False, run_id="anchor-test")
    for k, label in enumerate(labels):
        if k == 1:
            log.event("job_start", job="banks/x/test_in", fmt="channel", batch=8, parallel=3, window=2)      # work starts after the genesis token
        log.event("x", k=k)
        if label == "final" and with_run_end:
            log.event("run_end", run_id="anchor-test")
        req = log.event("anchor_request", label=label, covers_seq=log.seq)
        claims = {"iss": ISS, "iat": int(time.time()) if not (k == 0 and False) else 0, "exp": int(time.time()) + 3600, "x-ms-azurevm-vmid": "vm-1",
                  "x-ms-runtime": {"client-payload": {"nonce": base64.b64encode(req["hash"].encode()).decode()}},
                  "x-ms-isolation-tee": {"x-ms-attestation-type": "sevsnpvm", "x-ms-compliance-status": "azure-compliant-cvm", "x-ms-sevsnpvm-is-debuggable": False,
                                         "x-ms-sevsnpvm-launchmeasurement": "aa"}}
        if tamper == "bad_nonce" and k == 1:
            claims["x-ms-runtime"]["client-payload"]["nonce"] = base64.b64encode(b"0" * 64).decode()
        if tamper == "other_issuer" and k == 1:
            claims["iss"] = "https://evil.invalid"
        if tamper == "no_vm" and k == 1:
            claims.pop("x-ms-azurevm-vmid")
        h = b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode())
        p = b64(json.dumps(claims).encode())
        sig = key.sign(f"{h}.{p}".encode(), padding.PKCS1v15(), hashes.SHA256())
        jwt = f"{h}.{p}.{b64(sig)}"
        if tamper == "bad_signature" and k == 1:
            jwt = f"{h}.{b64(json.dumps({**claims, 'iat': claims['iat'] + 1}).encode())}.{b64(sig)}"
        (run / "anchors" / f"{k:04d}.jwt").write_text(jwt + "\n")
        log.event("anchor", label=label, index=k, file=f"anchors/{k:04d}.jwt", nonce=req["hash"], jwt_sha256=hashlib.sha256(jwt.encode()).hexdigest(), request_seq=req["seq"], claims={})
    log.close()
    return run, trust


def run_anchor_check(run, trust, monkeypatch, jwks=None):
    v = load_verifier()
    monkeypatch.setattr(v, "load_trust", lambda: trust)
    rep = v.Report()

    class A:
        online = False
        jwks_ = None
    A.jwks = jwks
    ctx = v.Ctx(run, run, A, rep)
    v.load_chain(ctx)
    v.check_anchors(ctx)
    return rep


def test_anchor_checks_accept_valid_pinned_tokens(tmp_path, monkeypatch):
    run, trust = make_signed_log(tmp_path)
    rep = run_anchor_check(run, trust, monkeypatch)
    assert not rep.failed, rep.text()
    assert any(r[1] == "anchor-signatures" and r[0] == "PASS" and "pinned" in r[2] for r in rep.rows)
    assert any(r[1] == "anchor-coverage" and r[0] == "PASS" for r in rep.rows)


@pytest.mark.parametrize("tamper", ["bad_nonce", "bad_signature", "other_issuer", "no_vm"])
def test_anchor_checks_reject_bad_tokens(tmp_path, monkeypatch, tamper):
    run, trust = make_signed_log(tmp_path, tamper)
    assert run_anchor_check(run, trust, monkeypatch).failed


def test_a_key_that_is_not_pinned_cannot_be_trusted_from_the_bundle_alone(tmp_path, monkeypatch):
    run, trust = make_signed_log(tmp_path)
    (run / "anchors" / "jwks.json").write_text(json.dumps({"keys": []}))
    rep = run_anchor_check(run, {"issuer": ISS, "keys": []}, monkeypatch)       # nothing pinned, nothing in the bundle: the signatures cannot be checked
    assert any(r[0] == "SKIP" and r[1] == "anchor-signatures" for r in rep.rows)


def test_a_full_run_needs_genesis_and_final_tokens_and_no_long_gaps(tmp_path, monkeypatch):
    run, trust = make_signed_log(tmp_path, labels=("t1", "t2", "t3"))               # no genesis, no final
    rep = run_anchor_check(run, trust, monkeypatch)
    assert any(r[0] == "FAIL" and r[1] == "anchor-coverage" and "genesis" in r[2] for r in rep.rows)
    run2, trust2 = make_signed_log(tmp_path / "two", labels=("genesis", "final"), with_run_end=False)   # the final token was not requested after run_end
    assert any(r[0] == "FAIL" and r[1] == "anchor-coverage" and "final" in r[2] for r in run_anchor_check(run2, trust2, monkeypatch).rows)


def test_rewriting_the_chain_invalidates_every_anchor_after_the_change(tmp_path, monkeypatch):
    run, trust = make_signed_log(tmp_path)
    done = []

    def edit(r):
        if r["type"] == "x" and r["d"]["k"] == 0 and not done:
            done.append(1)
            r["d"]["k"] = 99
    rechain(run, edit)                                    # a valid chain again, but its hashes changed: the tokens name the OLD hashes
    rep = run_anchor_check(run, trust, monkeypatch)
    assert rep.failed and "nonce" in rep.text()


# ---- driver: resume rules, retries -----------------------------------------------------------------------------------------
def driver_cmd(out, url, *extra, resume=False):
    return [sys.executable, str(ROOT / "analysis" / "scripts" / "ccr_audited_run.py"), "--repo", str(ROOT), "--out", str(out), "--smoke", "1", "--no-attest", "--allow-dirty",
            "--analysis-python", sys.executable, "--vllm-url", url, "--vllm-base", url.rsplit("/v1", 1)[0], "--model-dir", "/nonexistent", "--vllm-python", "",
            "--sample-interval", "1", *(["--resume"] if resume else []), *extra]


def test_a_run_cannot_be_resumed_with_other_attestation_settings(tmp_path):
    out = tmp_path / "run"
    with MockVLLM() as m:
        assert subprocess.run(driver_cmd(out, m.url, "--phases", "init,k50_gate"), capture_output=True, text=True).returncode == 0
        cmd = driver_cmd(out, m.url, "--phases", "banks_dev", resume=True)
        cmd.remove("--no-attest")                                                  # a dry run must not be continued as if it were attested
        r = subprocess.run(cmd, capture_output=True, text=True)
        assert r.returncode != 0 and "resumed with the attestation and smoke settings" in (r.stderr + r.stdout)


def test_resume_continues_the_same_chain_and_the_verifier_agrees(tmp_path):
    out = tmp_path / "run"
    with MockVLLM() as m:
        assert subprocess.run(driver_cmd(out, m.url, "--phases", "init,k50_gate,banks_dev"), capture_output=True, text=True).returncode == 0
        r = subprocess.run(driver_cmd(out, m.url, "--phases", "freeze,banks_main,replay,evidence,close", resume=True), capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-1500:]
    rc, text = verify(out)
    assert rc == 0 and "every hash and link is valid" in text and "CONSISTENT" in text, text
    assert "replay" in text and "bit-identical" in text


def test_a_failing_model_server_makes_the_driver_wait_retry_and_log_it(tmp_path, monkeypatch):
    """The scorer's own 4 attempts all fail (HTTP 500); the driver waits for the server, checks it with the canary prompts, and restarts the job."""
    spec = importlib.util.spec_from_file_location("ccr_audited_run", ROOT / "analysis" / "scripts" / "ccr_audited_run.py")
    drv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(drv)
    out = tmp_path / "run"
    monkeypatch.setattr(time, "sleep", lambda s: None)
    with MockVLLM(fail_range=(13, 24)) as m:                 # requests 1-12 are the two canaries; then every request of the first job fails for a while
        monkeypatch.setattr(sys, "argv", driver_cmd(out, m.url, "--phases", "init,k50_gate", "--job-retries", "3")[1:])
        assert drv.main() == 0
    recs = list(audit.iter_records(out / "chain"))
    kinds = [x["type"] for x in recs]
    assert "job_retry" in kinds and "vllm_back" in kinds and kinds.count("req_error") >= 4
    assert any(x["type"] == "canary" and x["d"]["at"].startswith("retry:") for x in recs)
    assert audit.verify_dir(out / "chain")["ok"]
    can = [x["d"]["results"] for x in recs if x["type"] == "canary"]
    assert all(c == can[0] or [r["span_sum"] for r in c] == [r["span_sum"] for r in can[0]] for c in can)      # the same model answered the same way after the failure
