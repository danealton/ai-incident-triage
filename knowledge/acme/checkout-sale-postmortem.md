---
title: Checkout outage during the spring sale
service: checkout
type: incident
---
# Summary
For 47 minutes four out of ten customers could not pay. The cart page opened, but the last step returned an error.

# Timeline
- 10:02 The sale starts, traffic grows fivefold in three minutes.
- 10:06 The first alert: the share of failed payments is above 5%.
- 10:14 The on-call engineer sees `ERR_POOL_429` and restarts every worker at once.
- 10:16 All workers reconnect together, and the situation gets worse.
- 10:31 Workers are restarted one by one with a larger pool.
- 10:49 The share of failed payments is back to normal.

# Root cause
A discount calculation, switched on together with the sale, called the pricing API inside an open database
transaction. Each connection was held for two seconds instead of twenty milliseconds, so forty connections were not
enough.

# Action items
- Move the pricing call out of the transaction. Done.
- Alert when a transaction is open for longer than one second. Done.
- Practise a rolling restart before every sale.
