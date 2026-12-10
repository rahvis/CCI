#!/usr/bin/env python3
"""Audited execution of the complete CCR experiment on the confidential VM (CPU only, Gemma-3-1B-it on the local vLLM server).

    ccr_audited_run.py --repo ~/ccr/CCI --out ~/ccr/audit_runs/<id> [--resume] [--phases a,b,...] [--smoke N]

One process runs every phase in order and writes ONE hash-chained log (ccr.audit) of everything it does: environment, code and data hashes,
every request sent to Gemma with the returned log-probabilities, every score record, resource samples, gate verdicts, the freeze, the analysis,
the live evaluation, and Microsoft-signed attestation tokens (ccr.anchor) that pin the chain head to the hardware and to a trusted clock.
Phases (a restart with --resume continues where the chain stops):

  init       environment, code, data, model and server manifests; genesis anchor; canary prompts
  selftest   the unit tests of the analysis code, run on the VM
  k50_gate   first design (K = 50): dev_eval (first 140 queries, Deviation 1) + dev_cal, gate G1 (expected: FAIL -> Plan B)
  banks_dev  dev slices of the banks banking and travel, gate G1' (expected: PASS)
  freeze     hash of plan + code + spec + data manifests, anchored BEFORE any test query is scored
  banks_main the ten domain banks (test queries, calibration, selection-attack pools)
  replay     seeded sample of finished queries scored again (determinism, no fabrication)
  live       calibration ceremony of the service (restart) + live evaluation E6 (200 requests, standalone verifier)
  analysis   ccr_analyze_banks.py + per-query decision trace
  evidence   journals, ssh/sudo trail, kernel lines for the window (sanitised at source)
  close      bundle checksums, totals, final anchor

Statistical code, design and data are those of the first execution (2026-12-08); only logging was added. See docs/AUDIT.md.
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import uuid
from pathlib import Path
from typing import Dict, List, Optional

ANALYSIS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ANALYSIS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ccr import anchor as anchor_mod  # noqa: E402
from ccr import sysinfo  # noqa: E402
from ccr.audit import SCHEMA, AuditLog, sha256_hex, utc_now, verify_dir  # noqa: E402
from ccr.sanitize import Redactor  # noqa: E402
import ccr_scorer  # noqa: E402

PHASES = ["init", "selftest", "k50_gate", "banks_dev", "freeze", "banks_main", "replay", "live", "analysis", "evidence", "close"]
DEV_BANKS = ["banking", "travel"]
POOL_BANKS = ["travel", "banking", "credit_cards"]                      # order of the first execution: pool banks first
OTHER_BANKS = ["home", "auto_and_commute", "kitchen_and_dining", "meta", "small_talk", "utility", "work"]
POOL_TASKS = ["cal_val", "test_in", "test_oos_native", "test_oos_unknown", "pool_train"]
PLAIN_TASKS = ["cal_val", "test_in", "test_oos_native", "test_oos_unknown"]
K50_EVAL_LIMIT = 140                                                    # Deviation 1 of the pre-registration addendum
CANARY = [("book flight", "book a flight to boston"), ("book hotel", "book a flight to boston"), ("general request", "book a flight to boston"),
          ("book flight", "what is the weather like in paris"), ("lost luggage", "my suitcase never arrived"), ("general request", "my suitcase never arrived")]


def tilde(s: str) -> str:
    return s.replace(str(Path.home()), "~")


class Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)
        return len(s)

    def flush(self):
        for st in self.streams:
            st.flush()


class Run:
    def __init__(self, a):
        self.a = a
        self.repo = Path(a.repo).resolve()
        self.out = Path(a.out).resolve()
        self.data = self.repo / "data" / "clinc150"
        self.t_start = time.monotonic()
        existing = (self.out / "chain").exists() and any((self.out / "chain").iterdir())
        if existing and not a.resume:
            raise SystemExit(f"{self.out} already has a log: use --resume to continue it, or choose another --out")
        self.out.mkdir(parents=True, exist_ok=True)
        self.run_id = (json.loads((self.out / "RUN_ID.json").read_text())["run_id"] if existing else
                       time.strftime("%Y-%m-%d", time.gmtime()) + "-" + uuid.uuid4().hex[:8])
        (self.out / "RUN_ID.json").write_text(json.dumps({"run_id": self.run_id}) + "\n")
        self.red = Redactor()
        # free text from outside (error messages, command lines, output tails) is scrubbed before it is hashed; prompts, tokens and numbers never are
        self.log = AuditLog(self.out / "chain", self.run_id, scrub=lambda s: self.red.text(tilde(s)))
        self.anchor_lock = threading.Lock()
        self.n_anchors = len([p for p in (self.out / "anchors").glob("*.jwt")]) if (self.out / "anchors").exists() else 0
        self.stop = threading.Event()
        self.threads: List[threading.Thread] = []
        self.vllm_pids: List[int] = []
        self.resumed = existing
        self.completed_phases = set()
        self.completed_jobs = set()
        self.completed_banks = set()
        if existing:
            first = None
            for rec in self._records():
                if rec["type"] == "run_start" and first is None:
                    first = rec["d"]
                if rec["type"] == "phase_end":
                    self.completed_phases.add(rec["d"]["phase"])
                elif rec["type"] == "job_end" and rec["d"].get("complete"):
                    self.completed_jobs.add(rec["d"]["job"])
                elif rec["type"] == "bank_done":
                    self.completed_banks.add(rec["d"]["bank"])
            if first is not None and (bool(first.get("dry_run")) != bool(a.no_attest) or int(first.get("smoke") or 0) != int(a.smoke or 0)):
                raise SystemExit("a run must be resumed with the attestation and smoke settings it was started with "
                                 f"(started with dry_run={first.get('dry_run')}, smoke={first.get('smoke')}): anything else would mix attested and unattested records")
        self.py_an = a.analysis_python or sys.executable

    def _records(self):
        from ccr.audit import iter_records
        return iter_records(self.out / "chain", verify=False)

    # ---- artifacts ------------------------------------------------------------------------------------------------------
    def emit(self, typ: str, **d) -> dict:
        return self.log.event(typ, **d)

    def artifact(self, rel: str, text: str, kind: str, public: bool = False, **extra) -> str:
        """Write a text artifact (sanitised at source unless it is public by design), hash it, log it. Returns the published SHA-256.

        A path ending in .gz is stored as a deterministic gzip; its hash is the hash of the stored bytes (``raw_sha256``: of the text before sanitising)."""
        raw_sha = sha256_hex(text)
        clean = text if public else self.red.text(text)
        data = clean.encode("utf-8")
        if rel.endswith(".gz"):
            buf = io.BytesIO()
            with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as gz:
                gz.write(data)
            data = buf.getvalue()
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        self.emit("artifact", path=rel, kind=kind, bytes=len(data), sha256=sha, raw_sha256=raw_sha, sanitized=not public, **extra)
        return sha

    def file_artifact(self, rel: str, kind: str, **extra) -> str:
        p = self.out / rel
        sha = sysinfo.sha256_file(p)
        self.emit("artifact", path=rel, kind=kind, bytes=p.stat().st_size, sha256=sha, raw_sha256=sha, sanitized=False, **extra)
        return sha

    # ---- anchors --------------------------------------------------------------------------------------------------------
    def anchor(self, label: str, required: bool = False) -> Optional[dict]:
        """Pin the chain head to a Microsoft-signed attestation token. Returns the anchor record (or None when attestation is unavailable)."""
        if self.a.no_attest:
            self.emit("anchor_skipped", label=label, reason="dry run without hardware attestation")
            return None
        with self.anchor_lock:
            err = None
            for attempt in range(4 if required else 3):
                req = self.emit("anchor_request", label=label, covers_seq=self.log.seq, attempt=attempt + 1)
                nonce = req["hash"]
                try:
                    jwt = anchor_mod.request_token(nonce, maa=self.a.maa, binary=self.a.attestation_bin)
                    summary = anchor_mod.claims_summary(jwt)
                    if str(summary.get("iss", "")).rstrip("/") != self.a.maa.rstrip("/"):
                        raise anchor_mod.AnchorError(f"the token was issued by {summary.get('iss')}, not by {self.a.maa}")
                    if summary["nonce"] != nonce:
                        raise anchor_mod.AnchorError(f"the token carries a different nonce ({summary['nonce'][:16]}...)")
                    n = self.n_anchors
                    self.n_anchors += 1
                    rel = f"anchors/{n:04d}.jwt"
                    (self.out / "anchors").mkdir(exist_ok=True)
                    (self.out / rel).write_text(jwt + "\n")
                    return self.emit("anchor", label=label, index=n, file=rel, nonce=nonce, jwt_sha256=sha256_hex(jwt), claims=summary,
                                     request_seq=req["seq"])
                except anchor_mod.AnchorError as e:
                    err = str(e)
                    self.emit("anchor_failed", label=label, attempt=attempt + 1, error=err[:300])
                    time.sleep(15 * (attempt + 1))
            if required:
                raise RuntimeError(f"mandatory anchor '{label}' failed: {err}")
            return None

    def _anchor_loop(self):
        while not self.stop.wait(self.a.anchor_interval):
            try:
                self.anchor("periodic")
            except Exception as e:  # noqa: BLE001
                self.emit("anchor_failed", label="periodic", error=str(e)[:300])

    # ---- samples --------------------------------------------------------------------------------------------------------
    def _refresh_vllm_pids(self):
        found = sysinfo.find_processes([r"^VLLM::", r"vllm serve"])
        self.vllm_pids = sorted(found)
        return found

    def _sample_loop(self):
        while not self.stop.wait(self.a.sample_interval):
            try:
                before = list(self.vllm_pids)
                now = sorted(self._refresh_vllm_pids())
                if before and now != before:
                    self.emit("vllm_pid_change", before=before, after=now)
                s = sysinfo.sample(self.vllm_pids)
                s["vllm_metrics"] = sysinfo.vllm_metrics(self.a.vllm_base)
                s["requests_logged"] = self.log.counts.get("req", 0)
                s["queries_logged"] = self.log.counts.get("qdone", 0)
                self.emit("sample", **s)
            except Exception as e:  # noqa: BLE001
                self.emit("sample_failed", error=str(e)[:300])

    def start_background(self):
        for fn in (self._sample_loop, self._anchor_loop):
            t = threading.Thread(target=fn, daemon=True)
            t.start()
            self.threads.append(t)

    # ---- phases: helpers ------------------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def phase(self, name: str, segment: Optional[str] = None, open_segment: bool = True):
        if open_segment:
            self.log.segment(segment or name)
        start = self.emit("phase_start", phase=name, resumed=self.resumed)
        t0 = time.monotonic()
        yield start
        self.emit("phase_end", phase=name, seconds=round(time.monotonic() - t0, 2))
        self.anchor(f"end:{name}")
        self.completed_phases.add(name)

    def step(self, name: str, argv: List[str], cwd: Path, timeout: float = 3600, env: Optional[dict] = None, ok_rc=(0,)) -> subprocess.CompletedProcess:
        t0 = time.monotonic()
        full_env = dict(os.environ, SOURCE_DATE_EPOCH="0", **(env or {}))       # matplotlib writes no creation time into the figure: re-runs give the same bytes
        r = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=full_env)
        dt = time.monotonic() - t0
        txt = f"$ {tilde(' '.join(argv))}\n--- stdout\n{r.stdout}\n--- stderr\n{r.stderr}\n--- exit {r.returncode}\n"
        rel = f"logs/steps/{name}.log"
        sha = self.artifact(rel, txt, "step_log")
        self.emit("step", name=name, argv=[tilde(x) for x in argv], cwd=tilde(str(cwd)), rc=r.returncode, seconds=round(dt, 2), log=rel, log_sha256=sha,
                  stdout_tail=self.red.text(r.stdout[-1500:]))
        if r.returncode not in ok_rc:
            raise RuntimeError(f"step {name} exited {r.returncode}: {r.stderr[-500:]}")
        return r

    def wait_for_vllm(self, seconds: float = 900.0) -> bool:
        """After a failed request: wait until the model server answers again (it is restarted by systemd after a crash)."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < seconds:
            g = sysinfo.http_get(self.a.vllm_base + "/v1/models", timeout=10)
            if g.get("ok"):
                self.emit("vllm_back", waited_s=round(time.monotonic() - t0, 1))
                return True
            time.sleep(10)
        return False

    @staticmethod
    def infrastructure_error(e: BaseException) -> bool:
        return isinstance(e, (OSError, http.client.HTTPException, urllib.error.URLError)) or (isinstance(e, RuntimeError) and "vLLM request failed" in str(e))

    def score_job(self, job: str, tasks: Path, labels: Path, out: Path, limit: int = 0, logfile: Optional[Path] = None):
        if job in self.completed_jobs:
            return
        out.parent.mkdir(parents=True, exist_ok=True)
        want = min([x for x in (limit, self.a.smoke) if x] or [0])      # a smoke run never scores more than N queries of a job, even where the plan asks for a prefix
        attempts = 0
        while True:
            ccr_scorer.trim_torn_line(str(out))                        # a torn last line is not a query: cut it BEFORE counting what is already scored
            args = ccr_scorer.parse_args(["--queries", str(tasks), "--labels", str(labels), "--out", str(out), "--url", self.a.vllm_url, "--model", self.a.model,
                                          "--stop-file", str(self.out / "STOP")])
            if want:                                                    # "score the first `want` queries": count what an earlier session already wrote
                have = sum(1 for _ in open(out)) if out.exists() else 0
                if have >= want:
                    self.emit("job_skipped", job=job, reason=f"{have} of {want} wanted queries already scored")
                    return
                args.limit = want - have
            log_f = open(logfile, "a") if logfile else None
            old = sys.stdout
            try:
                if log_f:
                    log_f.write(f"[audit] job {job} {utc_now()}\n")
                    sys.stdout = Tee(old, log_f)
                rc = ccr_scorer.run(args, self.log, job=job)
                break
            except Exception as e:  # noqa: BLE001
                attempts += 1
                if not self.infrastructure_error(e) or attempts > self.a.job_retries:
                    raise
                self.emit("job_retry", job=job, attempt=attempts, error=f"{type(e).__name__}: {e}"[:300])
                if not self.wait_for_vllm():
                    raise RuntimeError(f"the model server did not come back within 15 minutes after {job} failed") from e
                self.canary(f"retry:{job}:{attempts}")                 # the same model must answer the same way after a restart
            finally:
                sys.stdout = old
                if log_f:
                    log_f.close()
        if rc != 0:
            raise RuntimeError(f"scorer failed for {job}")
        if (self.out / "STOP").exists():
            raise RuntimeError("STOP file present: the run was asked to pause (remove it and use --resume)")

    def canary(self, label: str):
        """Fixed prompts scored at the start of every phase: the same model must give the same numbers all along; an auditor can repeat them."""
        out = []
        for lab, query in CANARY:
            prompt, start = ccr_scorer.build_prompt("channel", query, lab)
            for attempt in range(4):
                try:
                    status, raw = ccr_scorer.post_raw(self.a.vllm_url, self.a.model, [prompt], 300)
                    break
                except (OSError, http.client.HTTPException) as e:
                    if attempt == 3:
                        raise
                    self.emit("canary_retry", at=label, attempt=attempt + 1, error=f"{type(e).__name__}: {e}"[:200])
                    time.sleep(20 * (attempt + 1))
            lp = json.loads(raw)["choices"][0]["logprobs"]
            s, n = ccr_scorer.span_logprob(lp["tokens"], lp["token_logprobs"], prompt, start)
            out.append({"label": lab, "query": query, "span_sum": s, "span_n": n, "n_tokens": len(lp["tokens"]), "logprobs": lp["token_logprobs"], "resp_sha256": sha256_hex(raw)})
        self.emit("canary", at=label, results=out)
        return out

    def log_file(self, name: str) -> Path:
        p = self.out / "logs" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def refresh_jwks(self, at: str):
        """The issuer's public key set, fetched over TLS from the issuer itself; keys seen at different times are merged (keys are rotated now and then)."""
        if self.a.no_attest:
            return
        try:
            new = json.loads(anchor_mod.fetch_jwks(self.a.maa))
        except Exception as e:  # noqa: BLE001
            self.emit("jwks_failed", at=at, error=str(e)[:200])
            return
        f = self.out / "anchors" / "jwks.json"
        (self.out / "anchors").mkdir(exist_ok=True)
        keys = {k["kid"]: k for k in (json.loads(f.read_text()).get("keys", []) if f.exists() else [])}
        keys.update({k["kid"]: k for k in new.get("keys", [])})
        f.write_text(json.dumps({"keys": [keys[k] for k in sorted(keys)]}, sort_keys=True, indent=1) + "\n")
        self.file_artifact("anchors/jwks.json", "jwks", issuer=self.a.maa, at=at, kids=sorted(keys))

    def seal(self, *rels: str):
        """Hash finished files that the analysis or a reader depends on (logs, replay files) into the chain."""
        for rel in rels:
            if (self.out / rel).is_file():
                self.file_artifact(rel, "sealed")

    # ---- phase: init ----------------------------------------------------------------------------------------------------
    def phase_init(self):
        self.log.segment("00-init")
        self.emit("run_start" if self.log.counts.get("run_start", 0) == 0 else "init_restart", run_id=self.run_id, schema=SCHEMA, driver_sha256=sysinfo.sha256_file(__file__), argv=[tilde(x) for x in sys.argv], out=tilde(str(self.out)),
                  smoke=self.a.smoke or 0, dry_run=bool(self.a.no_attest), phases_planned=self.a.phases, python=sys.version.split()[0], resumed=self.resumed)
        with self.phase("init", open_segment=False):
            # machine and software
            m = sysinfo.machine()
            self.emit("machine", **m)
            self.emit("gpu_evidence", **sysinfo.gpu_evidence())
            self.artifact("env/lscpu.txt", sysinfo.run(["lscpu"]), "env")
            self.artifact("env/os_release.txt", sysinfo.read_text("/etc/os-release") + sysinfo.run(["uname", "-a"]), "env")
            self.artifact("env/memory_encryption_dmesg.txt", sysinfo.memory_encryption_lines(), "env")
            self.artifact("env/tpm_nv_indices.txt", sysinfo.run(["tpm2_nvreadpublic"], sudo=True), "env")
            self.artifact("env/systemd_units.txt", "".join(f"##### systemctl cat {u}\n{sysinfo.run(['systemctl', 'cat', u])}\n" for u in ("vllm", "cci-webapp", "cci-tls-proxy")), "env")
            self.artifact("env/dpkg_installed_packages.txt", sysinfo.run(["dpkg-query", "-W", "-f", "${Package} ${Version}\\n"]), "env")
            self.artifact("env/pip_freeze_analysis_venv.txt", sysinfo.pip_freeze(self.py_an), "env")
            if self.a.vllm_python:
                self.artifact("env/pip_freeze_vllm_venv.txt", sysinfo.pip_freeze(self.a.vllm_python), "env")
            self.artifact("env/versions.txt", f"node {sysinfo.run(['node', '--version']).strip()}\ngit {sysinfo.run(['git', '--version']).strip()}\n"
                          f"attestation_client_sha256 {sysinfo.sha256_file(self.a.attestation_bin) if os.path.exists(self.a.attestation_bin) else 'absent'}\n", "env")
            # code
            gi = sysinfo.git_info(self.repo)
            if gi["dirty"] and not self.a.allow_dirty:
                raise SystemExit(f"the checkout is not clean ({gi['status_lines'][:5]}): refusing to run an audited experiment on modified code")
            self.artifact("env/git_ls_files_stage.txt", sysinfo.run(["git", "-C", str(self.repo), "ls-files", "-s"]), "code", public=True)
            code_files = []
            for pat in ("analysis/ccr/*.py", "analysis/scripts/*", "analysis/tests/*.py", "analysis/PREREGISTRATION*.md", "analysis/pyproject.toml",
                        "tools/verify/registry.json", "tools/verify/dist/*", "src/webapp/lib/ccr/spec.json", "src/webapp/lib/ccr/intents.json"):
                code_files += [p for p in self.repo.glob(pat) if p.is_file()]
            self.emit("code_manifest", git=gi, files=sysinfo.file_hashes(self.repo, code_files))
            # data
            chk = sysinfo.sha256sums_check(self.data)
            self.emit("data_manifest", check=chk, meta_sha256=sysinfo.sha256_file(self.data / "banks" / "meta.json"),
                      k50_meta_sha256=sysinfo.sha256_file(self.data / "k50_gate" / "meta.json"))
            if not chk["ok"]:
                raise SystemExit(f"data files differ from SHA256SUMS: {chk['mismatches'][:5]}")
            # model and server
            mm = sysinfo.model_manifest(self.a.model_dir)
            self.emit("model_manifest", **mm)
            found = self._refresh_vllm_pids()
            unit = sysinfo.systemd_show("vllm")
            envs = {str(p): sysinfo.process_env_whitelist(p) for p in found}
            since = unit.get("ActiveEnterTimestamp", "")
            init_lines = ""
            if since:
                j = sysinfo.journal("vllm", since)
                init_lines = "".join(l + "\n" for l in j.splitlines() if re.search(r"Initializing|device|dtype|model=|enforce_eager|max_seq_len|VLLM_CPU|cpu|version|quantization", l, re.I))[:20000]
            self.artifact("env/vllm_engine_init_lines.txt", init_lines, "env")
            self.emit("server_manifest", systemd=unit, processes=found, process_env=envs, version=sysinfo.http_get(self.a.vllm_base + "/version"),
                      models=sysinfo.http_get(self.a.vllm_base + "/v1/models"), metrics_available=bool(sysinfo.vllm_metrics(self.a.vllm_base)))
            self.emit("sample", **{**sysinfo.sample(self.vllm_pids), "vllm_metrics": sysinfo.vllm_metrics(self.a.vllm_base), "requests_logged": 0, "queries_logged": 0})
            self.anchor("genesis", required=not self.a.no_attest)
            self.refresh_jwks("init")
            self.canary("init")

    def phase_selftest(self):
        with self.phase("selftest", "05-selftest"):
            r = self.step("pytest_analysis", [self.py_an, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ANALYSIS / "tests")], ANALYSIS, timeout=1800, ok_rc=(0, 1, 5))
            tail = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
            self.emit("selftest", rc=r.returncode, summary=tail)
            if r.returncode != 0 and not self.a.smoke:
                raise RuntimeError(f"unit tests failed on the VM: {tail}")

    # ---- phases: scoring ------------------------------------------------------------------------------------------------
    def phase_k50_gate(self):
        with self.phase("k50_gate", "10-k50_gate"):
            self.canary("k50_gate:start")
            d = self.data / "k50_gate"
            lab = d / "scoring_labels.json"
            lg = self.log_file("vm_k50_dev.log")
            sc = self.out / "scores" / "k50"
            self.score_job("k50/dev_eval", d / "tasks" / "dev_eval.jsonl", lab, sc / "dev_eval.jsonl", limit=K50_EVAL_LIMIT, logfile=lg)
            self.score_job("k50/dev_cal", d / "tasks" / "dev_cal.jsonl", lab, sc / "dev_cal.jsonl", logfile=lg)
            self.seal("logs/vm_k50_dev.log")
            self.gate("G1_k50", [self.py_an, str(ANALYSIS / "scripts" / "ccr_gate.py"), str(sc), str(self.out / "analysis" / "gate_k50.json")],
                      self.out / "analysis" / "gate_k50.json", expected=False)

    def gate(self, name: str, argv: List[str], out_json: Path, expected: bool):
        (self.out / "analysis").mkdir(exist_ok=True)
        if self.a.smoke:
            self.emit("gate", name=name, skipped="smoke run (partial score files)")
            return
        r = self.step(f"gate_{name}", argv, ANALYSIS / "scripts", ok_rc=(0, 1))
        verdict = json.loads(out_json.read_text())
        sha = self.file_artifact(f"analysis/{out_json.name}", "gate_verdict")
        self.emit("gate", name=name, passed=bool(verdict["passed"]), chosen_variant=verdict.get("chosen_variant"), expected_passed=expected,
                  as_expected=bool(verdict["passed"]) == expected, verdict_sha256=sha, rc=r.returncode)

    def phase_banks_dev(self):
        with self.phase("banks_dev", "20-banks_dev"):
            self.canary("banks_dev:start")
            lg = self.log_file("vm_banks_main.log")
            for b in DEV_BANKS:
                bd = self.data / "banks" / b
                for t in ("dev_cal", "dev_eval", "dev_oos"):
                    self.score_job(f"banks/{b}/{t}", bd / "tasks" / f"{t}.jsonl", bd / "scoring_labels.json", self.out / "scores" / "banks" / b / f"{t}.jsonl", logfile=lg)
            self.gate("G1_banks", [self.py_an, str(ANALYSIS / "scripts" / "ccr_gate_banks.py"), str(self.out / "scores" / "banks"),
                                   str(self.out / "analysis" / "gate_banks.json"), *DEV_BANKS], self.out / "analysis" / "gate_banks.json", expected=True)

    def phase_freeze(self):
        with self.phase("freeze", "30-freeze"):
            r = self.step("freeze", [self.py_an, str(ANALYSIS / "scripts" / "ccr_freeze.py"), str(self.out / "logs" / "plan_bundle.sha256")], ANALYSIS / "scripts")
            digest = r.stdout.split()[0] if r.stdout.strip() else ""
            self.file_artifact("logs/plan_bundle.sha256", "freeze")
            self.emit("freeze", bundle_digest=digest, note="plan + analysis code + spec + data manifests hashed; the test queries are scored only after this record and its anchor")
            self.anchor("freeze", required=not self.a.no_attest)

    def phase_banks_main(self):
        with self.phase("banks_main", "40-banks"):
            lg = self.log_file("vm_banks_main.log")
            plan = [(b, POOL_TASKS) for b in POOL_BANKS] + [(b, PLAIN_TASKS) for b in OTHER_BANKS]
            for i, (b, tasks) in enumerate(plan):
                if b in self.completed_banks:
                    continue
                self.log.segment(f"40-bank_{b}")
                if i in (0, len(plan) // 2):
                    self.canary(f"bank:{b}:start")
                bd = self.data / "banks" / b
                for t in tasks:
                    self.score_job(f"banks/{b}/{t}", bd / "tasks" / f"{t}.jsonl", bd / "scoring_labels.json", self.out / "scores" / "banks" / b / f"{t}.jsonl", logfile=lg)
                self.emit("bank_done", bank=b, tasks=tasks)
                self.completed_banks.add(b)
                self.anchor(f"bank:{b}")
            self.canary("banks_main:end")
            self.seal("logs/vm_banks_main.log")

    # ---- phase: replay --------------------------------------------------------------------------------------------------
    @staticmethod
    def replay_pick(seed: str, bank: str, task: str, ids: List[str], k: int) -> List[str]:
        """The k ids with the smallest SHA-256(seed|bank|task|id): a rule anyone can recompute from the seed and the (logged) score files."""
        return sorted(ids, key=lambda i: sha256_hex(f"{seed}|{bank}|{task}|{i}"))[:k]

    def phase_replay(self):
        with self.phase("replay", "45-replay") as start:
            seed = start["hash"][:16]                                   # the hash of this phase's start record: unknown before the scoring was finished
            banks = sorted((self.out / "scores" / "banks").iterdir())
            per_task = {"test_in": 4, "test_oos_native": 1, "test_oos_unknown": 1, "cal_val": 3}
            picks = []
            for bd in banks:
                for t, k in per_task.items():
                    f = bd / f"{t}.jsonl"
                    if f.exists():
                        ids = [json.loads(l)["id"] for l in f.read_text().splitlines() if l.strip()]
                        picks += [(bd.name, t, i) for i in self.replay_pick(seed, bd.name, t, ids, k)]
            self.emit("replay_plan", rule="per (bank, task) the k ids with the smallest sha256(seed|bank|task|id); k per task given in per_task", seed=seed,
                      per_task=per_task, n=len(picks), picks=[{"bank": b, "task": t, "id": i} for b, t, i in picks])
            rep, cmp_rows = self.out / "replay", []
            rep.mkdir(exist_ok=True)
            for bank in sorted({b for b, _, _ in picks}):
                for t in per_task:
                    sel = {i for b, tt, i in picks if b == bank and tt == t}
                    if not sel:
                        continue
                    src = self.data / "banks" / bank / "tasks" / f"{t}.jsonl"
                    rows = [json.loads(l) for l in src.read_text().splitlines() if l.strip()]
                    tf = rep / f"{bank}__{t}.tasks.jsonl"
                    tf.write_text("".join(json.dumps(r) + "\n" for r in rows if r["id"] in sel))
                    outf = rep / f"{bank}__{t}.jsonl"
                    self.score_job(f"replay/{bank}/{t}", tf, self.data / "banks" / bank / "scoring_labels.json", outf, logfile=self.log_file("vm_replay.log"))
                    old = {json.loads(l)["id"]: json.loads(l) for l in (self.out / "scores" / "banks" / bank / f"{t}.jsonl").read_text().splitlines() if l.strip()}
                    for l in outf.read_text().splitlines():
                        n = json.loads(l)
                        o = old[n["id"]]
                        same = n["s"] == o["s"] and n["n"] == o["n"] and n["cands"] == o["cands"]
                        diff = max((abs(x - y) for x, y in zip(n["s"], o["s"])), default=0.0)
                        cmp_rows.append({"bank": bank, "task": t, "id": n["id"], "identical": same, "max_abs_diff": diff, "n_prompts": len(n["s"])})
            worst = max((r["max_abs_diff"] for r in cmp_rows), default=0.0)
            self.emit("replay", queries=len(cmp_rows), prompts=sum(r["n_prompts"] for r in cmp_rows), identical=sum(r["identical"] for r in cmp_rows),
                      max_abs_diff=worst, rows=cmp_rows)
            self.seal("logs/vm_replay.log", *(p.relative_to(self.out).as_posix() for p in sorted(rep.glob("*.jsonl"))))

    # ---- phase: live ----------------------------------------------------------------------------------------------------
    def phase_live(self):
        with self.phase("live", "46-live"):
            if self.a.smoke and not self.a.with_live:
                self.emit("live_skipped", reason="smoke run")
                return
            live = self.out / "live"
            live.mkdir(exist_ok=True)
            before = get_json(self.a.service_base + "/api/attestation")
            self.emit("service_before", phase=(before or {}).get("phase"), ok=before is not None)
            t0 = time.monotonic()
            rs = sysinfo.run(["systemctl", "restart", "cci-webapp"], sudo=True)
            self.emit("service_restart", output=self.red.text(rs[:300]))
            ready = False
            while time.monotonic() - t0 < 2400:
                time.sleep(10)
                att = get_json(self.a.service_base + "/api/attestation")
                if att and att.get("phase") == "ready":
                    ready = True
                    break
                if att and att.get("phase") == "error":
                    raise RuntimeError(f"service reported an error: {att}")
            if not ready:
                raise RuntimeError("the service did not finish its calibration ceremony within 40 minutes")
            cal_s = time.monotonic() - t0
            full = urllib_get(self.a.service_base + "/api/attestation")
            table = urllib_get(self.a.service_base + "/api/calibration")
            (live / "attestation.json").write_bytes(full)
            (live / "calibration_table.json").write_bytes(table)
            self.file_artifact("live/attestation.json", "service_evidence")
            self.file_artifact("live/calibration_table.json", "service_table")
            ev = json.loads(full)["evidence"]
            self.emit("ceremony", seconds=round(cal_s, 2), binding_path=ev.get("binding_path"), cfg=ev.get("cfg"), root=ev.get("root"), binding=ev.get("binding"),
                      table_sha256=sha256_hex(table), verified=json.loads(full).get("verified"))
            (live / "deploy.json").write_text(json.dumps({"commit": sysinfo.git_info(self.repo)["commit"], "binding_path": ev.get("binding_path"), "cfg": ev.get("cfg"),
                                                          "root": ev.get("root"), "calibration_seconds": cal_s}) + "\n")
            self.file_artifact("live/deploy.json", "live_eval")
            self.anchor("after_ceremony")
            tb = self.data / "banks" / "travel"
            outd = live / "outputs"
            n_in, n_nat, n_unk = (int(x) for x in self.a.live_requests.split(","))
            live_scores = Path(self.a.live_scores).resolve() if self.a.live_scores else self.out / "scores" / "banks" / "travel"
            argv = [self.py_an, str(ANALYSIS / "scripts" / "ccr_live_eval.py"), "--base", self.a.live_base, "--cert", self.a.live_cert,
                    "--scores", str(live_scores), "--data", str(tb), "--out", str(outd), "--n-in", str(n_in), "--n-nat", str(n_nat), "--n-unk", str(n_unk),
                    "--verifier", str(self.repo / "tools" / "verify" / "dist" / "ccr-verify.mjs"), "--registry", str(self.repo / "tools" / "verify" / "registry.json"),
                    "--deploy-json", str(live / "deploy.json")]
            self.step("live_eval_E6", argv, ANALYSIS / "scripts", timeout=4 * 3600)
            # the 200 proof files go into one deterministic archive; raw.jsonl / responses.jsonl / live.json stay as they are
            proofs = outd / "proofs"
            if proofs.exists():
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w") as tar:
                    for p in sorted(proofs.iterdir()):
                        data = p.read_bytes()
                        ti = tarfile.TarInfo(name="proofs/" + p.name)
                        ti.size, ti.mtime, ti.mode = len(data), 0, 0o644
                        tar.addfile(ti, io.BytesIO(data))
                with open(outd / "proofs.tar.gz", "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
                    gz.write(buf.getvalue())
                for p in sorted(proofs.iterdir()):
                    p.unlink()
                proofs.rmdir()
            for n in ("raw.jsonl", "responses.jsonl", "live.json", "proofs.tar.gz"):
                if (outd / n).exists():
                    self.file_artifact(f"live/outputs/{n}", "live_eval")
            lj = json.loads((outd / "live.json").read_text())
            self.emit("live_eval", n_requests=lj["n_requests"], n_errors=lj["n_errors"], verdicts=lj["verdicts"], decision_agreement=lj["decision_agreement"],
                      table_max_abs_diff=lj["table_max_abs_diff"], cfg=lj["cfg"], root=lj["root"])
            after = urllib_get(self.a.service_base + "/api/attestation")
            self.emit("service_after", phase=json.loads(after).get("phase"), cfg=json.loads(after)["evidence"]["cfg"], root=json.loads(after)["evidence"]["root"])

    # ---- phase: analysis ------------------------------------------------------------------------------------------------
    def phase_analysis(self):
        with self.phase("analysis", "50-analysis"):
            if self.a.smoke and not self.a.analysis_scores:
                self.emit("analysis_skipped", reason="smoke run (partial score files)")
                return
            sd = Path(self.a.analysis_scores).resolve() if self.a.analysis_scores else self.out / "scores" / "banks"
            an = self.out / "analysis"
            an.mkdir(exist_ok=True)
            live = self.out / "live" / "outputs" / "live.json"
            argv = [self.py_an, str(ANALYSIS / "scripts" / "ccr_analyze_banks.py"), "--scores", str(sd), "--meta", str(self.data / "banks" / "meta.json"),
                    "--gate", str(an / "gate_banks.json"), "--gate-k50", str(an / "gate_k50.json"), "--logs", str(self.out / "logs"),
                    "--out", str(an / "out"), "--paper", str(an / "paper_out"), "--boot", "1000"]
            if live.exists():
                argv += ["--live", str(live)]
            self.step("analyze_banks", argv, ANALYSIS / "scripts", timeout=3 * 3600)
            for rel in ("out/results.json", "paper_out/generated/ccr_macros.tex", "paper_out/generated/table1.tex", "paper_out/figures/fig_results.pdf"):
                if (an / rel).exists():
                    self.file_artifact(f"analysis/{rel}", "analysis_output")
            self.step("decision_trace", [self.py_an, str(ANALYSIS / "scripts" / "ccr_decision_trace.py"), "--scores", str(sd), "--meta", str(self.data / "banks" / "meta.json"),
                                         "--out", str(an / "trace")], ANALYSIS / "scripts", timeout=3600)
            for rel in sorted((an / "trace").glob("*")):
                self.file_artifact(f"analysis/trace/{rel.name}", "decision_trace")

    # ---- phase: evidence ------------------------------------------------------------------------------------------------
    def phase_evidence(self):
        with self.phase("evidence", "90-evidence"):
            t_first = next(iter(self._records()))["t"].replace("T", " ").rstrip("Z")
            since = t_first[:19]
            for unit in ("vllm", "cci-webapp", "cci-tls-proxy"):
                self.artifact(f"evidence/journal_{unit}.log.gz", sysinfo.journal(unit, since), "journal", window_start=since)
            self.artifact("evidence/ssh_logins_and_sudo.log",
                          sysinfo.run(["journalctl", "--since", since, "--no-pager", "-o", "short-iso", "_COMM=sudo"], timeout=300, sudo=True) +
                          sysinfo.run(["journalctl", "--since", since, "--no-pager", "-o", "short-iso", "-u", "ssh", "--grep", "Accepted|session opened"], timeout=300, sudo=True),
                          "journal", window_start=since)
            self.artifact("evidence/kernel_since_start.log", sysinfo.run(["journalctl", "-k", "--since", since, "--no-pager", "-o", "short-iso"], timeout=300, sudo=True), "journal", window_start=since)
            pk = ""                                                  # package changes during the run (an upgrade of a library would show here)
            for f in ("/var/log/dpkg.log.1", "/var/log/dpkg.log"):
                pk += "".join(l + "\n" for l in sysinfo.read_text(f).splitlines() if l[:19] >= since)
            self.artifact("evidence/dpkg_during_run.log", pk or "(no package changes during the run)\n", "journal", window_start=since)
            self.artifact("evidence/boots.txt", sysinfo.hash_ids(sysinfo.run(["journalctl", "--list-boots", "--no-pager"], sudo=True)) + sysinfo.run(["uptime", "-s"]), "journal")
            self.artifact("evidence/systemd_state.txt", "".join(f"{u}: {sysinfo.systemd_show(u)}\n" for u in ("vllm", "cci-webapp", "cci-tls-proxy")), "journal")
            # the code and data must be unchanged at the end
            gi = sysinfo.git_info(self.repo)
            self.emit("code_unchanged_check", git=gi, dirty=gi["dirty"], data=sysinfo.sha256sums_check(self.data))

    # ---- phase: close ---------------------------------------------------------------------------------------------------
    def _last_seq(self, typ: str, after: int = -1) -> Optional[int]:
        hit = None
        for r in self._records():
            if r["type"] == typ and r["seq"] > after:
                hit = r["seq"]
        return hit

    def phase_close(self):
        """Idempotent: a failed final anchor can be retried with --resume; phase_end is the LAST record of the chain."""
        self.log.segment("99-close")
        self.emit("phase_start", phase="close", resumed=self.resumed)
        self.stop.set()
        end_seq = self._last_seq("run_end")
        if end_seq is None:
            counts = dict(self.log.counts)
            totals = {"requests": counts.get("req", 0), "request_errors": counts.get("req_error", 0), "queries": counts.get("qdone", 0), "samples": counts.get("sample", 0),
                      "anchors": counts.get("anchor", 0), "anchor_failures": counts.get("anchor_failed", 0), "canaries": counts.get("canary", 0)}
            self.emit("totals", **totals, wall_seconds=round(time.monotonic() - self.t_start, 1))
            self.refresh_jwks("close")
            files = {p.split("  ", 1)[1].strip(): p.split("  ", 1)[0] for p in self._bundle_listing(exclude_open_chain=True)}
            self.emit("bundle", files=files, listing_sha256=sha256_hex("".join(f"{h}  {n}\n" for n, h in sorted(files.items()))),
                      note="SHA-256 of every file of the bundle at this point; only the final tokens, the last chain segment, SHA256SUMS and FINAL.json come later")
            end_seq = self.emit("run_end", run_id=self.run_id)["seq"]
        final = None
        if self.a.no_attest:
            self.emit("anchor_skipped", label="final", reason="dry run without hardware attestation")
        else:
            have = next((r for r in self._records() if r["type"] == "anchor" and r["d"].get("request_seq", -1) > end_seq), None)
            final = have or self.anchor("final", required=True)
        self.emit("phase_end", phase="close", seconds=round(time.monotonic() - self.t_start, 2))
        self.completed_phases.add("close")
        self.finalize()

    def finalize(self):
        """SHA256SUMS and FINAL.json (outside the chain; they describe it). Safe to repeat."""
        self.log.close()
        (self.out / "SHA256SUMS").write_text("".join(self._bundle_listing(exclude_open_chain=False)))
        rep = verify_dir(self.out / "chain")
        anchors = sorted((self.out / "anchors").glob("*.jwt"))
        (self.out / "FINAL.json").write_text(json.dumps({"run_id": self.run_id, "records": rep.get("records"), "head": rep.get("head"), "chain_ok": rep["ok"],
                                                         "final_anchor": f"anchors/{anchors[-1].name}" if anchors else None, "types": rep.get("types")}, indent=1) + "\n")
        print(f"[audit] closed: {rep.get('records')} records, head {str(rep.get('head'))[:16]}, chain ok = {rep['ok']}")

    def _bundle_listing(self, exclude_open_chain: bool) -> List[str]:
        sums = []
        for p in sorted(self.out.rglob("*")):
            if not p.is_file() or p.name in ("SHA256SUMS", "FINAL.json", "STOP"):
                continue
            if exclude_open_chain and p.parent.name == "chain" and not p.name.endswith(".gz"):
                continue
            sums.append(f"{sysinfo.sha256_file(p)}  {p.relative_to(self.out).as_posix()}\n")
        return sums


def urllib_get(url: str, timeout: float = 120.0) -> bytes:
    import urllib.request
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def get_json(url: str, timeout: float = 60.0):
    try:
        return json.loads(urllib_get(url, timeout))
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True, help="checkout of the public repository (a clean git tree)")
    ap.add_argument("--out", required=True, help="run directory (created); everything of the run is written below it")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--phases", default=",".join(PHASES))
    ap.add_argument("--smoke", type=int, default=0, help="score only N queries per job and skip the gates and the analysis: a test of the logging, not an experiment")
    ap.add_argument("--with-live", action="store_true", help="also run the live phase in a smoke run")
    ap.add_argument("--analysis-scores", default=None, help="run the analysis on these (complete) score files instead of this run's (dry runs)")
    ap.add_argument("--vllm-url", default="http://127.0.0.1:8000/v1/completions")
    ap.add_argument("--vllm-base", default="http://127.0.0.1:8000")
    ap.add_argument("--model", default="gemma-1b", help="served model name of the vLLM server")
    ap.add_argument("--model-dir", default="/opt/cci/model")
    ap.add_argument("--vllm-python", default="/opt/cci/venv/bin/python")
    ap.add_argument("--analysis-python", default=None, help="interpreter with numpy/scipy/matplotlib for the analysis steps")
    ap.add_argument("--maa", default=anchor_mod.DEFAULT_MAA)
    ap.add_argument("--attestation-bin", default=anchor_mod.DEFAULT_BIN)
    ap.add_argument("--no-attest", action="store_true", help="dry run without hardware attestation (the log says so)")
    ap.add_argument("--allow-dirty", action="store_true", help="dry runs only")
    ap.add_argument("--anchor-interval", type=float, default=1200.0)
    ap.add_argument("--sample-interval", type=float, default=60.0)
    ap.add_argument("--service-base", default="http://127.0.0.1:3000")
    ap.add_argument("--live-base", default="https://127.0.0.1")
    ap.add_argument("--live-cert", default="/opt/cci/tls/cert.pem")
    ap.add_argument("--live-requests", default="100,50,50", help="in-scope, native OOS, unknown-intent OOS requests of the live evaluation (reported run: 100,50,50)")
    ap.add_argument("--live-scores", default=None, help="smoke tests only: complete travel score files to compare the live service with")
    ap.add_argument("--job-retries", type=int, default=6, help="how often a scorer job is restarted after the model server failed (it resumes where it stopped)")
    a = ap.parse_args()
    a.phases = [p for p in a.phases.split(",") if p]
    bad = [p for p in a.phases if p not in PHASES]
    if bad:
        raise SystemExit(f"unknown phases {bad}; known: {PHASES}")
    run = Run(a)
    if run.resumed:
        run.log.segment(f"resume-{int(time.time())}")
        run.emit("driver_resume", trimmed_bytes=run.log.trimmed_bytes, completed_phases=sorted(run.completed_phases), boot_id=sysinfo.machine()["boot_id"],
                 argv=[tilde(x) for x in sys.argv], dry_run=bool(a.no_attest), smoke=a.smoke or 0)
        if "init" in run.completed_phases:
            run._refresh_vllm_pids()
            run.start_background()
    try:
        for ph in PHASES:
            if ph not in a.phases or ph in run.completed_phases:
                continue
            if ph != "init" and "init" not in run.completed_phases:
                raise SystemExit("the init phase has not been completed")
            getattr(run, f"phase_{ph}")()
            if not run.threads and ph != "close":
                run.start_background()
    except BaseException as e:
        try:
            run.emit("driver_error", error=f"{type(e).__name__}: {e}"[:500])
            run.log.close()
        finally:
            run.stop.set()
        raise
    run.stop.set()
    if "close" in run.completed_phases and not (run.out / "FINAL.json").exists():
        run.finalize()
    run.log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
