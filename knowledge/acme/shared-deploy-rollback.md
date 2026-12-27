---
title: Rolling back a release
service: shared
type: runbook
---
# When to roll back
Roll back first and investigate later if errors started within an hour after a release. Do not wait for the root cause.

# How to roll back
First check that the release did not remove a database column: see the section on migrations below.

Open the release page of the service and choose the previous version, or run `release rollback <service>`. The command
returns the previous image and the previous configuration together.

## Database migrations
A rollback does not touch the database. Migrations are written so that the previous version keeps working with the new
schema. If a migration has removed a column, stop and call the database on-call engineer.

# After the rollback
Freeze releases of the service, write in the incident channel which version is live, and attach the error graph.
