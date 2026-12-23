---
title: Escalation and communication
service: shared
type: runbook
---
# Severity
- `critical`: customers, even if only some of them, cannot pay or sign in. Page the on-call engineer and
  the incident manager at once.
- `high`: customers are affected in another way and there is no workaround. Page the on-call engineer.
- `medium`: customers are affected, but there is a workaround. Create a ticket, nobody is woken up at night.
- `low`: customers are not affected. Create a ticket.

# Who to call
If the on-call engineer does not confirm the page within ten minutes, the pager calls the second person on the rota, and
ten minutes later the head of the team.

# Status page
For a `critical` incident the incident manager publishes the first message on `https://status.example.com` within
fifteen minutes and an update every half an hour. Describe what customers see, not the suspected cause.
