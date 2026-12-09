# What was redacted in this copy of the VM logs

The raw export of the VM logs contains addresses and identifiers of people and machines (the operator's own IP address, internet scanners and
visitors of the first demo, MAC addresses, SSH key fingerprints, Azure ids). They are replaced by `<redacted-KIND-NNNN>`; the same value always gets
the same number, so lines can still be correlated. Nothing else was changed. Rebuild from the raw export with `analysis/scripts/ccr_sanitize_vm_logs.py`.

Kept as they are: private, loopback and link-local addresses, the public demo address, Azure's fixed wire-server address, version numbers,
the attestation tokens, certificates and proof files (public by design: the service hands them to every client).

| category | replacements | distinct values |
|---|---|---|
| ipv4 | 94256 | 4635 |
| ipv6 | 0 | 0 |
| mac | 17 | 2 |
| fingerprint | 1787 | 4 |
| guid | 5495 | 39 |
| email | 10 | 6 |

## Per file (replacements by category; values are never listed)

| file | ipv4 | ipv6 | mac | fingerprint | guid | email |
|---|---|---|---|---|---|---|
| `10_environment/environment_snapshot.txt` |  |  |  |  | 1 |  |
| `4_service_journals/cci-webapp.journal.log` | 62 |  |  |  |  |  |
| `4_service_journals/kernel_current_boot.log` |  |  |  |  | 4 |  |
| `5_sudo_and_ssh_trail/ssh_logins_accepted.log` | 892 |  |  | 892 |  |  |
| `6_system_logs/apt/history.log.3.gz` | 35 |  |  |  |  |  |
| `6_system_logs/apt/term.log.3.gz` | 70 |  |  |  |  |  |
| `6_system_logs/auth.log` | 15962 |  |  | 657 |  |  |
| `6_system_logs/auth.log.1` | 17357 |  |  | 235 |  | 4 |
| `6_system_logs/auth.log.2.gz` | 24438 |  |  |  |  |  |
| `6_system_logs/auth.log.3.gz` | 16910 |  |  |  |  | 6 |
| `6_system_logs/auth.log.4.gz` | 18154 |  |  |  |  |  |
| `6_system_logs/cci-bootstrap.log` | 120 |  |  |  |  |  |
| `6_system_logs/cloud-init-output.log` | 3 |  | 2 | 3 |  |  |
| `6_system_logs/cloud-init.log` | 2 |  | 11 |  | 74 |  |
| `6_system_logs/dmesg` |  |  |  |  | 4 |  |
| `6_system_logs/dmesg.0` |  |  |  |  | 4 |  |
| `6_system_logs/dmesg.1.gz` |  |  |  |  | 6 |  |
| `6_system_logs/dmesg.2.gz` |  |  |  |  | 6 |  |
| `6_system_logs/dpkg.log.3.gz` | 245 |  |  |  |  |  |
| `6_system_logs/syslog` |  |  |  |  | 179 |  |
| `6_system_logs/syslog.1` | 2 |  |  |  | 343 |  |
| `6_system_logs/syslog.2.gz` |  |  |  |  | 337 |  |
| `6_system_logs/syslog.3.gz` | 2 |  |  |  | 338 |  |
| `6_system_logs/syslog.4.gz` |  |  |  |  | 338 |  |
| `6_system_logs/waagent.log` | 2 |  | 4 |  | 3861 |  |

## Not published

* `8_attestation_evidence/hcl_after.bin`: raw HCL report: it contains the AMD SNP attestation report, which carries the chip id
* `8_attestation_evidence/hcl_before.bin`: raw HCL report: it contains the AMD SNP attestation report, which carries the chip id
* `8_attestation_evidence/hcl_now.bin`: raw HCL report: it contains the AMD SNP attestation report, which carries the chip id
* `8_attestation_evidence/ud.bin`: 64-byte user-data blob; its value is visible in the runtime claims of the attestation token

## Audit

After writing, every published text file (compressed ones decompressed) was re-scanned with the same rules: nothing is left to redact.
