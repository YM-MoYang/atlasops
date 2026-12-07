# Globex Production Release Checklist

1. Attach test evidence and a rollback plan.
2. Obtain approval from the service owner.
3. Obtain security sign-off for authentication or data-access changes.
4. Deploy to 5 percent of traffic for 15 minutes.
5. Stop the rollout if errors exceed 1 percent or p95 latency doubles.
6. Increase traffic to 25, 50, and 100 percent while checking metrics.

Feature flags must be independently reversible from the application deployment.

