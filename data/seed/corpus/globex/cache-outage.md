# Globex Cache Degradation Runbook

## Detection

Open this runbook when cache hit rate is below 70 percent or Redis p95 latency exceeds 300 milliseconds for 10 minutes.

## Safe response

1. Check whether a deployment changed key prefixes or expiration settings.
2. Review eviction rate and hot-key distribution.
3. Drain one cache shard at a time. Never flush the global cache during peak traffic.
4. If errors affect more than 1 percent of requests, stop the rollout and roll back the cache version.

