---
title: Warehouse stock is out of date
service: warehouse
type: runbook
---
# Symptoms
The shop sells goods that are no longer in stock. The page of the stock sync shows the last success several hours ago.

# Diagnosis
Look for a file with the suffix `.partial` in the exchange directory. The sync waits until the upload is finished, and
an interrupted upload never finishes. If the size of the file has not changed for ten minutes, the upload was
interrupted. If it is still growing, wait.

# Recovery
Delete the partial file only if the upload was interrupted, and ask the warehouse to upload the stock again. When the
upload is finished, start `stock-sync --full`.

# Verification
The time of the last success is updated, and five random products match the stock of the warehouse.
