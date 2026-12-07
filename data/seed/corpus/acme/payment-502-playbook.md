# Payment API 502 Playbook

Owner: Payments SRE
Last reviewed: 2026-11-15

## Trigger

Open this playbook when the Payment API returns more than 3 percent 5xx responses for at least five minutes, or when request failure spans two availability zones.

## Severity

Assign priority P1 when payment failures exceed the trigger threshold. Escalate to P0 when all payment traffic is unavailable or transaction data integrity is suspected.

## Immediate actions

1. Page the on-call SRE and freeze unrelated production deployments.
2. Confirm the affected release version and request rate.
3. Compare upstream health checks with Payment API latency and error metrics.
4. If the failure started after a deployment, prepare a rollback to the previous verified release.
5. Do not rotate service tokens automatically. Token incidents must follow the current token rotation policy.

## Rollback

Rollback requires approval from the incident commander. Verify transaction reconciliation after recovery and preserve relevant logs for 30 days.

