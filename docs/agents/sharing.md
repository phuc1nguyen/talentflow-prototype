---
title: Sharing
date: 2026-12-06
tags: [agents, sharing]
status: active
---

# Sharing

`core/sharing` owns the `ApprovedShortlists` read interface. The joint adapter under
`adapters/postgres/shortlists` provides both a scoped picker reader and a reader bound to an
existing transaction. The fixture and live approval producers use native guest Redaction
before writing a projection. The reader exposes eligible revisions. A refused attempt has no
release projection.
See [the approved projection](../../src/talentflow/core/sharing/projection.py) and
[the Redaction producer](../../src/talentflow/adapters/postgres/shortlists/preparation.py).

For publishing, lock and recheck the exact revision with
`BoundApprovedShortlists(connection).get_for_release` before handing it to `BoundSharingStore`
on the same connection. The immutable publication holds ordered neutral labels and numbered
guest pages. The app login can insert only the packet matching the current projection. The grant
row holds the exact opaque link ID and timestamps. The URL credential never enters storage.
See [the Sharing migration](../../migrations/bp03_sharing.py).

For BP04, use the scoped transaction's Postgres `CURRENT_TIMESTAMP` for live grant issuance,
revocation and redemption. Derive grant expiry from the database-issued `issued_at`. This keeps
the persisted timestamps and database policy on the same clock. Tests can supply explicit
timestamps for expired grants.

During redemption, use the verified tenant, publication and grant together. The grant update
and hashed session insert belong in the same transaction. Cap continuation expiry at the
earlier of 15 minutes from that transaction's `CURRENT_TIMESTAMP` or the grant's expiry. On
every continuation read, check the hashed session and active grant against the database clock
before reading the packet on the same scoped connection. Revoking a grant removes its sessions
from the active read policy.
