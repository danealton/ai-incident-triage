---
title: Checkout connection pool exhausted
service: checkout
type: runbook
---
# Symptoms
Checkout requests time out after 30 seconds while the database itself is healthy and mostly idle. The log repeats
`ERR_POOL_429: no free connection in pool`. The dashboard shows `checkout_pool_in_use` stuck at its limit of 40.

# Diagnosis
Compare the number of connections held by checkout with the number of running queries:

```sql
-- connections by state, checkout only
SELECT state, count(*) FROM pg_stat_activity WHERE application_name = 'checkout' GROUP BY state;
```

Many rows in `idle in transaction` mean that workers hold transactions open: either a transaction was never closed, or
the code makes a slow external call inside it. In the second case roll back the release that added the call. If nearly
all rows are `active`, the pool is simply too small for the current traffic: go to the section on raising the limit.

# Recovery
## Release leaked connections
Terminate checkout sessions that stay idle in transaction for more than five minutes:

```sql
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
WHERE application_name = 'checkout' AND state = 'idle in transaction' AND state_change < now() - interval '5 minutes';
```

Then restart one checkout worker at a time. Do not restart all workers together: the reconnect storm fills the pool
again.

## Raise the limit
Set `CHECKOUT_POOL_SIZE` to 60 and redeploy. The database accepts 200 connections in total, so never go above 80
without asking the database on-call engineer.

# Verification
`checkout_pool_in_use` falls below 30 within ten minutes and new `ERR_POOL_429` lines stop appearing.
