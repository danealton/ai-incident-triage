---
title: Gateway rejects connections
service: gateway
type: runbook
---
# Symptoms
The gateway answers `503`, and its log is full of `ERR_POOL_429`. Partners see the error only during the nightly import.

# Diagnosis
The pool of the gateway is limited on purpose: it protects the old warehouse system, which handles ten parallel requests
at most. Check whether a partner has started the import outside its time slot.

# Recovery
Do not raise the limit and do not restart the gateway. Pause the import of the partner in the schedule and move it to a
free slot after 02:00.

# Verification
The gateway log has no new `ERR_POOL_429` lines, and the warehouse system answers in less than a second.
