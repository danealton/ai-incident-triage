---
title: Valid tokens rejected because of clock skew
service: auth
type: runbook
---
# Symptoms
Some users are signed out right after they sign in, others are not affected. The log shows `ERR_TOKEN_NBF: token is not
valid yet`. The errors come from one or two nodes only.

# Diagnosis
Compare the time on the affected node with any other node. A difference of more than 30 seconds explains the errors:
the token is issued "in the future" for the node that lags behind.

# Recovery
## Synchronise the clock
Take the node out of the balancer, restart `chronyd` and wait until the offset is below 100 milliseconds. Then return
the node.

## If time drifts again
Replace the node. Do not increase the allowed skew in the auth settings: expired tokens would live longer everywhere.

# Verification
There are no new `ERR_TOKEN_NBF` lines for fifteen minutes.
