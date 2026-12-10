"""Collectors for the audit log: what machine, what software, what model, what is running. Standard library only; every collector degrades to
a short "unavailable" note instead of failing (the same code runs on a laptop for dry runs). Nothing here changes the system.

The driver passes the text through ``ccr.sanitize.Redactor`` before it is hashed and written, so published files equal what the chain hashes.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional

SENSITIVE_ENV = re.compile(r"(TOKEN|SECRET|PASS|KEY|CRED|AUTH)", re.I)
ENV_PREFIXES = ("VLLM_", "OMP_", "MKL_", "KMP_", "TORCH_", "CUDA_", "HF_HUB_OFFLINE", "PYTHONHASHSEED", "LD_PRELOAD", "TOKENIZERS_")


def run(cmd: List[str], timeout: float = 60.0, sudo: bool = False) -> str:
    """stdout (and stderr when it is all there is) of a command, or an 'unavailable' note."""
    if sudo and os.geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return f"[unavailable: {cmd[0]} not installed]\n"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"[unavailable: {type(e).__name__}]\n"
    if r.stdout.strip():
        return r.stdout
    if r.returncode != 0:
        return f"[unavailable: {cmd[-1] if len(cmd) < 3 else ' '.join(cmd[:3])} exited {r.returncode}: {(r.stderr or '').strip()[:160]}]\n"
    return r.stderr or ""


def run_rc(cmd: List[str], timeout: float = 60.0):
    """(return code, stdout) of a command; (-1, '') when it cannot run."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def read_text(path, default: str = "") -> str:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return default


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 22), b""):
            h.update(blk)
    return h.hexdigest()


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


# ---- machine ------------------------------------------------------------------------------------------------------------
def boot_fingerprint() -> str:
    """Identifies one boot of the machine without publishing the kernel's boot UUID (a GUID-shaped identifier): same boot -> same value."""
    b = read_text("/proc/sys/kernel/random/boot_id").strip()
    return hashlib.sha256(b.encode()).hexdigest()[:16] if b else ""


def machine() -> Dict:
    cpuinfo = read_text("/proc/cpuinfo")
    flags = ""
    model = ""
    for line in cpuinfo.splitlines():
        if line.startswith("model name") and not model:
            model = line.split(":", 1)[1].strip()
        if line.startswith("flags") and not flags:
            flags = line.split(":", 1)[1].strip()
    fl = set(flags.split())
    meminfo = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in read_text("/proc/meminfo").splitlines() if ":" in l)} if os.path.exists("/proc/meminfo") else {}
    return {
        "cpu_model": model or platform.processor(), "vcpus": os.cpu_count(), "arch": platform.machine(),
        "cpu_flags_of_interest": sorted(fl & {"avx", "avx2", "avx512f", "avx512_bf16", "fma", "amx_tile", "sev", "sev_es", "sev_snp", "hypervisor", "vaes"}),
        "mem_total_kb": meminfo.get("MemTotal"), "swap_total_kb": meminfo.get("SwapTotal"),
        "kernel": platform.release(), "os": _os_pretty(), "python": platform.python_version(),
        "boot_id": boot_fingerprint(),
        "uptime_s": float(read_text("/proc/uptime", "0 0").split()[0]),
        "clock_synchronized": run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"]).strip(),
    }


def _os_pretty() -> str:
    for line in read_text("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip('"')
    return platform.platform()


def gpu_evidence() -> Dict:
    """The experiment is CPU-only: no GPU device nodes, no NVIDIA tooling, no GPU PCI device."""
    nodes = sorted(str(p) for pat in ("nvidia*", "kfd", "dri/renderD*") for p in Path("/dev").glob(pat))      # compute-capable GPU interfaces
    display = sorted(str(p) for p in Path("/dev").glob("dri/card*"))                                           # e.g. the virtual display of a hypervisor: no compute
    lspci = run(["lspci"]) if Path("/usr/bin/lspci").exists() else "[lspci not installed]"
    gpu_pci = [l for l in lspci.splitlines() if re.search(r"3D controller|NVIDIA|Radeon|Instinct|Display controller", l)]
    return {"device_nodes": nodes, "display_nodes": display, "nvidia_smi": "present" if Path("/usr/bin/nvidia-smi").exists() else "absent",
            "gpu_pci_lines": gpu_pci, "lspci_available": Path("/usr/bin/lspci").exists(),
            "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES")}


def memory_encryption_lines() -> str:
    out = run(["dmesg"], sudo=True)
    return "".join(l + "\n" for l in out.splitlines() if re.search(r"SEV|Memory Encryption|AMD Memory|SNP|vTPM|tpm|confidential", l, re.I))


