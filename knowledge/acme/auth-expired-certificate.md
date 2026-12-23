---
title: Expired certificate between auth and its clients
service: auth
type: runbook
---
# Symptoms
Sign-in requests time out in every application at the same minute. Services log `ERR_TLS_EXPIRED` and then retry until
their own deadline. CPU, memory and the database of the auth service look normal.

# Diagnosis
Check the dates of the internal certificate:

```sh
# notAfter in the past confirms the cause
openssl s_client -connect auth.example.com:443 </dev/null | openssl x509 -noout -dates
```

# Recovery
## Issue a new certificate
Run the pipeline `internal-certificates` for `auth` and wait until the secret is updated.

## Reload the proxy
The proxy does not notice a new certificate by itself. Reload it on every node, one node at a time; no restart of the
auth service is needed.

# Verification
The command from the diagnosis shows a date about 90 days ahead, and sign-in works from two different applications.
