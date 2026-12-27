---
title: Invoice run blocked by a database lock
service: billing
type: runbook
---
# Symptoms
Billing requests time out for every customer at once, usually on the first night of the month. The log contains
`ERR_POOL_430: waited too long for a lock`. The code looks like the checkout one, but the cause is different: the
pool still has free connections, while the running queries all wait for a lock on the same table.

# Diagnosis
Find the session that blocks the others:

```sql
SELECT w.pid AS waiting_pid, w.query AS waiting_query, b.pid AS blocking_pid, b.query AS blocking_query
FROM pg_stat_activity w
CROSS JOIN LATERAL unnest(pg_blocking_pids(w.pid)) AS p(pid)
JOIN pg_stat_activity b ON b.pid = p.pid
WHERE w.wait_event_type = 'Lock';
```

As a rule a schema migration on the `invoices` table runs at the same time as the monthly invoice run.

# Recovery
## Stop the migration
Cancel the migration, not the invoice run: customers are waiting for invoices, and the migration can be repeated
later. Cancel only a `blocking_pid` whose query is the migration. Use `pg_cancel_backend` first and
`pg_terminate_backend` only if the session is still there after a minute.

## Resume invoicing
The invoice run normally continues by itself once the lock is released. Only if it has failed or stopped, start
`invoice-run --missing-only`: it skips invoices that already exist. Never start a second run while the first is active.

# Verification
The number of invoices equals the number of active subscriptions, and no session waits for a lock.
