from ccr.sanitize import Redactor, audit_text, file_categories

KEPT = [
    "2026-09-21T00:45:08Z INFO Daemon Azure Linux Agent Version: 2.15.0.1",
    "HostGAPlugin version: 1.0.8.185",
    "Started /usr/bin/python3 -u bin/WALinuxAgent-2.16.0.2-py3.12.egg -collect-logs.",
    "opencv-python-headless==5.0.0.93",
    "Unpacking rsync (3.2.8-0ubuntu0.22.04.1) over (3.2.7-0ubuntu0.22.04.7) ...",
    "DHCPREQUEST for 10.20.1.4 on eth0 to 255.255.255.255 port 67 (xid=0x2769bd36)",
    "Network: http://127.0.0.1:3000 and 192.168.1.20 and 169.254.169.254",
    "demo at https://20.127.95.200 and wire server 168.63.129.16",
    "time 19:10:04 and 12:34:56 and ('lo', '00:00:00:00:00:00', None)",
    "listening on ::1 and fe80::1 and ::",
    "user@1000.service: Deactivated successfully. serial-getty@ttyS0.service",
]


def test_nothing_else_is_touched():
    r = Redactor()
    for line in KEPT:
        assert r.line(line) == line, line
    assert sum(r.counts.values()) == 0


def test_addresses_are_redacted_consistently():
    r = Redactor()
    a = r.line("Accepted publickey for azureuser from 108.2.100.147 port 51476 ssh2: ED25519 SHA256:5BQ8DdhUQEBIXZw21jeXU3W7BVHhILeYyJGxAw07jrY")
    assert a == "Accepted publickey for azureuser from <redacted-ipv4-0001> port 51476 ssh2: ED25519 SHA256:<redacted-fingerprint>"
    b = r.line("INFO:     165.22.146.124:19444 - \"GET /chat HTTP/1.1\" 405 and again 108.2.100.147.")
    assert b == "INFO:     <redacted-ipv4-0002>:19444 - \"GET /chat HTTP/1.1\" 405 and again <redacted-ipv4-0001>."
    assert r.line("pam_unix(sshd:auth): authentication failure; rhost=8.8.4.4 user=root") == "pam_unix(sshd:auth): authentication failure; rhost=<redacted-ipv4-0003> user=root"
    assert r.counts["ipv4"] == 4 and r.counts["fingerprint"] == 1


def test_ipv6_mac_guid_email():
    r = Redactor()
    assert r.line("Failed password for root from 2a01:4f8:1c1e:9d4::1 port 22") == "Failed password for root from <redacted-ipv6-0001> port 22"
    assert r.line("mac=7c:ed:8d:1b:92:06 driver=hv_netvsc") == "mac=<redacted-mac-0001> driver=hv_netvsc"
    assert r.line("Azure VM ID: 18bf4b99-8367-4ca9-9fb6-85f87db68e2a") == "Azure VM ID: <redacted-guid-0001>"
    assert r.line("rootfs-654729e0-1945-4560-93bb-04d377e025c8 61G") == "rootfs-<redacted-guid-0002> 61G"
    assert r.line("Invalid user admin@example.org from 1.2.3.4") == "Invalid user <redacted-email-0001> from <redacted-ipv4-0001>"


def test_categories_are_selectable():
    r = Redactor(("ipv4",))
    assert r.line("from 1.2.3.4 mac 7c:ed:8d:1b:92:06") == "from <redacted-ipv4-0001> mac 7c:ed:8d:1b:92:06"


def test_audit_finds_leftovers_and_passes_clean_text():
    assert audit_text("\n".join(KEPT)) == []
    found = audit_text("ok\nfrom 45.33.32.156 port 22\nmac 7c:ed:8d:1b:92:06")
    assert ("ipv4", "45.33.32.156") in found and any(k == "mac" for k, _ in found)
    r = Redactor()
    assert audit_text(r.text("x from 45.33.32.156\ny 7c:ed:8d:1b:92:06")) == []


def test_file_categories():
    assert file_categories("8_attestation_evidence/jwt.txt") is None
    assert file_categories("3_live_evaluation_E6/live_outputs/proofs/0001.json") is None
    assert "email" in file_categories("6_system_logs/auth.log.1")
    assert "email" in file_categories("5_sudo_and_ssh_trail/ssh_logins_accepted.log")
    assert "email" not in file_categories("6_system_logs/syslog")
    assert "ipv4" in file_categories("4_service_journals/cci-webapp.journal.log")
