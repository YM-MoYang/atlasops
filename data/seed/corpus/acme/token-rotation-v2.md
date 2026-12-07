# Acme Token Rotation Policy v2

Effective: 2026-11-01

## Rotation intervals

| Environment | Maximum interval | Overlap |
|---|---:|---:|
| Production | 30 days | 24 hours |
| Non-production | 90 days | 8 hours |
| Emergency revocation | Immediate | 0 hours |

## Procedure

1. Create the replacement token.
2. Deploy consumers with dual-token support.
3. Verify successful authentication on both tokens.
4. Revoke the old token after the overlap window or earlier after all traces disappear.

The 90-day production value in version 1 is obsolete.

