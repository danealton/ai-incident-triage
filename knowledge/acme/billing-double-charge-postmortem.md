---
title: Customers charged twice
service: billing
type: incident
---
# Summary
On a Tuesday morning 312 customers were charged twice for their subscription. All extra payments were returned within
a day.

# Timeline
- 07:00 The renewal job starts.
- 07:04 The node with the job is replaced during a cluster upgrade.
- 07:05 The scheduler starts the job again on another node from the very beginning.
- 08:20 Support reports the first complaints.
- 08:35 The job is switched off.
- 15:10 The last refund is sent.

# Root cause
The renewal job sent payments without an idempotency key. After the restart it could not tell paid subscriptions from
unpaid ones, because it saved progress only at the end of the run.

# Action items
- Send the subscription id and the billing period as the idempotency key. Done.
- Save progress after every hundred subscriptions. Done.
- Alert when one card is charged twice for the same period.
