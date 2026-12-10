# What was redacted in this copy of the logs

Addresses and identifiers of people and machines (internet scanners and visitors, the operator's address, MAC addresses, SSH key fingerprints, Azure ids,
e-mail addresses) are replaced by `<redacted-KIND-NNNN>`; the same value always gets the same number, so lines can still be correlated.
Strings that the operator keeps out of public repositories (a host name, personal names, a credential hash) are replaced by `<redacted-domain>`,
`<redacted-name>` and `<redacted-secret>`. Nothing else was changed. Only counts are listed here, never values.

| category | replacements | distinct values |
|---|---|---|
| ipv4 | 0 | 0 |
| ipv6 | 0 | 0 |
| mac | 0 | 0 |
| fingerprint | 0 | 0 |
| guid | 0 | 0 |
| email | 0 | 0 |
| private domain | 0 | |
| private name | 0 | |
| private secret | 0 | |

## Per file (replacements; values are never listed)

| file | ipv4 | ipv6 | mac | fingerprint | guid | email | private domain | private name | private secret |
|---|---|---|---|---|---|---|---|---|---|

## Audit

After writing, every published file (compressed ones decompressed) was scanned again with the same rules: nothing is left to redact, and none of the private strings occurs.
