---
title: Node runs out of disk space
service: shared
type: runbook
---
# Symptoms
Pods on one node are evicted, and the metric `node_disk_free_percent` is below 10. Any service can be hit first; the log
usually ends with `ERR_DISK_FULL` or with a line cut in the middle.

# Diagnosis
Find the largest directories with `du -xh --max-depth=2 /var | sort -h | tail`. Most often it is container logs of a
service with debug logging left on.

# Recovery
## Free the space
Delete rotated logs older than two days and unused images with `crictl rmi --prune`. Never delete files of a running
database.

## Remove the cause
Return the log level of the noisy service to `info`. If the logs are needed, send them to the log storage instead.

# Verification
At least 30% of the disk is free, and replacements for the evicted pods are running.
