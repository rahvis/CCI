"""Sanitise server logs before they are published: redact addresses and identifiers of people and machines, keep everything else.

Redacted (replaced by stable pseudonyms inside one run, so lines can still be correlated):
  * public IPv4 / IPv6 addresses: visitors, internet scanners, the operator's own address
  * MAC addresses, SSH key fingerprints, GUIDs (Azure VM id, correlation ids, partition ids)
  * e-mail addresses in authentication logs (scanners try random user names)
Kept: private, loopback, link-local and broadcast addresses, the public demo address, Azure's fixed service address,
version numbers (``2.15.0.1``, ``pkg==5.0.0.93``, ``0ubuntu0.22.04.1``), and every other byte of the logs.

``Redactor.text`` is the line-level core; ``audit_text`` re-scans published text and lists anything that would still be redacted.
"""
from __future__ import annotations

import ipaddress
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple

# addresses that are public by design and stay readable
KEEP_IPV4 = {"20.127.95.200",        # the public demo of this project (named in the README)
             "168.63.129.16",        # Azure's fixed wire-server / DNS address, identical for every VM
             "255.255.255.255", "0.0.0.0"}
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")
_VERSION_BEFORE = re.compile(r"(?i)(?:\bversion|\bver|\bv)[:=\s]*$")
_IPV6 = re.compile(r"(?<![\w:.])[0-9A-Fa-f:]{3,45}(?![\w:])")
_MAC = re.compile(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])")
_FP_SHA = re.compile(r"SHA256:[A-Za-z0-9+/]{43}=?")
_FP_MD5 = re.compile(r"MD5:(?:[0-9a-f]{2}:){15}[0-9a-f]{2}")
_GUID = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{8}-(?:[0-9A-Fa-f]{4}-){3}[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_NOT_EMAIL_TLD = (".service", ".socket", ".slice", ".mount", ".scope", ".timer", ".target", ".path", ".device", ".swap")

CATEGORIES = ("ipv4", "ipv6", "mac", "fingerprint", "guid", "email")


_RFC1918 = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def keep_ipv4(s: str) -> bool:
    """True for strings that must stay readable. Only genuinely local ranges are kept (not every range Python calls 'private')."""
    try:
        a = ipaddress.IPv4Address(s)
    except ValueError:
        return True                     # not an address (an octet above 255): leave it alone
    return a.is_loopback or a.is_link_local or a.is_unspecified or any(a in n for n in _RFC1918) or s in KEEP_IPV4


def _ipv4_matches(line: str):
    """Yield (start, end, text) of IPv4 addresses, skipping version numbers."""
    for m in _IPV4.finditer(line):
        pre = line[:m.start()]
        if pre[-1:] and (pre[-1].isalnum() or pre[-1] in "_~+-"):
            continue                    # glued to a name: WALinuxAgent-2.16.0.2, ubuntu0.22.04.1
        if pre.endswith("==") or _VERSION_BEFORE.search(pre):
            continue                    # pkg==5.0.0.93, "Version: 2.15.0.1"
        yield m.start(), m.end(), m.group(0)


def _keep_ipv6(s: str) -> bool:
    try:
        a = ipaddress.IPv6Address(s)
    except ValueError:
        return True                     # time stamps (12:34:56), MACs and the like are not IPv6 addresses
    return a.is_loopback or a.is_link_local or a.is_unspecified or a.is_private


class Redactor:
    """Replaces sensitive values by ``<redacted-KIND-NNNN>``; the same value always gets the same number."""

    def __init__(self, categories: Tuple[str, ...] = CATEGORIES):
        self.categories = set(categories)
        self.maps: Dict[str, Dict[str, int]] = {c: {} for c in CATEGORIES}
        self.counts: Counter = Counter()

    def _tag(self, kind: str, value: str) -> str:
        m = self.maps[kind]
        n = m.setdefault(value.lower(), len(m) + 1)
        self.counts[kind] += 1
        return f"<redacted-{kind}-{n:04d}>"

    def _fixed(self, kind: str, replacement: str, value: str) -> str:
        """A replacement without a number (fingerprints): count it and remember the value."""
        self.maps[kind].setdefault(value, len(self.maps[kind]) + 1)
        self.counts[kind] += 1
        return replacement

    def text(self, s: str, categories: Optional[Tuple[str, ...]] = None) -> str:
        return "\n".join(self.line(line, categories) for line in s.split("\n"))

    def line(self, line: str, categories: Optional[Tuple[str, ...]] = None) -> str:
        cats = self.categories if categories is None else set(categories)
        if "ipv4" in cats and "." in line:
            repl = [(a, b, t) for a, b, t in _ipv4_matches(line) if not keep_ipv4(t)]
            for a, b, t in reversed(repl):
                line = line[:a] + self._tag("ipv4", t) + line[b:]
        if "ipv6" in cats and line.count(":") >= 2:
            line = _IPV6.sub(lambda m: m.group(0) if _keep_ipv6(m.group(0)) else self._tag("ipv6", m.group(0)), line)
        if "fingerprint" in cats and ("SHA256:" in line or "MD5:" in line):
            line = _FP_SHA.sub(lambda m: self._fixed("fingerprint", "SHA256:<redacted-fingerprint>", m.group(0)), line)
            line = _FP_MD5.sub(lambda m: self._fixed("fingerprint", "MD5:<redacted-fingerprint>", m.group(0)), line)
        if "mac" in cats and line.count(":") >= 5:
            line = _MAC.sub(lambda m: m.group(0) if set(m.group(0).replace(":", "")) == {"0"} else self._tag("mac", m.group(0)), line)
        if "guid" in cats and line.count("-") >= 4:
            line = _GUID.sub(lambda m: self._tag("guid", m.group(0)), line)
        if "email" in cats and "@" in line:
            line = _EMAIL.sub(lambda m: m.group(0) if m.group(0).lower().endswith(_NOT_EMAIL_TLD) else self._tag("email", m.group(0)), line)
        return line


def audit_text(s: str, categories: Tuple[str, ...] = CATEGORIES) -> List[Tuple[str, str]]:
    """Everything in `s` that the redactor would still replace, as (category, value). Empty = clean."""
    probe = Redactor(categories)
    found: List[Tuple[str, str]] = []
    for line in s.split("\n"):
        before = {k: v.copy() for k, v in probe.maps.items()}
        probe.line(line)
        for k in CATEGORIES:
            for val in probe.maps[k]:
                if val not in before[k]:
                    found.append((k, val))
    return found


def file_categories(rel_path: str) -> Optional[Tuple[str, ...]]:
    """Which redactions apply to a file of the export (by its path inside it); None = leave the file untouched.

    The attestation evidence and the live proof files are public by design (they are what the service hands to every client)."""
    p = rel_path.replace("\\", "/")
    if p.startswith("8_attestation_evidence/") or "/live_outputs/" in p or p.startswith("3_live_evaluation_E6/live_outputs/"):
        return None
    cats = ["ipv4", "ipv6", "mac", "fingerprint", "guid"]
    if p.startswith(("6_system_logs/auth.log", "5_sudo_and_ssh_trail/")):
        cats.append("email")                              # scanners try e-mail addresses as user names
    return tuple(cats)


# evidence files are public by design; GUID-like ids inside tokens are base64, not text, so they are not audited
AUDIT_UNTOUCHED: Tuple[str, ...] = ("ipv4", "ipv6", "mac", "fingerprint", "email")


def audit_categories(rel_path: str) -> Tuple[str, ...]:
    """The categories a published file must be free of (used by the sanitizer's own audit and by the release safety scan)."""
    return file_categories(rel_path) or AUDIT_UNTOUCHED


def audit_bundle_categories(rel_path: str) -> Tuple[str, ...]:
    """Categories a published file of an audited run (results/audit/<run>/) must be free of.

    Tokens (anchors/*.jwt) and the live-service evidence are public by design; everything else, including the whole hash chain, must contain no
    address, MAC, fingerprint, GUID or e-mail: those files are redacted AT SOURCE (their hashes are in the chain), never afterwards."""
    p = rel_path.replace("\\", "/")
    if p.startswith(("anchors/", "live/")):
        return AUDIT_UNTOUCHED
    return CATEGORIES
