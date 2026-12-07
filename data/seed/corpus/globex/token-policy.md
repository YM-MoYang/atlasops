# Globex Service Token Policy

| Scope | Maximum age | Overlap |
|---|---:|---:|
| Production | 60 days | 12 hours |
| Non-production | 90 days | 8 hours |
| Suspected leak | Immediate revocation | None |

Production token rotation requires a recorded deploy and successful authentication checks for every consumer.

