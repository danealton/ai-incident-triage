---
title: Payment webhook delivery delayed
service: checkout
type: runbook
---
# Symptoms
Customers are charged, but their orders stay in the `awaiting payment` status. The log of the webhook consumer shows
`ERR_WEBHOOK_SIG` or shows nothing at all.

# Diagnosis
Open the delivery page of the payment provider at `https://payments.example.com/deliveries`.

- Deliveries marked as rejected with `ERR_WEBHOOK_SIG`: the signing secret was rotated on one side only.
- Deliveries marked as pending: the consumer is down or cannot keep up with the queue.

# Recovery
## Signature mismatch
Compare the signing secret in the provider settings with the vault entry `checkout/webhook`. Update the side that still
has the old secret, restart the consumer so that it reads the vault again, and press "Resend" for the rejected
deliveries. Redelivery is safe: the consumer ignores events it has already processed.

## Consumer lag
Scale the consumer from two to six replicas. Return to two when the queue is empty, otherwise the nightly report runs
out of memory.

# Verification
Pick three delayed orders and check that each of them moved to `paid` exactly once.