_VCS = re.compile(r"(git|hg|svn|bzr)\+(?:https?|ssh|git|file)://\S+?(@[0-9a-f]{7,40})?(?=#|\s|$)")
_HEX32 = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{32}(?![0-9A-Za-z])")


def pip_freeze(python: str) -> str:
    """pip freeze with editable/VCS requirements reduced to their commit (the repository URL would name an account)."""
    out = run([python, "-m", "pip", "freeze"], timeout=120)
    return "".join(_VCS.sub(lambda m: "<repository-url-removed>" + (m.group(2) or ""), l) + "\n" for l in out.splitlines())


def hash_ids(text: str) -> str:
    """Replace 32-hex-digit identifiers (systemd invocation ids, journald boot ids) by the first 12 hex digits of their SHA-256."""
    return _HEX32.sub(lambda m: "id-" + hashlib.sha256(m.group(0).encode()).hexdigest()[:12], text)


# ---- code and data ------------------------------------------------------------------------------------------------------
def git_info(repo) -> Dict:
    repo = str(repo)

    def g(*a):
        rc, out = run_rc(["git", "-C", repo] + list(a))
        return out.strip() if rc == 0 else ""
    status = g("status", "--porcelain")
    return {"commit": g("rev-parse", "HEAD"), "branch": g("rev-parse", "--abbrev-ref", "HEAD"), "dirty": bool(status), "status_lines": status.splitlines()[:50],
            "tree_analysis": g("rev-parse", "HEAD:analysis"), "tree_webapp": g("rev-parse", "HEAD:src/webapp"), "tree_tools_audit": g("rev-parse", "HEAD:tools/audit"),
            "commit_date": g("log", "-1", "--format=%cI"), "subject": g("log", "-1", "--format=%s")}


def file_hashes(root, paths: Iterable) -> Dict[str, str]:
    root = Path(root)
    return {Path(p).relative_to(root).as_posix(): sha256_file(p) for p in sorted(set(map(str, paths))) if Path(p).is_file()}


def sha256sums_check(base, listing="SHA256SUMS") -> Dict:
    """Verify a ``sha256sum``-style listing (hash, two spaces, path relative to ``base``)."""
    base = Path(base)
    bad, n = [], 0
    for line in (base / listing).read_text().splitlines():
        if not line.strip():
            continue
        h, name = line.split(None, 1)
        n += 1
        p = base / name.strip()
        if not p.is_file() or sha256_file(p) != h:
            bad.append(name.strip())
    return {"listing": listing, "listing_sha256": sha256_file(base / listing), "files": n, "mismatches": bad, "ok": not bad}


# ---- model and server ---------------------------------------------------------------------------------------------------
def model_manifest(model_dir) -> Dict:
    """Identity of the weights, computed like infra/ccr-model-manifest.sh (sha256 over the sorted '<sha256>  <file>' lines of the weight files)."""
    d = Path(model_dir)
    if not d.is_dir():
        return {"available": False}
    files = {}
    for p in sorted(d.iterdir()):
        if p.is_file():
            files[p.name] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
    weights = sorted(n for n in files if n.endswith((".safetensors", ".bin")))
    listing = "".join(f"{files[n]['sha256']}  {n}\n" for n in weights)
    declared = {}
    try:
        declared = json.loads((d / "ccr-model.json").read_text())
    except (OSError, json.JSONDecodeError):
        pass
    cfg = {}
    try:
        cfg = json.loads((d / "config.json").read_text())
    except (OSError, json.JSONDecodeError):
        pass
    return {"available": True, "files": files, "weights_sha256": hashlib.sha256(listing.encode()).hexdigest(), "declared": declared,
            "matches_declared": declared.get("weights_sha256") == hashlib.sha256(listing.encode()).hexdigest(),
            "architectures": cfg.get("architectures"), "model_type": cfg.get("model_type"), "torch_dtype": cfg.get("torch_dtype") or cfg.get("dtype"),
            "num_hidden_layers": cfg.get("num_hidden_layers"), "hidden_size": cfg.get("hidden_size"), "vocab_size": cfg.get("vocab_size")}


def http_get(url: str, timeout: float = 15.0) -> Dict:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read()
        return {"url": url, "ok": True, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "body": body.decode("utf-8", "replace")[:4000]}
    except Exception as e:  # noqa: BLE001
        return {"url": url, "ok": False, "error": f"{type(e).__name__}: {e}"[:200]}


_METRIC = re.compile(r'^((?:vllm:[A-Za-z0-9_:]+)|process_cpu_seconds_total|process_resident_memory_bytes)(\{[^}]*\})?\s+([-+0-9.eE]+)$')


