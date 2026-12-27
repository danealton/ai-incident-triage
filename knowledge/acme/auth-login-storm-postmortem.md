---
title: Login storm after a session store restart
service: auth
type: incident
---
# Summary
A planned restart of the session store signed out every user. Two hundred thousand people tried to sign in again within
ten minutes, and the auth service answered slowly for half an hour.

# Timeline
- 14:00 The session store restarts for a minor upgrade and comes back empty.
- 14:01 All applications redirect users to the sign-in page.
- 14:03 Password hashing takes all CPU of the auth service.
- 14:12 The number of replicas is raised from four to sixteen.
- 14:32 The queue of sign-in attempts is empty.

# Root cause
Sessions were kept only in memory. The upgrade guide mentioned persistence, but nobody had switched it on.

# Action items
- Switch on persistence for the session store. Done.
- Limit the number of simultaneous password checks and show a waiting page.
- Rehearse the restart of the session store on staging every quarter.
