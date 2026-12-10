# What was redacted in this copy of the logs

Addresses and identifiers of people and machines (internet scanners and visitors, the operator's address, MAC addresses, SSH key fingerprints, Azure ids,
e-mail addresses) are replaced by `<redacted-KIND-NNNN>`; the same value always gets the same number, so lines can still be correlated.
Strings that the operator keeps out of public repositories (a host name, personal names, a credential hash) are replaced by `<redacted-domain>`,
`<redacted-name>` and `<redacted-secret>`. Nothing else was changed. Only counts are listed here, never values.

| category | replacements | distinct values |
|---|---|---|
| ipv4 | 22311 | 1038 |
| ipv6 | 0 | 0 |
| mac | 0 | 0 |
| fingerprint | 1580 | 1 |
| guid | 235 | 4 |
| email | 2 | 2 |
| private domain | 147 | |
| private name | 9 | |
| private secret | 1 | |

## Per file (replacements; values are never listed)

| file | ipv4 | ipv6 | mac | fingerprint | guid | email | private domain | private name | private secret |
|---|---|---|---|---|---|---|---|---|---|
| `auth.log` | 20760 |  |  | 1225 |  |  | 3 | 9 | 1 |
| `dmesg.txt` |  |  |  |  | 8 | 2 |  |  |  |
| `journal_ssh.log` | 1551 |  |  | 355 |  |  |  |  |  |
| `syslog` |  |  |  |  | 227 |  | 144 |  |  |

## Audit

After writing, every published file (compressed ones decompressed) was scanned again with the same rules: nothing is left to redact, and none of the private strings occurs.
