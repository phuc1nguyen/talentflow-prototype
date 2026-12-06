# Sharing

`core/sharing` owns the `ApprovedShortlists` read interface. The joint adapter under
`adapters/postgres/shortlists` provides both a scoped picker reader and a reader bound to an
existing transaction. The fixture and live approval producers use native guest Redaction
before writing a projection. The reader exposes eligible revisions. A refused attempt has no
release projection. See [[src/talentflow/core/sharing/projection.py]] and
[[src/talentflow/adapters/postgres/shortlists/preparation.py]].

For publishing, lock and recheck the exact revision with
`BoundApprovedShortlists(connection).get_for_release` before handing it to `BoundSharingStore`
on the same connection. The immutable publication holds ordered neutral labels and numbered
guest pages. The app login can insert only the packet matching the current projection. The grant
row holds the exact opaque link ID and timestamps. The URL credential never enters storage.
See [[migrations/bp03_sharing.py]].

For the later guest flow, use the verified tenant, publication and grant together during redemption.
The grant update and hashed session insert belong in the same transaction. Use the transaction's
Postgres timestamp for redemption and cap continuation expiry at the earlier of 15 minutes from
that timestamp or the grant's expiry. Every continuation read checks the hashed session and active
grant before it reads the packet on the same scoped connection. Revoking a grant removes its
sessions from the active read policy.