def vllm_metrics(base: str, timeout: float = 10.0) -> Dict[str, float]:
    """The server's OWN counters (Prometheus ``/metrics``): prompt tokens processed, requests finished, CPU seconds of the API server.

    They are written by vLLM, not by our scripts, so they corroborate the logged requests independently."""
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/metrics", timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("#") or "_bucket" in line:
            continue
        m = _METRIC.match(line.strip())
        if not m:
            continue
        name, labels, val = m.group(1), m.group(2) or "", m.group(3)
        if not (name.endswith(("_total", "_sum", "_count")) or name.startswith(("vllm:num_requests", "process_"))):
            continue
        keep = ",".join(x for x in labels.strip("{}").split(",") if x and not x.startswith(("model_name", "engine")))
        try:
            out[name + (f"{{{keep}}}" if keep else "")] = float(val)
        except ValueError:
            pass
    return out


def find_processes(patterns: Iterable[str]) -> Dict[int, Dict]:
    """PIDs whose command line or name matches (scans /proc; never kills or signals anything)."""
    res = {}
    pats = [re.compile(p) for p in patterns]
    if not Path("/proc").is_dir():
        return res
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            comm = (p / "comm").read_text().strip()
        except OSError:
            continue
        if any(r.search(cmd) or r.search(comm) for r in pats):
            res[int(p.name)] = {"comm": comm, "cmdline": cmd[:400]}
    return res


def process_env_whitelist(pid: int) -> Dict[str, str]:
    """Only tuning variables of a process (VLLM_*, OMP_*, ...); never anything that looks like a secret."""
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:                                                   # root-owned process: read it with sudo (the unit file lists the same variables)
        raw = run(["cat", f"/proc/{pid}/environ"], sudo=True).encode("utf-8", "replace").split(b"\0")
        if raw and raw[0].startswith(b"[unavailable"):
            return {}
    out = {}
    for item in raw:
        k, _, v = item.decode("utf-8", "replace").partition("=")
        if k.startswith(ENV_PREFIXES) and not SENSITIVE_ENV.search(k):
            out[k] = v
    return out


def systemd_show(unit: str, props=("ActiveState", "SubState", "MainPID", "ActiveEnterTimestamp", "NRestarts", "InvocationID")) -> Dict[str, str]:
    out = run(["systemctl", "show", unit] + [f"-p{p}" for p in props])
    return {k: hash_ids(v) for k, v in (l.split("=", 1) for l in out.splitlines() if "=" in l)}


def journal(unit: str, since: str, until: Optional[str] = None, extra: Optional[List[str]] = None) -> str:
    cmd = ["journalctl", "-u", unit, "--since", since, "--no-pager", "-o", "short-iso"] + (["--until", until] if until else []) + (extra or [])
    return run(cmd, timeout=300, sudo=True)


# ---- cheap samples (every minute) ---------------------------------------------------------------------------------------
def proc_jiffies(pid: int) -> Optional[Dict]:
    try:
        f = Path(f"/proc/{pid}/stat").read_text()
        rest = f[f.rindex(")") + 2:].split()
        rss_pages = int(Path(f"/proc/{pid}/statm").read_text().split()[1])
        return {"utime": int(rest[11]), "stime": int(rest[12]), "threads": int(rest[17]), "rss_kb": rss_pages * os.sysconf("SC_PAGE_SIZE") // 1024}
    except (OSError, ValueError, IndexError):
        return None


def cpu_totals() -> Optional[Dict]:
    """The aggregate 'cpu' line of /proc/stat in clock ticks (user nice system idle iowait irq softirq steal)."""
    for line in read_text("/proc/stat").splitlines():
        if line.startswith("cpu "):
            v = [int(x) for x in line.split()[1:9]]
            return dict(zip(("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal"), v))
    return None


def sample(vllm_pids: Iterable[int]) -> Dict:
    la = read_text("/proc/loadavg").split()
    mi = {}
    for line in read_text("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemAvailable", "SwapFree", "MemTotal"):
            mi[k] = int(v.split()[0])
    st = {}
    for u in ("vllm", "cci-webapp", "cci-tls-proxy"):
        st[u] = run(["systemctl", "is-active", u], timeout=10).strip()
    return {"cpu": cpu_totals(), "load": [float(x) for x in la[:3]] if la else None, "mem_kb": mi, "clk_tck": os.sysconf("SC_CLK_TCK"),
            "vllm": {str(p): proc_jiffies(p) for p in vllm_pids}, "driver": {"cpu_s": round(sum(os.times()[:2]), 2)}, "services": st,
            "boot_id": boot_fingerprint(), "uptime_s": float(read_text("/proc/uptime", "0 0").split()[0])}
