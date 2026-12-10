"""ccr_publish_system_logs.py: addresses and identifiers are redacted, the operator's private strings are removed, nothing is left, and the output is checkable."""
import gzip
import hashlib
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ccr_publish_system_logs.py"
SECRET = "a" * 64
AUTH = (
    "Dec  9 20:25:31 vm sshd[1]: Failed password for invalid user admin from 203.0.113.7 port 22 ssh2\n"
    "Dec  9 20:25:32 vm sshd[1]: Accepted publickey for azureuser from 203.0.113.9 port 22 ssh2: RSA SHA256:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG\n"
    "Dec  9 20:25:33 vm sudo: azureuser : ENV=GATE_HASH=" + SECRET + " ; COMMAND=/usr/bin/bash /tmp/gate.sh domain www.demo.example.org demo.example.org\n"
    "Dec  9 20:25:34 vm sudo: azureuser : COMMAND=/usr/bin/grep -r -i -E 'Jane Roe|jane_roe|acme-labs' /opt\n"
    "Dec  9 20:25:35 vm sshd[1]: Invalid user person@example.net from 198.51.100.4 port 22\n"
    "Dec  9 20:25:36 vm systemd[1]: user@1000.service: Deactivated successfully.\n"
    "Dec  9 20:25:37 vm node[2]: the public demo address stays: 20.127.95.200, loopback 127.0.0.1 and 10.0.0.4 too\n"
)
PRIVATE = f"# private\ndomain: demo.example.org\nname: jane roe\nname: Jane_Roe\nname: acme-labs\nsecret: {SECRET}\n"


def run(tmp_path, raw_files, private=PRIVATE, extra=(), raw_list=None):
    raw = tmp_path / "raw"
    raw.mkdir()
    for name, text in raw_files.items():
        (raw / name).write_text(text)
    if raw_list is not None:
        (raw / "SHA256SUMS").write_text(raw_list)
    args = [sys.executable, "-I", str(SCRIPT), "--in", str(raw), "--out", str(tmp_path / "out")]
    if private is not None:
        (tmp_path / "private.txt").write_text(private)
        args += ["--private", str(tmp_path / "private.txt")]
    return subprocess.run(args + list(extra), capture_output=True, text=True), tmp_path / "out", raw


def test_addresses_identifiers_and_private_strings_are_removed(tmp_path):
    r, out, raw = run(tmp_path, {"auth.log": AUTH})
    assert r.returncode == 0, r.stdout + r.stderr
    text = (out / "auth.log").read_text()
    for gone in ("203.0.113.7", "203.0.113.9", "198.51.100.4", "SHA256:abcdefghij", "person@example.net", "demo.example.org", "Jane Roe", "jane_roe", "acme-labs", SECRET):
        assert gone not in text, gone
    for kept in ("20.127.95.200", "127.0.0.1", "10.0.0.4", "user@1000.service", "azureuser", "ENV=GATE_HASH=<redacted-secret>"):
        assert kept in text, kept
    assert text.count("<redacted-domain>") == 2 and text.count("<redacted-name>") == 3        # a domain with any sub-domain in front is one replacement
    assert "<redacted-ipv4-0001>" in text and "SHA256:<redacted-fingerprint>" in text and "<redacted-email-0001>" in text


def test_report_lists_counts_never_values(tmp_path):
    r, out, raw = run(tmp_path, {"auth.log": AUTH})
    assert r.returncode == 0
    report = (out / "REDACTIONS.md").read_text() + r.stdout
    for value in ("203.0.113.7", "demo.example.org", "jane roe", "Jane Roe", "acme-labs", SECRET, "person@example.net"):
        assert value not in report, value
    assert "| private domain | 2 |" in report and "| private name | 3 |" in report and "| private secret | 1 |" in report
    sums = (out / "SHA256SUMS").read_text()
    assert hashlib.sha256((out / "auth.log").read_bytes()).hexdigest() in sums
    assert hashlib.sha256((raw / "auth.log").read_bytes()).hexdigest() in (out / "RAW_SHA256SUMS").read_text()


def test_large_files_are_gzipped_deterministically(tmp_path):
    r, out, raw = run(tmp_path, {"syslog": AUTH * 20}, extra=["--gzip-over", "500"])
    assert r.returncode == 0 and (out / "syslog.gz").is_file() and not (out / "syslog").exists()
    first = (out / "syslog.gz").read_bytes()
    assert b"203.0.113.7" not in gzip.decompress(first)
    r2 = subprocess.run([sys.executable, "-I", str(SCRIPT), "--in", str(raw), "--out", str(out), "--private", str(tmp_path / "private.txt"), "--gzip-over", "500"], capture_output=True, text=True)
    assert r2.returncode == 0 and (out / "syslog.gz").read_bytes() == first                    # same input, same bytes


def test_raw_files_are_checked_against_the_list_written_on_the_vm(tmp_path):
    good = hashlib.sha256(AUTH.encode()).hexdigest() + "  auth.log\n"
    r, out, _ = run(tmp_path, {"auth.log": AUTH}, raw_list=good)
    assert r.returncode == 0 and (out / "auth.log").is_file()
    bad_dir = tmp_path / "second"
    bad_dir.mkdir()
    r, out, _ = run(bad_dir, {"auth.log": AUTH}, raw_list="0" * 64 + "  auth.log\n")
    assert r.returncode == 3 and "DO NOT MATCH" in r.stdout and not out.exists()


def test_a_malformed_private_list_is_refused(tmp_path):
    r, out, _ = run(tmp_path, {"auth.log": AUTH}, private="hostname: demo.example.org\n")
    assert r.returncode != 0 and "expected 'kind: value'" in (r.stdout + r.stderr) and not out.exists()


def test_without_a_private_list_only_the_standard_rules_apply(tmp_path):
    r, out, _ = run(tmp_path, {"auth.log": AUTH}, private=None)
    text = (out / "auth.log").read_text()
    assert r.returncode == 0 and "203.0.113.7" not in text and "demo.example.org" in text
