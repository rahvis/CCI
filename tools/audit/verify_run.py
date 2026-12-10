#!/usr/bin/env python3
"""Independent verifier of an audited CCR run (see docs/AUDIT.md).

    python tools/audit/verify_run.py RUN_DIR [--repo .] [--online | --jwks FILE] [--rederive] [--verify-proofs N] [--json OUT]

Standard library only (Python >= 3.10); needed for the signature check: ``cryptography``; for --rederive: numpy, scipy, matplotlib. It imports nothing from
the code it audits: the chain check, the prompt rebuild, the span arithmetic, the calibration tables, the p-value counts, the decisions and the replay are
written again from the specification.

Verdicts (exit status): VERIFIED (0) every load-bearing check ran and passed; CONSISTENT (0) a smoke or dry run: internally consistent, not evidence of an
experiment; INCOMPLETE (2) nothing failed but a load-bearing check could not run (for example no `cryptography`); VERIFICATION FAILED (1).

Trust: attestation tokens are verified against the issuer's public signing certificates pinned in tools/audit/trust_anchors.json (committed before the run,
fetched over TLS from the issuer; one of the keys also signed a token that was public in the git history before the run). The key set inside the bundle is
used only when a key is not pinned, and then the verdict is INCOMPLETE; --online fetches the issuer's current key set instead.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

GENESIS = "0" * 64
SEG = re.compile(r"^events-(\d{4})-([A-Za-z0-9_.-]+)\.jsonl(\.gz)?$")
SKEW_S = 30.0                       # tolerated difference between the VM clock and the time of a token
MAX_GAP_S = 2400.0                  # longest tolerated time between two attestation tokens of a full run (the driver asks every 20 minutes)
REQUIRED_PHASES = ["init", "selftest", "k50_gate", "banks_dev", "freeze", "banks_main", "replay", "live", "analysis", "evidence", "close"]
REQUIRED_ONCE = ["run_start", "machine", "gpu_evidence", "code_manifest", "data_manifest", "model_manifest", "server_manifest", "freeze", "replay_plan", "replay", "ceremony",
                 "live_eval", "totals", "bundle", "run_end", "selftest"]
LOAD_BEARING = {"chain", "records", "files", "artifacts", "bundle", "anchors", "anchor-signatures", "anchor-coverage", "freeze", "identity", "data", "requests",
                "score-files", "completeness", "decisions", "trace", "runtime", "replay", "canary", "journal"}
TEST_JOB = re.compile(r"^banks/[^/]+/(cal_val|test_in|test_oos_native|test_oos_unknown|pool_train)$")
SPEC_PROMPT_HEAD, SPEC_PROMPT_JOINER = "Intent: {label}\nQuery:", " "


class Report:
    def __init__(self):
        self.rows: List[tuple] = []

    def add(self, level: str, check: str, msg: str):
        self.rows.append((level, check, msg))

    def pass_(self, c, m): self.add("PASS", c, m)
    def fail(self, c, m): self.add("FAIL", c, m)
    def warn(self, c, m): self.add("WARN", c, m)
    def info(self, c, m): self.add("INFO", c, m)
    def skip(self, c, m): self.add("SKIP", c, m)

    @property
    def failed(self) -> bool:
        return any(r[0] == "FAIL" for r in self.rows)

    @property
    def skipped_load_bearing(self) -> List[str]:
        return sorted({r[1] for r in self.rows if r[0] == "SKIP" and r[1] in LOAD_BEARING})

    def text(self) -> str:
        w = max((len(r[1]) for r in self.rows), default=10)
        return "\n".join(f"{lv:5s} {c:<{w}s}  {m}" for lv, c, m in self.rows)


class Ctx:
    def __init__(self, run: Path, repo: Path, args, rep: Report):
        self.run, self.repo, self.args, self.rep = run, repo, args, rep
        self.recs: List[dict] = []
        self.by_type: Dict[str, List[dict]] = defaultdict(list)
        self.data: Optional[Path] = None
        self.smoke = 0
        self.dry = False
        self.jobs: dict = {}
        self.tok_total = 0
        self.dur_sum = 0.0

    @property
    def full(self) -> bool:
        return not self.smoke and not self.dry

    def first(self, typ: str) -> Optional[dict]:
        return self.by_type[typ][0] if self.by_type.get(typ) else None


def canon(o) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha(b) -> str:
    return hashlib.sha256(b.encode("utf-8") if isinstance(b, str) else b).hexdigest()


def sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def gz_bytes(p: Path) -> Optional[bytes]:
    try:
        raw = p.read_bytes()
        return gzip.decompress(raw) if raw else None            # an empty file is not an empty segment
    except (OSError, EOFError):
        return None


def parse_iso(t: str) -> float:
    from datetime import datetime, timezone
    return datetime.strptime(t, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()


def b64url(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---- chain --------------------------------------------------------------------------------------------------------------
def segments(chain_dir: Path, rep: Report) -> List[Path]:
    found: Dict[int, Dict[str, Path]] = {}
    for p in chain_dir.iterdir():
        m = SEG.match(p.name)
        if m:
            found.setdefault(int(m.group(1)), {})["gz" if p.name.endswith(".gz") else "raw"] = p
    out = []
    for i in sorted(found):
        f = found[i]
        if len(f) == 2:
            data = gz_bytes(f["gz"])
            if data is None or data != f["raw"].read_bytes():
                rep.fail("chain", f"segment {i:04d} exists twice (raw and compressed) and the copies are not identical")
            out.append(f["gz"])
        else:
            out.append(next(iter(f.values())))
    return out


def load_chain(ctx: Ctx):
    rep, run = ctx.rep, ctx.run
    chain = run / "chain"
    if not chain.is_dir():
        rep.fail("chain", "no chain/ directory")
        return
    segs = segments(chain, rep)
    idx = [int(SEG.match(p.name).group(1)) for p in segs]
    if not segs or idx != list(range(len(idx))):
        rep.fail("chain", f"segment numbers are not contiguous from 0: {idx[:12]}")
    prev, seq, bad = GENESIS, -1, None
    for p in segs:
        data = gz_bytes(p) if p.name.endswith(".gz") else p.read_bytes()
        if data is None:
            bad = bad or f"{p.name}: not readable (truncated or corrupt)"
            continue
        lines = data.split(b"\n")
        for k, raw in enumerate(lines):
            if not raw:
                if k != len(lines) - 1:
                    bad = bad or f"{p.name}: empty line {k + 1}"
                continue
            try:
                r = json.loads(raw)
            except json.JSONDecodeError:
                bad = bad or f"{p.name}: line {k + 1} is not JSON"
                continue
            body = {x: y for x, y in r.items() if x != "hash"}
            if r.get("seq") != seq + 1:
                bad = bad or f"{p.name}: line {k + 1}: seq {r.get('seq')} follows {seq}"
            elif r.get("prev") != prev:
                bad = bad or f"{p.name}: seq {r.get('seq')}: link to the previous record is broken"
            elif sha(canon(body)) != r.get("hash"):
                bad = bad or f"{p.name}: seq {r.get('seq')}: hash does not match the record"
            if canon(r) != raw.decode("utf-8"):
                bad = bad or f"{p.name}: seq {r.get('seq')}: line is not in canonical form"
            prev, seq = r.get("hash"), r.get("seq", seq + 1)
            ctx.recs.append(r)
            ctx.by_type[r["type"]].append(r)
    if bad:
        rep.fail("chain", bad)
    elif not ctx.recs:
        rep.fail("chain", "the chain holds no records")
    else:
        rep.pass_("chain", f"{len(ctx.recs)} records in {len(segs)} segments: every hash and link is valid (head {prev[:16]}...)")
    if ctx.recs and ctx.recs[0]["type"] != "run_start":
        rep.fail("records", f"the first record is {ctx.recs[0]['type']}, not run_start")
    rs = ctx.first("run_start")
    if rs:
        ctx.smoke, ctx.dry = int(rs["d"].get("smoke") or 0), bool(rs["d"].get("dry_run"))
        rid = run / "RUN_ID.json"
        if rid.exists() and json.loads(rid.read_text()).get("run_id") != rs["d"].get("run_id"):
            rep.fail("records", "RUN_ID.json names another run than the chain")


def check_clock(ctx: Ctx):
    rep = ctx.rep
    last_t, last_m, boots, hard, soft = None, None, [], [], []
    for r in ctx.recs:
        t = parse_iso(r["t"])
        if last_t is not None and t < last_t - 2.0:
            (hard if last_t - t > 120 else soft).append(f"seq {r['seq']}: wall clock went back by {last_t - t:.1f} s")
        last_t = max(last_t or t, t)
        if r["type"] in ("machine", "sample", "driver_resume"):
            b = r["d"].get("boot_id")
            if b and (not boots or boots[-1][0] != b):
                boots.append((b, r["seq"], r["type"]))
        if last_m is not None and r["mono_ns"] < last_m and r["type"] != "driver_resume" and not (len(boots) > 1 and boots[-1][1] <= r["seq"]):
            hard.append(f"seq {r['seq']}: monotonic clock went back")
        last_m = r["mono_ns"] if r["type"] != "driver_resume" else None
    (rep.fail if hard else rep.pass_)("clock", "; ".join(hard[:3]) if hard else "wall clock and monotonic clock never run backwards" + (f" (small corrections: {len(soft)})" if soft else ""))
    if len(boots) > 1:
        resumes = [r["seq"] for r in ctx.by_type.get("driver_resume", [])]
        unexplained = [b for b in boots[1:] if not any(s >= b[1] - 1 and s <= b[1] + 1 for s in resumes) and b[2] != "driver_resume"]
        (rep.fail if unexplained else rep.warn)("boot", f"the VM rebooted {len(boots) - 1} time(s) during the run" + ("; a reboot is not followed by a driver resume" if unexplained else "; the driver resumed after it (the canaries show the model answered the same)"))
    else:
        rep.pass_("boot", "one boot of the VM throughout")


# ---- files --------------------------------------------------------------------------------------------------------------
def check_files(ctx: Ctx):
    rep, run = ctx.rep, ctx.run
    sums = run / "SHA256SUMS"
    if sums.exists():
        bad, n = [], 0
        listed = set()
        for line in sums.read_text().splitlines():
            h, name = line.split(None, 1)
            n += 1
            listed.add(name.strip())
            p = run / name.strip()
            if not p.is_file() or sha_file(p) != h:
                bad.append(name.strip())
        extra = [p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS", "FINAL.json", "STOP") and p.relative_to(run).as_posix() not in listed]
        (rep.fail if bad or extra else rep.pass_)("files", f"SHA256SUMS: {n - len(bad)}/{n} files match" + (f"; MODIFIED OR MISSING: {bad[:5]}" if bad else "") + (f"; NOT LISTED: {extra[:5]}" if extra else ""))
    else:
        rep.fail("files", "no SHA256SUMS")
    fin = run / "FINAL.json"
    if fin.exists() and ctx.recs:
        f = json.loads(fin.read_text())
        ok = f.get("head") == ctx.recs[-1]["hash"] and f.get("records") == len(ctx.recs)
        (rep.pass_ if ok else rep.fail)("files", f"FINAL.json names the head of the chain ({len(ctx.recs)} records)" if ok else "FINAL.json does not match the chain")
    elif ctx.full:
        rep.fail("files", "no FINAL.json: the run was not closed")
    last: Dict[str, dict] = {}
    for r in ctx.by_type.get("artifact", []):
        last[r["d"]["path"]] = r["d"]                       # a re-run of a phase rewrites a file: the LAST record is the one that must match
    bad = [p for p, d in last.items() if not (run / p).is_file() or sha_file(run / p) != d["sha256"]]
    (rep.fail if bad else rep.pass_)("artifacts", f"{len(last) - len(bad)}/{len(last)} artifacts hashed in the chain match their files" + (f"; MODIFIED: {bad[:5]}" if bad else ""))
    b = ctx.first("bundle")
    if b:
        files = b["d"]["files"]
        lst = sha("".join(f"{h}  {n}\n" for n, h in sorted(files.items())))
        bad = [n for n, h in files.items() if not (run / n).is_file() or sha_file(run / n) != h]
        later = re.compile(r"^(anchors/\d{4}\.jwt|anchors/jwks\.json|chain/events-\d{4}-(99-close|resume-\d+)\.jsonl(\.gz)?|SHA256SUMS|FINAL\.json|STOP)$")
        unlisted = [rel for rel in (p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file()) if rel not in files and not later.match(rel)]
        ok = lst == b["d"]["listing_sha256"] and not bad and not unlisted
        (rep.pass_ if ok else rep.fail)("bundle", f"the file listing sealed in the chain at close ({len(files)} files) matches the bundle; nothing unlisted" if ok
                                        else f"sealed listing: digest ok={lst == b['d']['listing_sha256']}, modified {bad[:4]}, unlisted {unlisted[:4]}")
    elif ctx.full:
        rep.fail("bundle", "no bundle record: the run was not closed")


# ---- required evidence, identity ----------------------------------------------------------------------------------------
def check_required(ctx: Ctx):
    rep = ctx.rep
    if not ctx.full:
        rep.warn("records", f"{'SMOKE' if ctx.smoke else 'DRY'} RUN" + (f" ({ctx.smoke} queries per job)" if ctx.smoke else " without hardware attestation") + ": a test of the logging, not an experiment")
        return
    missing = [t for t in REQUIRED_ONCE if not ctx.by_type.get(t)]
    gates = [r for r in ctx.by_type.get("gate", []) if "passed" in r["d"]]
    if len(gates) < 2:
        missing.append("gate x2")
    ends = [r["d"]["phase"] for r in ctx.by_type.get("phase_end", [])]
    missing += [f"phase_end:{p}" for p in REQUIRED_PHASES if p not in ends]
    if len(ctx.by_type.get("canary", [])) < 5:
        missing.append("canary x5")
    if not ctx.by_type.get("code_unchanged_check"):
        missing.append("code_unchanged_check")
    (rep.fail if missing else rep.pass_)("records", f"missing evidence: {missing}" if missing else "every required record and phase of a full run is present")
    ri = next((i for i, r in enumerate(ctx.recs) if r["type"] == "run_end"), None)
    tail_ok = ri is not None and all(r["type"] in ("anchor_request", "anchor", "anchor_failed", "phase_end") for r in ctx.recs[ri + 1:]) and ctx.recs[-1]["type"] == "phase_end"
    (rep.pass_ if tail_ok else rep.fail)("records", "the log is closed: run_end, the final attestation, then phase_end(close) as the last record" if tail_ok else "the log is not properly closed")
    if ctx.by_type.get("anchor_skipped"):
        rep.fail("anchors", f"{len(ctx.by_type['anchor_skipped'])} anchors were skipped in a full run")


def build_prompt(fmt: str, query: str, label: str):
    if fmt == "direct":
        head = f"Query: {query}\nIntent:"
        return head + " " + label, len(head)
    if fmt == "channel":
        head = f"Intent: {label}\nQuery:"
        return head + " " + query, len(head)
    if fmt == "channel_desc":
        head = f"This message is about {label}.\nMessage:"
        return head + " " + query, len(head)
    raise ValueError(fmt)


def check_identity(ctx: Ctx):
    rep, repo = ctx.rep, ctx.repo
    gates = [r for r in ctx.by_type.get("gate", []) if "passed" in r["d"]]
    for g in gates:
        (rep.pass_ if g["d"]["as_expected"] else rep.warn)("gate", f"{g['d']['name']}: passed={g['d']['passed']} (pre-registered expectation: {g['d']['expected_passed']})")
    fr = ctx.first("freeze")
    first_test = next((r for r in ctx.recs if r["type"] == "job_start" and TEST_JOB.match(r["d"]["job"])), None)
    if first_test and not fr:
        rep.fail("freeze", "test queries were scored but there is no freeze record")
    elif fr and first_test:
        anch = [r for r in ctx.by_type.get("anchor", []) if r["d"]["label"] == "freeze" and r["d"]["request_seq"] > fr["seq"] and r["seq"] < first_test["seq"]]
        gate_ok = all(g["seq"] < fr["seq"] for g in gates)
        ok = fr["seq"] < first_test["seq"] and gate_ok and (bool(anch) or not ctx.full)
        (rep.pass_ if ok else rep.fail)("freeze", f"gates, then the freeze (seq {fr['seq']}), then its attestation token (requested at seq {anch[0]['d']['request_seq'] if anch else '-'}), then the first test query (seq {first_test['seq']})"
                                        if ok else f"order violated, or no attestation was requested after the freeze and before the first test query (gates first: {gate_ok})")
    cm = ctx.first("code_manifest")
    ci = ctx.by_type.get("code_unchanged_check", [])
    if cm and ci:
        same = ci[-1]["d"]["git"]["commit"] == cm["d"]["git"]["commit"] and not ci[-1]["d"]["dirty"] and ci[-1]["d"]["data"]["ok"]
        (rep.pass_ if same else (rep.fail if ctx.full else rep.warn))("identity", f"code at the end = code at the start (commit {cm['d']['git']['commit'][:12]}, clean) and the data files still match SHA256SUMS" if same else "code or data changed during the run (or the checkout was not clean)")
    elif cm:
        rep.warn("identity", f"commit {cm['d']['git']['commit'][:12]}; no end-of-run check in this log")
    if cm:
        if cm["d"]["git"]["dirty"]:
            (rep.fail if ctx.full else rep.warn)("identity", "the checkout was modified (dirty) when the run started")
        if repo:
            diff = [f for f, h in cm["d"]["files"].items() if (repo / f).is_file() and sha_file(repo / f) != h]
            gone = [f for f in cm["d"]["files"] if not (repo / f).is_file()]
            if not diff and not gone:
                rep.pass_("code", f"all {len(cm['d']['files'])} files that executed are byte-identical to those in this repository")
            else:
                rep.warn("code", f"{len(diff)} files differ and {len(gone)} are missing in this repository compared with the code that ran (check out commit {cm['d']['git']['commit'][:12]}): {(diff + gone)[:4]}")
    dm = ctx.first("data_manifest")
    if dm:
        (rep.pass_ if dm["d"]["check"]["ok"] else rep.fail)("data", f"{dm['d']['check']['files']} data files match SHA256SUMS at the start")
        if repo and (repo / "data" / "clinc150" / "SHA256SUMS").exists():
            mine = sha_file(repo / "data" / "clinc150" / "SHA256SUMS")
            (rep.pass_ if mine == dm["d"]["check"]["listing_sha256"] else rep.fail)("data", "the data listing (SHA256SUMS) of this repository is the one the run verified"
                                                                                    if mine == dm["d"]["check"]["listing_sha256"] else "this repository's data/clinc150/SHA256SUMS differs from the one the run verified")
    mm = ctx.first("model_manifest")
    if mm:
        d = mm["d"]
        declared = d.get("declared") or {}
        (rep.pass_ if d.get("matches_declared") else (rep.fail if ctx.full else rep.warn))(
            "model", f"weights sha256 {str(d.get('weights_sha256'))[:16]}... " + (f"= declared ({declared.get('id')} @ {str(declared.get('revision'))[:10]})" if d.get("matches_declared") else "differs from or lacks the declared value")
            + f"; {d.get('model_type')} {d.get('architectures')}, checkpoint dtype {d.get('torch_dtype')}")
    gp = ctx.first("gpu_evidence")
    if gp:
        d = gp["d"]
        cpu_only = not d["device_nodes"] and d["nvidia_smi"] == "absent" and not d["gpu_pci_lines"]
        (rep.pass_ if cpu_only else rep.fail)("cpu-only", ("no GPU compute interface (/dev/nvidia*, /dev/kfd, /dev/dri/renderD*), no nvidia-smi, no GPU PCI device" + ("" if d["lspci_available"] else " (lspci not installed)")
                                                          + (f"; display-only nodes {d['display_nodes']}" if d.get("display_nodes") else "")) if cpu_only else f"GPU evidence: {d}")
    ma = ctx.first("machine")
    if ma:
        mem = ma["d"].get("mem_total_kb")
        rep.info("machine", f"{ma['d']['cpu_model']}, {ma['d']['vcpus']} vCPUs, {(mem or 0) // 1024} MB RAM, {ma['d']['os']}, kernel {ma['d']['kernel']}")
    sm = ctx.first("server_manifest")
    if sm:
        nr = str(sm["d"].get("systemd", {}).get("NRestarts", "0"))
        if nr not in ("0", ""):
            rep.warn("server", f"the model server had been restarted {nr} times before the run started")
    for r in ctx.by_type.get("vllm_pid_change", []):
        rep.warn("server", f"the model server's processes changed at seq {r['seq']} (a restart during the run; the canaries must be identical across it)")
    st = ctx.first("selftest")
    if st and ctx.full and st["d"]["rc"] != 0:
        rep.fail("identity", f"the unit tests failed on the VM before the run: {st['d']['summary']}")
    spec = repo / "src" / "webapp" / "lib" / "ccr" / "spec.json" if repo else None
    if spec and spec.exists():
        sp = json.loads(spec.read_text())["prompt"]
        (rep.pass_ if (sp["head"], sp["joiner"]) == (SPEC_PROMPT_HEAD, SPEC_PROMPT_JOINER) else rep.fail)("identity", "spec.json of this repository defines the prompt that this verifier rebuilds (Intent: <label> / Query: <text>)")
    fm = {r["d"]["fmt"] for r in ctx.by_type.get("job_start", [])}
    (rep.pass_ if fm <= {"channel"} else rep.fail)("identity", f"every scoring job used the prompt format 'channel' ({sorted(fm)})")
    odd = {(r["d"]["batch"], r["d"]["parallel"], r["d"]["window"]) for r in ctx.by_type.get("job_start", [])} - {(8, 3, 2)}
    if odd:
        rep.warn("identity", f"scorer settings other than the pre-registered batch/parallel/window (8, 3, 2): {sorted(odd)}")


# ---- anchors ------------------------------------------------------------------------------------------------------------
def load_trust() -> Optional[dict]:
    p = Path(__file__).resolve().parent / "trust_anchors.json"
    return json.loads(p.read_text()) if p.exists() else None


def have_crypto() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def verify_rs256(jwt: str, cert_b64: Optional[str] = None, jwk: Optional[dict] = None) -> Optional[str]:
    """None if the signature verifies against the given certificate (DER, base64) or JWK, else a reason."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
    except ImportError:
        return "cryptography not installed"
    h, p, s = jwt.split(".")
    try:
        if cert_b64:
            pub = x509.load_der_x509_certificate(base64.b64decode(cert_b64)).public_key()
        else:
            pub = rsa.RSAPublicNumbers(int.from_bytes(b64url(jwk["e"]), "big"), int.from_bytes(b64url(jwk["n"]), "big")).public_key()
        pub.verify(b64url(s), f"{h}.{p}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return None
    except Exception as e:  # noqa: BLE001
        return f"signature invalid ({type(e).__name__})"


def check_anchors(ctx: Ctx):
    rep, run, a = ctx.rep, ctx.run, ctx.args
    anchors = ctx.by_type.get("anchor", [])
    if not anchors:
        (rep.fail if ctx.full else rep.warn)("anchors", "no attestation anchors in this log" + ("" if ctx.full else " (a dry run): tamper-evident, but not tied to hardware or a trusted clock"))
        return
    by_seq = {r["seq"]: r for r in ctx.recs}
    trust = load_trust()
    pinned = {k["kid"]: k for k in (trust or {}).get("keys", [])}
    external = None                                           # key set from the issuer itself (--online) or given by the auditor (--jwks)
    if a.jwks:
        external = json.loads(Path(a.jwks).read_text())
    elif a.online:
        import urllib.request
        iss = json.loads(b64url((run / anchors[0]["d"]["file"]).read_text().strip().split(".")[1]))["iss"]
        external = json.loads(urllib.request.urlopen(iss.rstrip("/") + "/certs", timeout=60).read())
    ext_keys = {k["kid"]: k for k in (external or {}).get("keys", [])}
    bj = run / "anchors" / "jwks.json"
    bundle_keys = {k["kid"]: k for k in (json.loads(bj.read_text()).get("keys", []) if bj.exists() else [])}
    pin_issuers = {(trust or {}).get("issuer")} if trust else set()
    reg = (ctx.repo / "tools" / "verify" / "registry.json") if ctx.repo else None
    if reg and reg.exists():
        pin_issuers |= set(json.loads(reg.read_text()).get("issuers", []))
    pin_issuers = {i.rstrip("/") for i in pin_issuers if i}
    problems, src, vms, meas, iats, labels = [], defaultdict(int), set(), set(), [], defaultdict(list)
    for an in anchors:
        d = an["d"]
        f = run / d["file"]
        if not f.is_file():
            problems.append(f"{d['file']} missing")
            continue
        jwt = f.read_text().strip()
        if sha(jwt) != d["jwt_sha256"]:
            problems.append(f"{d['file']}: hash differs from the chain")
            continue
        head, claims = json.loads(b64url(jwt.split(".")[0])), json.loads(b64url(jwt.split(".")[1]))
        req = by_seq.get(d["request_seq"])
        if not req or req["type"] != "anchor_request" or req["hash"] != d["nonce"]:
            problems.append(f"{d['file']}: its nonce is not the hash of its request record")
        nb = ((claims.get("x-ms-runtime") or {}).get("client-payload") or {}).get("nonce", "")
        if base64.b64decode(nb + "=" * (-len(nb) % 4)).decode("utf-8", "replace") != d["nonce"]:
            problems.append(f"{d['file']}: the token's nonce differs from the one in the chain")
        if pin_issuers and str(claims.get("iss", "")).rstrip("/") not in pin_issuers:
            problems.append(f"{d['file']}: issuer {claims.get('iss')} is not a pinned issuer")
        tee = claims.get("x-ms-isolation-tee") or {}
        if tee.get("x-ms-attestation-type") != "sevsnpvm" or tee.get("x-ms-compliance-status") != "azure-compliant-cvm" or tee.get("x-ms-sevsnpvm-is-debuggable") is not False:
            problems.append(f"{d['file']}: not an SEV-SNP, compliant, non-debuggable confidential VM")
        vm, lm = claims.get("x-ms-azurevm-vmid"), tee.get("x-ms-sevsnpvm-launchmeasurement")
        if not vm or not lm:
            problems.append(f"{d['file']}: the token names no VM or no launch measurement")
        vms.add(vm)
        meas.add(lm)
        iat = claims.get("iat")
        iats.append(iat)
        labels[d["label"]].append(an)
        if req and iat is not None:
            t_req, t_rec = parse_iso(req["t"]), parse_iso(an["t"])
            if not (t_req - SKEW_S <= iat <= t_rec + SKEW_S):
                problems.append(f"{d['file']}: token time {iat} is more than {SKEW_S:.0f} s outside the VM's own bracket [{t_req:.0f}, {t_rec:.0f}]")
        kid = head.get("kid")
        why, how = "no key", "none"
        if kid in pinned:
            why, how = verify_rs256(jwt, cert_b64=pinned[kid]["x5c"][0]), "pinned"
        elif kid in ext_keys:
            k = ext_keys[kid]
            why, how = verify_rs256(jwt, cert_b64=(k.get("x5c") or [None])[0], jwk=None if k.get("x5c") else k), "issuer" if a.online else "given"
        elif kid in bundle_keys:
            k = bundle_keys[kid]
            why, how = verify_rs256(jwt, cert_b64=(k.get("x5c") or [None])[0], jwk=None if k.get("x5c") else k), "bundle"
        if why is None:
            src[how] += 1
        elif why in ("cryptography not installed", "no key"):
            src["unverified"] += 1
        else:
            src["invalid"] += 1
            problems.append(f"{d['file']}: {why} (key from {how})")
    if any(b < x for x, b in zip(iats, iats[1:])):
        problems.append("token times are not increasing")
    if len(meas) > 1:
        problems.append(f"launch measurement changed during the run: {len(meas)} values")
    if len(vms) > 1:
        problems.append("tokens come from more than one VM")
    (rep.fail if problems else rep.pass_)("anchors", "; ".join(problems[:4]) if problems else
                                         f"{len(anchors)} tokens: nonce = hash of its request record, SEV-SNP / compliant / not debuggable, one VM and one launch measurement, issuer pinned, "
                                         f"times increasing and within {SKEW_S:.0f} s of the VM's bracket; Microsoft time spans {(iats[-1] - iats[0]) / 3600:.2f} h")
    if src.get("invalid"):
        pass                                                   # already reported as a failure above
    elif src.get("unverified"):
        rep.skip("anchor-signatures", f"{src['unverified']} tokens could not be verified ({'their key is in no key set' if have_crypto() else 'install `cryptography`'})")
    elif src.get("bundle"):
        rep.skip("anchor-signatures", f"{src['bundle']} of {len(anchors)} tokens verify only against the key set inside the bundle, which proves consistency, not origin: "
                                      "pin the issuer's certificates (tools/audit/trust_anchors.json) or use --online / --jwks")
    else:
        rep.pass_("anchor-signatures", f"{dict(src)}: every RS256 signature verifies against the issuer's certificate (pinned before the run in tools/audit/trust_anchors.json" + ("; --online key set also consulted" if a.online else "") + ")")
    t0 = next((r for r in ctx.recs if r["type"] == "job_start"), None)
    if ctx.full:
        msgs = []
        gen = labels.get("genesis", [])
        if not gen or (t0 and gen[0]["seq"] > t0["seq"]):
            msgs.append("no genesis token before the first scoring job")
        ri = ctx.first("run_end")
        fin = [r for r in labels.get("final", []) if ri and r["d"]["request_seq"] > ri["seq"]]
        if not fin:
            msgs.append("no final token requested after run_end")
        gaps = [(b - x, an["d"]["file"]) for x, b, an in zip(iats, iats[1:], anchors[1:])]
        worst = max(gaps, default=(0, ""))
        if worst[0] > MAX_GAP_S:
            msgs.append(f"{worst[0] / 60:.0f} minutes without a token before {worst[1]} (limit {MAX_GAP_S / 60:.0f})")
        nfail = len(ctx.by_type.get("anchor_failed", []))
        (rep.fail if msgs else rep.pass_)("anchor-coverage", "; ".join(msgs) if msgs else
                                          f"a token at the start (genesis), at every phase end and bank, and at the end (final, requested after run_end); longest gap {worst[0] / 60:.1f} min (limit {MAX_GAP_S / 60:.0f}); failed requests: {nfail}")
        if nfail:
            rep.warn("anchor-coverage", f"{nfail} attestation requests failed and were retried")
    else:
        rep.info("anchor-coverage", f"{len(anchors)} tokens (coverage is required only in full runs)")


# ---- requests and score files -------------------------------------------------------------------------------------------
def span_logprob(tokens, lps, prompt: str, start: int):
    toks, lps = list(tokens), list(lps)
    if len(toks) != len(lps):
        raise ValueError("length")
    if toks and toks[0] == "<bos>":
        toks, lps = toks[1:], lps[1:]
    if "".join(toks) != prompt:
        raise ValueError("tokens do not reproduce the prompt")
    pos, si = 0, None
    for i, t in enumerate(toks):
        if pos == start:
            si = i
            break
        if pos > start:
            break
        pos += len(t)
    if si is None:
        raise ValueError("no token boundary at the span start")
    seg = lps[si:]
    if not seg or any(v is None for v in seg):
        raise ValueError("empty span or missing log-prob")
    return float(sum(seg)), len(seg)


def task_paths(data: Path, job: str):
    kind, *rest = job.split("/")
    if kind == "k50":
        return data / "k50_gate" / "tasks" / f"{rest[0]}.jsonl", data / "k50_gate" / "scoring_labels.json"
    if kind in ("banks", "replay"):
        return data / "banks" / rest[0] / "tasks" / f"{rest[1]}.jsonl", data / "banks" / rest[0] / "scoring_labels.json"
    return None, None


def score_path(run: Path, job: str) -> Path:
    kind, *rest = job.split("/")
    return run / "scores" / ("k50" if kind == "k50" else "banks") / (rest[0] + ".jsonl" if kind == "k50" else f"{rest[0]}/{rest[1]}.jsonl")


def check_requests(ctx: Ctx):
    rep, run, data = ctx.rep, ctx.run, ctx.data
    jobs = defaultdict(lambda: {"starts": [], "ends": [], "qdone": []})
    cache: Dict[str, tuple] = {}
    chunks: Dict[tuple, dict] = {}
    n_req = n_prompt = n_q = tok_total = usage_mismatch = 0
    problems: List[str] = []
    dur_sum = 0.0

    def meta(job):
        if job not in cache:
            tp, lp = task_paths(data, job) if data else (None, None)
            cache[job] = ({json.loads(l)["id"]: json.loads(l) for l in tp.read_text().splitlines() if l.strip()}, json.loads(lp.read_text())) if tp and tp.exists() else (None, None)
        return cache[job]

    fmt_of: Dict[str, str] = {}
    for r in ctx.recs:
        t, d = r["type"], r["d"]
        if t == "job_start":
            jobs[d["job"]]["starts"].append(r)
            fmt_of[d["job"]] = d["fmt"]
        elif t == "job_end":
            jobs[d["job"]]["ends"].append(r)
        elif t == "req":
            n_req += 1
            job, qid = d["job"], d["qid"]
            tasks, labels = meta(job)
            fmt = fmt_of.get(job, "channel")
            if d["status"] != 200 or len(d["prompts"]) != len(d["cands"]) or d["m1"] < d["m0"] or d["t1"] < d["t0"]:
                problems.append(f"seq {r['seq']}: unexpected status, prompt count or time order")
            dur_sum += max(0, d["m1"] - d["m0"]) / 1e9
            tot = 0
            for cand, pr in zip(d["cands"], d["prompts"]):
                n_prompt += 1
                try:
                    s, n = span_logprob(pr["tokens"], pr["logprobs"], pr["text"], pr["span_start"])
                except ValueError as e:
                    problems.append(f"seq {r['seq']}: {e}")
                    continue
                if (s, n) != (pr["span_sum"], pr["span_n"]):
                    problems.append(f"seq {r['seq']}: logged span sum/count differ from the recomputation")
                tot += len(pr["tokens"])
                if tasks is not None:
                    q = tasks.get(qid)
                    if q is None:
                        problems.append(f"seq {r['seq']}: query {qid} is not in the released task file")
                    else:
                        text, start = build_prompt(fmt, q["text"], labels[cand])
                        if text != pr["text"] or start != pr["span_start"]:
                            problems.append(f"seq {r['seq']}: prompt differs from the one rebuilt from the released data")
            if not job.startswith("replay/"):
                tok_total += tot
            if d.get("usage") and d["usage"].get("prompt_tokens") != tot:
                usage_mismatch += 1
            chunks.setdefault((job, qid), {})[d["chunk"]] = d
        elif t == "qdone":
            n_q += 1
            job, rec = d["job"], d["rec"]
            jobs[job]["qdone"].append((r, d))
            ch = chunks.pop((job, rec["id"]), None)
            if ch is None:
                problems.append(f"seq {r['seq']}: query record without requests")
                continue
            by_cand: Dict[int, tuple] = {}
            tok = 0
            for c in ch.values():
                for cand, pr in zip(c["cands"], c["prompts"]):
                    by_cand[cand] = (round(pr["span_sum"], 6), pr["span_n"])
                    tok += len(pr["tokens"])
            if [by_cand.get(c, (None, None))[0] for c in rec["cands"]] != rec["s"] or [by_cand.get(c, (None, None))[1] for c in rec["cands"]] != rec["n"] or tok != rec["tok"]:
                problems.append(f"seq {r['seq']}: query record {rec['id']} differs from its requests")
            line = json.dumps({k: rec[k] for k in ("id", "kind", "y", "cands", "s", "n", "tok")}, separators=(",", ":")) + "\n"   # the scorer's key order
            if sha(line) != d["line_sha256"]:
                problems.append(f"seq {r['seq']}: line hash differs from the record")
            tasks, labels = meta(job)
            if tasks is not None:
                q = tasks.get(rec["id"])
                want = (q.get("cands") or list(range(len(labels)))) if q else None
                if q is None or rec["cands"] != want or rec["y"] != q.get("y") or rec["kind"] != q.get("kind"):
                    problems.append(f"seq {r['seq']}: query record {rec['id']} has other candidates, label or kind than the released task")
    if not data:
        rep.skip("requests", "the released data was not found (--repo): prompts could not be rebuilt")
    (rep.fail if problems else rep.pass_)("requests", f"{n_req} requests / {n_prompt} prompts: tokens, log-probabilities, span sums, prompts (rebuilt from the released data: {'yes' if data else 'NO'}) "
                                          f"and {n_q} query records are consistent" + (f"; FIRST PROBLEMS: {problems[:3]}" if problems else ""))
    rep.info("requests", f"{len(ctx.by_type.get('req_error', []))} failed attempts (retried) in the log; usage.prompt_tokens differs from the logged token count in {usage_mismatch} requests")
    bad, files = [], 0
    for job, js in sorted(jobs.items()):
        if job.startswith("replay/"):
            continue
        f = score_path(run, job)
        if not f.exists():
            bad.append(f"{job}: score file missing")
            continue
        files += 1
        lines = f.read_text().splitlines(keepends=True)
        if [sha(l) for l in lines] != [d["line_sha256"] for _, d in js["qdone"]]:
            bad.append(f"{job}: score file lines differ from the logged query records")
        if js["ends"] and js["ends"][-1]["d"]["out_sha256"] != sha_file(f):
            bad.append(f"{job}: file hash differs from job_end")
        ids = [json.loads(l)["id"] for l in lines]
        if len(ids) != len(set(ids)):
            bad.append(f"{job}: a query appears twice in the score file")
    (rep.fail if bad else rep.pass_)("score-files", f"{files} score files equal the logged query records line by line, no query twice" + (f"; {bad[:3]}" if bad else ""))
    if not ctx.full:
        rep.skip("completeness", "smoke or dry run: partial score files by design")
    elif not data:
        rep.skip("completeness", "no released data to compare the ids with")
    else:
        m = json.loads((data / "banks" / "meta.json").read_text())["banks"]
        miss, n_jobs = [], 0
        expect = {f"banks/{b}/{t}" for b, v in m.items() for t in v["counts"]} | {"k50/dev_eval", "k50/dev_cal"}
        got = {j for j in jobs if not j.startswith("replay/")}
        if expect != got:
            miss.append(f"jobs differ: missing {sorted(expect - got)[:3]}, unexpected {sorted(got - expect)[:3]}")
        for job in sorted(got & expect):
            tp, _ = task_paths(data, job)
            ids = [json.loads(l)["id"] for l in tp.read_text().splitlines() if l.strip()]
            want = ids[:140] if job == "k50/dev_eval" else ids
            f = score_path(run, job)
            have = {json.loads(l)["id"] for l in f.read_text().splitlines() if l.strip()} if f.exists() else set()
            n_jobs += 1
            if have != set(want):
                miss.append(f"{job}: {len(have & set(want))} of {len(want)} released ids")
        (rep.fail if miss else rep.pass_)("completeness", f"{n_jobs} jobs: every released query id is scored exactly once (K=50 dev_eval: the first 140, Deviation 1)" if not miss else f"incomplete: {miss[:4]}")
    ctx.jobs, ctx.tok_total, ctx.dur_sum = jobs, tok_total, dur_sum


# ---- decisions: the CCR router from the score files ----------------------------------------------------------------------
def read_scores(f: Path):
    return [json.loads(l) for l in f.read_text().splitlines() if l.strip()]


METRICS = ("coverage", "mean_set_size", "singleton_rate", "answer_rate", "false_escalation", "wrong_answer_rate", "oos_native_recall", "oos_unknown_recall",
           "oos_native_answered", "oos_unknown_answered", "oos_native_mean_set", "oos_unknown_mean_set", "n_in", "n_native", "n_unknown")


def summarize(lines: List[dict]) -> dict:
    def rate(sel, f):
        return sum(1 for r in sel if f(r)) / len(sel) if sel else None
    ins = [r for r in lines if r["set"] == "in"]
    nat = [r for r in lines if r["set"] == "nat"]
    unk = [r for r in lines if r["set"] == "unk"]
    return {"coverage": rate(ins, lambda r: r["hit"]), "mean_set_size": sum(r["size"] for r in ins) / len(ins), "singleton_rate": rate(ins, lambda r: r["size"] == 1),
            "answer_rate": rate(ins, lambda r: r["decision"] == "answer"), "false_escalation": rate(ins, lambda r: r["decision"] == "escalate"),
            "wrong_answer_rate": rate(ins, lambda r: r["decision"] == "answer" and not r["hit"]),
            "oos_native_recall": rate(nat, lambda r: r["decision"] == "escalate"), "oos_unknown_recall": rate(unk, lambda r: r["decision"] == "escalate"),
            "oos_native_answered": rate(nat, lambda r: r["decision"] == "answer"), "oos_unknown_answered": rate(unk, lambda r: r["decision"] == "answer"),
            "oos_native_mean_set": sum(r["size"] for r in nat) / len(nat), "oos_unknown_mean_set": sum(r["size"] for r in unk) / len(unk),
            "n_in": len(ins), "n_native": len(nat), "n_unknown": len(unk)}


def check_decisions(ctx: Ctx, alpha=(1, 10)):
    rep, run, data = ctx.rep, ctx.run, ctx.data
    bdir = run / "scores" / "banks"
    meta = json.loads((data / "banks" / "meta.json").read_text())["banks"] if data else None
    if not bdir.is_dir() or not meta:
        rep.skip("decisions", "no score files or no released data to recompute from")
        return
    names = sorted(b for b in meta if all((bdir / b / f"{t}.jsonl").exists() for t in ("cal_val", "test_in", "test_oos_native", "test_oos_unknown")))
    if not names:
        rep.skip("decisions", "no complete bank in this run")
        return
    num, den = alpha
    lines: List[dict] = []
    tables: Dict[str, List[List[float]]] = {}
    K = 15                                                      # intents per bank; label index 15 is the generic prompt
    for b in names:
        per: List[List[float]] = [[] for _ in range(K)]
        for r in read_scores(bdir / b / "cal_val.jsonl"):
            d, dn = dict(zip(r["cands"], r["s"])), dict(zip(r["cands"], r["n"]))
            y = int(r["y"])
            per[y].append((d[K] - d[y]) / dn[y])
        tables[b] = [sorted(v) for v in per]
        for tag, task in (("in", "test_in"), ("nat", "test_oos_native"), ("unk", "test_oos_unknown")):
            for r in read_scores(bdir / b / f"{task}.jsonl"):
                s, n = r["s"], r["n"][0]
                nc = [(s[K] - s[y]) / n for y in range(K)]
                cnt = [sum(1 for v in tables[b][y] if v >= nc[y]) for y in range(K)]
                inset = [(1 + cnt[y]) * den > (len(tables[b][y]) + 1) * num for y in range(K)]
                size = sum(inset)
                y = r["y"] if tag == "in" else None
                lines.append({"bank": b, "set": tag, "id": r["id"], "y": y, "nc": nc, "cnt": cnt, "size": size,
                              "decision": "escalate" if size == 0 else ("answer" if size == 1 else "clarify"), "hit": (inset[y] if y is not None else None)})
    pooled = summarize(lines)
    per_bank = {b: summarize([r for r in lines if r["bank"] == b]) for b in names}
    rep.info("decisions", f"recomputed from the score files: {len(names)} banks, {len(lines)} test queries; coverage {pooled['coverage']:.4f}, mean |C| {pooled['mean_set_size']:.3f}, "
             f"false escalation {pooled['false_escalation']:.4f}, OOS escalated {pooled['oos_native_recall']:.3f}/{pooled['oos_unknown_recall']:.3f}")
    foreign = None
    outdir = ctx.recs[0]["d"].get("out") if ctx.recs else None
    for r in (x for x in ctx.recs if x["type"] == "step" and x["d"]["name"] in ("analyze_banks", "decision_trace")):
        argv = r["d"]["argv"]
        sc = argv[argv.index("--scores") + 1] if "--scores" in argv else ""
        if not (sc.rstrip("/") == f"{outdir}/scores/banks" if outdir else sc.rstrip("/").endswith("/scores/banks")):
            foreign = sc
    if foreign:
        rep.warn("decisions", f"the analysis of this bundle read score files from elsewhere ({foreign}): its outputs are not comparable with this bundle's scores")
        return
    resf = run / "analysis" / "out" / "results.json"
    if resf.exists():
        res = json.loads(resf.read_text())
        diff = {k: (pooled[k], res["table"]["ours"].get(k)) for k in METRICS if res["table"]["ours"].get(k) is None or abs(res["table"]["ours"][k] - pooled[k]) > 1e-12}
        for b in names:
            o = res["per_bank"].get(b, {}).get("ours", {})
            diff.update({f"{b}.{k}": (per_bank[b][k], o.get(k)) for k in METRICS if o.get(k) is None or abs(o[k] - per_bank[b][k]) > 1e-12})
        (rep.fail if diff else rep.pass_)("decisions", f"the CCR router recomputed here (pooled and for each of {len(names)} banks, {len(METRICS)} metrics each) equals results.json to 1e-12" if not diff
                                          else f"DIFFER from results.json: {dict(list(diff.items())[:4])}")
        check_runtime(ctx, res)
    else:
        rep.skip("decisions", "no analysis/out/results.json in this bundle")
    tr = run / "analysis" / "trace" / "decisions.jsonl.gz"
    if tr.exists():
        tl = [json.loads(l) for l in gzip.decompress(tr.read_bytes()).decode().splitlines() if l.strip()]
        mine = {(r["bank"], r["set"], r["id"]): r for r in lines}
        bad = [k for k in ((t["bank"], t["set"], t["id"]) for t in tl) if k not in mine]
        for t in tl:
            m = mine.get((t["bank"], t["set"], t["id"]))
            if m and (m["nc"] != t["nc"] or m["cnt"] != t["cnt"] or m["size"] != t["size"] or m["decision"] != t["decision"] or m["hit"] != t["hit"]):
                bad.append((t["bank"], t["set"], t["id"]))
        (rep.fail if bad or len(tl) != len(lines) else rep.pass_)("trace", f"all {len(tl)} lines of the decision trace (scores, counts, sets, decisions) equal the recomputation" if not bad and len(tl) == len(lines)
                                                                  else f"trace differs from the recomputation in {len(bad)} queries (lines: trace {len(tl)}, here {len(lines)})")
        ct = json.loads((run / "analysis" / "trace" / "calibration_tables.json").read_text())["banks"]
        same = all(ct[b]["sorted_nc"] == tables[b] for b in names if b in ct)
        (rep.pass_ if same else rep.fail)("trace", "calibration tables of the trace equal the tables recomputed from the cal_val score files")


def check_runtime(ctx: Ctx, res: dict):
    """The compute time reported in results.json (and the paper) against the chain."""
    rep = ctx.rep
    rt = res.get("runtime")
    if not rt:
        rep.skip("runtime", "results.json has no runtime section")
        return
    ends = [r["d"] for r in ctx.by_type.get("job_end", []) if not r["d"]["job"].startswith("replay/")]
    prompts, queries = sum(e["passes"] for e in ends), sum(e["n_written"] for e in ends)
    minutes = sum(e["seconds"] for e in ends) / 60.0
    tol = 0.05 * len(ends) + 0.1                                # the console log prints each job's minutes with one decimal
    ok = rt["scoring_prompts"] == prompts and rt["scoring_queries"] == queries and abs(rt["scoring_minutes"] - minutes) <= tol
    (rep.pass_ if ok else rep.fail)("runtime", f"results.json: {rt['scoring_prompts']} prompts, {rt['scoring_queries']} queries, {rt['scoring_minutes']} scorer minutes = the chain's {prompts}, {queries}, {minutes:.1f} (tolerance {tol:.1f} min)"
                                    if ok else f"results.json says {rt['scoring_prompts']} prompts / {rt['scoring_queries']} queries / {rt['scoring_minutes']} min, the chain {prompts} / {queries} / {minutes:.1f}")
    ce = ctx.first("ceremony")
    if ce and "ceremony_minutes" in rt:
        (rep.pass_ if abs(rt["ceremony_minutes"] - ce["d"]["seconds"] / 60.0) < 0.01 else rep.fail)("runtime", f"ceremony minutes in results.json ({rt['ceremony_minutes']}) = the chain's ({ce['d']['seconds'] / 60.0:.2f})")


# ---- corroboration ------------------------------------------------------------------------------------------------------
def replay_pick(seed: str, bank: str, task: str, ids: List[str], k: int) -> List[str]:
    return sorted(ids, key=lambda i: sha(f"{seed}|{bank}|{task}|{i}"))[:k]


def check_replay(ctx: Ctx):
    rep = ctx.rep
    plan, rp = ctx.first("replay_plan"), ctx.first("replay")
    if not plan or not rp:
        rep.skip("replay", "no replay in this log")
        return
    start = [r for r in ctx.by_type.get("phase_start", []) if r["d"]["phase"] == "replay" and r["seq"] < plan["seq"]]
    seed_ok = bool(start) and plan["d"]["seed"] == start[-1]["hash"][:16]
    orig: Dict[tuple, dict] = {}
    for r in ctx.by_type.get("qdone", []):
        j = r["d"]["job"]
        if j.startswith("banks/"):
            _, b, t = j.split("/")
            orig[(b, t, r["d"]["rec"]["id"])] = r["d"]["rec"]
    ids_by = defaultdict(list)
    for (b, t, i) in orig:
        ids_by[(b, t)].append(i)
    per_task = plan["d"]["per_task"]
    want = sorted((b, t, i) for (b, t), ids in ids_by.items() if t in per_task for i in replay_pick(plan["d"]["seed"], b, t, ids, per_task[t]))
    got = sorted((p["bank"], p["task"], p["id"]) for p in plan["d"]["picks"])
    rows = ident = 0
    worst = 0.0
    redone = set()
    for r in ctx.by_type.get("qdone", []):
        j = r["d"]["job"]
        if j.startswith("replay/"):
            _, b, t = j.split("/")
            n = r["d"]["rec"]
            redone.add((b, t, n["id"]))
            o = orig.get((b, t, n["id"]))
            if o is None:
                continue
            rows += 1
            ident += (n["s"] == o["s"] and n["n"] == o["n"] and n["cands"] == o["cands"])
            worst = max([worst] + [abs(x - y) for x, y in zip(n["s"], o["s"])])
    ok = seed_ok and want == got and redone == set(got) and rows == rp["d"]["queries"] and ident == rp["d"]["identical"] and abs(worst - rp["d"]["max_abs_diff"]) < 1e-12
    (rep.pass_ if ok else rep.fail)("replay", f"the replay sample follows from the chain (seed = hash of the phase start, rule sha256(seed|bank|task|id)); all {rows} re-scored queries recomputed from the chain: "
                                    f"{ident} bit-identical, max |difference| {worst:.2e}" if ok else
                                    f"the replay record disagrees with the chain (seed ok {seed_ok}, picks ok {want == got}, all re-scored {redone == set(got)})")
    (rep.pass_ if worst < 1e-3 else rep.warn)("replay", "the re-scored values agree with the original ones within 1e-3" if worst < 1e-3 else f"the re-scored values differ by up to {worst:.2e}")


def check_corroboration(ctx: Ctx):
    rep, run = ctx.rep, ctx.run
    samples = ctx.by_type.get("sample", [])
    anchors = ctx.by_type.get("anchor", [])
    if samples:
        times = [parse_iso(r["t"]) for r in samples]
        gaps = [b - a for a, b in zip(times, times[1:])]
        iv = sorted(gaps)[len(gaps) // 2] if gaps else 0
        long_gaps = [g for g in gaps if iv and g > 5 * iv]
        (rep.warn if long_gaps else rep.pass_)("samples", f"{len(samples)} resource samples, median spacing {iv:.0f} s" + (f"; {len(long_gaps)} gaps longer than 5x (VM paused?)" if long_gaps else ""))
        c0, c1 = samples[0]["d"].get("cpu"), samples[-1]["d"].get("cpu")
        tck = samples[0]["d"].get("clk_tck", 100)
        if c0 and c1:
            busy = sum(c1[k] - c0[k] for k in ("user", "nice", "system", "irq", "softirq")) / tck
            idle = sum(c1[k] - c0[k] for k in ("idle", "iowait")) / tck
            rep.info("cpu", f"system-wide CPU time over the run: busy {busy / 3600:.2f} core-hours, idle {idle / 3600:.2f} core-hours ({100 * busy / max(busy + idle, 1e-9):.0f}% busy); steal {(c1['steal'] - c0['steal']) / tck:.0f} s")
        w0 = [v for v in (samples[0]["d"].get("vllm") or {}).values() if v]
        w1 = [v for v in (samples[-1]["d"].get("vllm") or {}).values() if v]
        vcpu = None
        if w0 and w1:
            vcpu = (sum(v["utime"] + v["stime"] for v in w1) - sum(v["utime"] + v["stime"] for v in w0)) / tck
            rep.info("vllm-cpu", f"vLLM processes used {vcpu / 3600:.2f} CPU-hours between the first and the last sample")
        m0, m1 = samples[0]["d"].get("vllm_metrics") or {}, samples[-1]["d"].get("vllm_metrics") or {}
        key = next((k for k in m1 if k.startswith("vllm:prompt_tokens_total")), None)
        if key and key in m0 and ctx.full:
            delta = m1[key] - m0[key]
            ok = delta >= 0.95 * ctx.tok_total
            (rep.pass_ if ok else rep.fail)("vllm-tokens", f"the model server's OWN counter processed {delta:.0f} prompt tokens between the first and the last sample; the log accounts for {ctx.tok_total} "
                                            f"(the rest: calibration ceremony, live evaluation, canaries)" + ("" if ok else " -- FEWER than logged"))
        elif key and key in m0:
            rep.info("vllm-tokens", f"the model server's own counter processed {m1[key] - m0[key]:.0f} prompt tokens; the log accounts for {ctx.tok_total}")
        iats = []
        for an in anchors:
            f = run / an["d"]["file"]
            if f.is_file():
                iats.append(json.loads(b64url(f.read_text().strip().split(".")[1]))["iat"])
        ends = [r["d"] for r in ctx.by_type.get("job_end", []) if not r["d"]["job"].startswith("replay/")]
        job_s = sum(e["seconds"] for e in ends)
        if ctx.full and len(iats) >= 2:
            span = iats[-1] - iats[0]
            tps = ctx.tok_total / max(job_s, 1e-9)
            msgs = []
            if job_s > span + 120:
                msgs.append(f"scorer jobs claim {job_s / 3600:.2f} h but the attestation tokens span only {span / 3600:.2f} h")
            if not (5.0 <= tps <= 400.0):
                msgs.append(f"{tps:.0f} prompt tokens per second is outside what 4 CPU cores of this class can do (5-400)")
            if ctx.dur_sum > 3.3 * job_s + 60:
                msgs.append(f"the summed request durations ({ctx.dur_sum / 3600:.2f} h) exceed what 3 parallel requests allow in {job_s / 3600:.2f} h of scoring")
            if vcpu is not None and vcpu < 0.2 * job_s:
                msgs.append(f"the model server used only {vcpu / 3600:.2f} CPU-hours while the log claims {job_s / 3600:.2f} h of scoring")
            (rep.fail if msgs else rep.pass_)("plausibility", "; ".join(msgs) if msgs else f"{ctx.tok_total} logged prompt tokens in {job_s / 3600:.2f} h of scorer time = {tps:.0f} tokens/s, inside the "
                                              f"{span / 3600:.2f} h Microsoft-timed span; request durations add up to {ctx.dur_sum / 3600:.2f} h for 3 parallel requests")
    can = [r["d"]["results"] for r in ctx.by_type.get("canary", [])]
    if len(can) >= 2:
        ref = [(x["span_sum"], x["logprobs"]) for x in can[0]]
        same = all([(x["span_sum"], x["logprobs"]) for x in c] == ref for c in can[1:])
        (rep.pass_ if same else (rep.fail if ctx.full else rep.warn))("canary", f"the {len(can)} canary evaluations (the same 6 prompts at {len(can)} points of the run) are bit-identical" if same
                                                                       else "canary results differ between points of the run: the model, the server or its numerics changed")
    elif ctx.full:
        rep.fail("canary", "fewer than 2 canary evaluations")
    check_replay(ctx)
    jf = run / "evidence" / "journal_vllm.log.gz"
    if jf.exists():
        txt = (gz_bytes(jf) or b"").decode("utf-8", "replace")
        posts = len(re.findall(r'"POST /v1/completions HTTP/1.1" 200', txt))
        logged = len(ctx.by_type.get("req", [])) + len(ctx.by_type.get("canary", [])) * 6
        if "[unavailable" in txt[:200] or "vllm" not in txt.lower():
            rep.skip("journal", "the journal holds no vLLM lines (it could not be read on the machine that produced this bundle)")
        else:
            (rep.pass_ if posts >= logged else rep.fail)("journal", f"the model server's own journal shows {posts} successful completions requests; the audit log accounts for {logged} of them"
                                                       + ("" if posts >= logged else " (the server saw fewer requests than were logged!)"))
    elif ctx.full:
        rep.fail("journal", "no journal of the model server in a full run")
    tot = ctx.first("totals")
    if tot:
        d = tot["d"]
        jobs = [r["d"]["seconds"] for r in ctx.by_type.get("job_end", [])]
        rep.info("totals", f"{d['requests']} requests, {d['queries']} query records, {d['anchors']} anchors, {d['samples']} samples; scorer jobs took {sum(jobs) / 3600:.2f} h; driver wall time {d['wall_seconds'] / 3600:.2f} h")


def check_sudo_trail(ctx: Ctx):
    """Every attestation token of the chain must have been requested on THIS machine: the system's own sudo log (journald, not written by the driver)
    shows each `AttestationClient ... -n <nonce>` call. A token fetched on another VM for a chain hash would have no entry here."""
    rep = ctx.rep
    f = ctx.run / "evidence" / "ssh_logins_and_sudo.log"
    if not f.exists():
        (rep.fail if ctx.full else rep.skip)("sudo-trail", "no sudo trail in this bundle")
        return
    txt = f.read_text(errors="replace")
    if "COMMAND=" not in txt:
        (rep.fail if ctx.full else rep.skip)("sudo-trail", "the sudo trail could not be read on the machine that produced this bundle")
        return
    seen = set(re.findall(r"AttestationClient\s+-a\s+\S+\s+-n\s+([0-9a-f]{64})\s+-o\s+token", txt))
    ev = next((r for r in ctx.recs if r["type"] == "phase_start" and r["d"].get("phase") == "evidence"), None)
    anchors = [r for r in ctx.by_type.get("anchor", []) if ev is None or r["seq"] < ev["seq"]]
    missing = [a["d"]["file"] for a in anchors if a["d"]["nonce"] not in seen]
    chain_nonces = {r["d"]["nonce"] for r in ctx.by_type.get("anchor", [])} | {r["hash"] for r in ctx.by_type.get("anchor_request", [])}
    foreign = sorted(seen - chain_nonces)
    if not anchors:
        rep.skip("sudo-trail", "no attestation anchors to cross-check")
    elif missing:
        rep.fail("sudo-trail", f"{len(missing)} of {len(anchors)} tokens (e.g. {missing[0]}) have no AttestationClient call in this machine's sudo log: they may come from another machine")
    else:
        rep.pass_("sudo-trail", f"all {len(anchors)} tokens before the evidence phase appear in this machine's own sudo log (nonce = chain hash)")
    if foreign:
        rep.warn("sudo-trail", f"the sudo log shows {len(foreign)} attestation requests whose nonce is not a hash of this chain")


def check_live(ctx: Ctx):
    rep, run, repo = ctx.rep, ctx.run, ctx.repo
    ev, ce = ctx.first("live_eval"), ctx.first("ceremony")
    if not ev:
        (rep.fail if ctx.full else rep.skip)("live", "no live evaluation in this log")
        return
    d = ev["d"]
    ok = (d["n_requests"] == 200 or ctx.smoke) and d["n_errors"] == 0 and set(d["verdicts"]) == {"GREEN"} and d["decision_agreement"] == 1.0
    (rep.pass_ if ok else rep.fail)("live", f"{d['n_requests']} live requests, {d['n_errors']} errors, verdicts {d['verdicts']}, decisions equal the offline pipeline: {d['decision_agreement']}, max table difference {d['table_max_abs_diff']} units of 1e-6")
    if ce:
        c = ce["d"]
        rep.info("live", f"ceremony {c['seconds']:.0f} s, binding path {c['binding_path']}, cfg {str(c['cfg'])[:16]}..., table root {str(c['root'])[:16]}...")
        (rep.pass_ if c["binding_path"] == "hardware-user-data" else rep.fail)("live", f"the service's binding is in the hardware-signed user-data ({c['binding_path']})")
        if repo and (repo / "tools" / "verify" / "registry.json").exists():
            reg = json.loads((repo / "tools" / "verify" / "registry.json").read_text())
            pinned = {e["cfg"] for e in reg.get("entries", [])}
            (rep.pass_ if c["cfg"] in pinned else rep.fail)("live", "the attested configuration digest is exactly one of those pinned in tools/verify/registry.json" if c["cfg"] in pinned
                                                            else "the attested configuration digest is NOT pinned in tools/verify/registry.json")
        att = run / "live" / "attestation.json"
        mm = ctx.first("model_manifest")
        if att.exists() and mm:
            cfg = json.loads(att.read_text())["evidence"]["config"]
            w = cfg["model"]["weights_sha256"]
            (rep.pass_ if w == mm["d"].get("weights_sha256") else rep.fail)("live", "the service's attested model weights hash equals the weights hash measured by this run" if w == mm["d"].get("weights_sha256")
                                                                         else "the attested weights hash differs from the measured one")
            cm = ctx.first("code_manifest")
            if cm and cm["d"]["git"].get("tree_webapp"):
                same = cfg["code"]["git_tree"] == cm["d"]["git"]["tree_webapp"]
                (rep.pass_ if same else rep.fail)("live", "the service's attested code tree (src/webapp) is the tree of the commit this run started from" if same else "the service's attested code tree differs from the commit's src/webapp tree")
    pr = run / "live" / "outputs" / "proofs.tar.gz"
    if pr.exists():
        with tarfile.open(fileobj=io.BytesIO(gzip.decompress(pr.read_bytes()))) as t:
            names = sorted(t.getnames())
            rep.info("live", f"proofs.tar.gz holds {len(names)} proof files")
            n = ctx.args.verify_proofs
            node = shutil.which("node")
            vf = repo / "tools" / "verify" / "dist" / "ccr-verify.mjs" if repo else None
            if n and node and vf and vf.exists():
                tmp = Path(tempfile.mkdtemp())
                jw = tmp / "jwks.json"
                bj = run / "anchors" / "jwks.json"
                jw.write_text(bj.read_text() if bj.exists() else '{"keys": []}')
                greens = 0
                sample = names[::max(1, len(names) // n)][:n]
                for nm in sample:
                    (tmp / "p.json").write_bytes(t.extractfile(nm).read())
                    r = subprocess.run([node, str(vf), str(tmp / "p.json"), "--jwks", str(jw), "--registry", str(repo / "tools" / "verify" / "registry.json")], capture_output=True, text=True)
                    greens += "result: GREEN" in r.stdout
                shutil.rmtree(tmp, ignore_errors=True)
                (rep.pass_ if greens == len(sample) else rep.fail)("live", f"{greens}/{len(sample)} sampled live proofs verify GREEN with the standalone verifier of the repository (tools/verify)")
            elif n:
                rep.info("live", "node or tools/verify/dist not available: live proofs were not re-verified")


def rederive(ctx: Ctx):
    """Run the released analysis again on this bundle's score files and compare with the bundle's results.json (own comparison, no code of the repo)."""
    rep, run, repo = ctx.rep, ctx.run, ctx.repo
    an = repo / "analysis" / "scripts" / "ccr_analyze_banks.py"
    out = Path(tempfile.mkdtemp())
    cmd = [sys.executable, str(an), "--scores", str(run / "scores" / "banks"), "--meta", str(repo / "data" / "clinc150" / "banks" / "meta.json"), "--gate", str(run / "analysis" / "gate_banks.json"),
           "--gate-k50", str(run / "analysis" / "gate_k50.json"), "--logs", str(run / "logs"), "--out", str(out / "out"), "--paper", str(out / "paper"), "--boot", "1000"]
    if (run / "live" / "outputs" / "live.json").exists():
        cmd += ["--live", str(run / "live" / "outputs" / "live.json")]
    r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "SOURCE_DATE_EPOCH": "0"})
    if r.returncode != 0:
        rep.fail("rederive", f"the analysis did not run: {r.stderr[-300:]}")
        return

    def leaves(a, b, path=""):
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b)):
                if k in a and k in b:
                    yield from leaves(a[k], b[k], f"{path}/{k}")
                else:
                    yield (f"{path}/{k}", a.get(k, "<missing>"), b.get(k, "<missing>"))
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                yield (path, f"len {len(a)}", f"len {len(b)}")
            else:
                for i, (u, v) in enumerate(zip(a, b)):
                    yield from leaves(u, v, f"{path}[{i}]")
        elif isinstance(a, float) or isinstance(b, float):
            try:
                if not (math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9) or (math.isnan(float(a)) and math.isnan(float(b)))):
                    yield (path, a, b)
            except (TypeError, ValueError):
                yield (path, a, b)
        elif a != b:
            yield (path, a, b)
    d = list(leaves(json.loads((out / "out" / "results.json").read_text()), json.loads((run / "analysis" / "out" / "results.json").read_text())))
    (rep.pass_ if not d else rep.fail)("rederive", "the released analysis, run again here on the score files, reproduces every value of results.json (relative tolerance 1e-9)" if not d else f"{len(d)} values of results.json differ: {d[:3]}")
    a, b = out / "paper" / "generated" / "ccr_macros.tex", run / "analysis" / "paper_out" / "generated" / "ccr_macros.tex"
    if a.exists() and b.exists():
        (rep.pass_ if a.read_text() == b.read_text() else rep.warn)("rederive", "the LaTeX macros (every number of the paper) are identical" if a.read_text() == b.read_text() else "the LaTeX macros differ (see diff)")
    shutil.rmtree(out, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("run", type=Path)
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    ap.add_argument("--data", type=Path, default=None)
    ap.add_argument("--jwks", default=None, help="a key set of the issuer that you obtained yourself")
    ap.add_argument("--online", action="store_true", help="fetch the issuer's current key set from its /certs endpoint")
    ap.add_argument("--rederive", action="store_true")
    ap.add_argument("--verify-proofs", type=int, default=3, help="re-verify N of the live proofs with the standalone Node verifier (0 = none)")
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args()
    run = a.run.resolve()
    rep = Report()
    ctx = Ctx(run, a.repo.resolve(), a, rep)
    data = a.data or (a.repo / "data" / "clinc150")
    ctx.data = data if (data / "banks" / "meta.json").exists() else None
    load_chain(ctx)

    def safe(name, fn):
        try:
            fn(ctx)
        except Exception as e:  # noqa: BLE001  a check that cannot run is a failed check, never a silent pass
            rep.fail(name, f"the check crashed: {type(e).__name__}: {e}")

    if ctx.recs:
        for name, fn in (("clock", check_clock), ("files", check_files), ("records", check_required), ("identity", check_identity), ("anchors", check_anchors),
                         ("requests", check_requests), ("decisions", check_decisions), ("corroboration", check_corroboration), ("sudo-trail", check_sudo_trail), ("live", check_live)):
            safe(name, fn)
        if a.rederive:
            safe("rederive", rederive)
    print(rep.text())
    n = {k: sum(1 for r in rep.rows if r[0] == k) for k in ("PASS", "FAIL", "WARN", "INFO", "SKIP")}
    print(f"\n{n['PASS']} passed, {n['FAIL']} failed, {n['WARN']} warnings, {n['SKIP']} skipped")
    skipped = rep.skipped_load_bearing if ctx.full else []
    if rep.failed or not ctx.recs:
        verdict, code = "VERIFICATION FAILED", 1
    elif not ctx.full:
        verdict, code = "CONSISTENT (smoke or dry run: the log is internally consistent; it is not evidence of an experiment)", 0
    elif skipped:
        verdict, code = f"INCOMPLETE (not checked: {', '.join(skipped)})", 2
    else:
        verdict, code = "VERIFIED", 0
    print(verdict)
    if a.json:
        a.json.write_text(json.dumps({"rows": rep.rows, "counts": n, "verdict": verdict}, indent=1) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
