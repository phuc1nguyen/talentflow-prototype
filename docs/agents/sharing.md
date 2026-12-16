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
Sharing never imports Screening or Intake, and an import contract in `pyproject.toml` fails
`just lint` if it does. Screening core defines the `ScreeningApprovals` port. The
[joint approval adapter](../../src/talentflow/adapters/postgres/shortlists/approval.py)
implements it, composing the Screening approval, the consented CV pages, guest Redaction and
the Sharing projection in one Recruiter-scoped transaction. Import it by its module path,
because the `shortlists` package exports only the projection reader and writer. An exact
approval retry preserves the existing record, including its withdrawal state. Publication still
requires the Recruiter to select and publish an eligible revision in Sharing.

For publishing, lock and recheck the exact revision with
`BoundApprovedShortlists(connection).get_for_release` before handing it to `BoundSharingStore`
on the same connection. The immutable publication holds ordered neutral labels and numbered
guest pages. The app login can insert only the packet matching the current projection. The grant
row holds the exact opaque link ID and timestamps. The URL credential never enters storage.
See [the Sharing migration](../../migrations/versions/0004_sharing.py).

A signed-in Recruiter opens `/sharing/` to preview approved revisions and manage saved
publications. Publish returns a copyable link once. Retrying the same action with its original
operation key returns the saved result. A reused key with changed inputs returns 409. Reissue
creates a fresh grant for the same packet. Replacement publishes a newer approved revision
and retires the old packet. Withdrawal removes the approved revision from the picker. Reissue,
replacement, revocation and withdrawal invalidate the affected links and guest sessions.

The confirmation GET is read-only and shows no packet data. On the guest's explicit POST,
the scoped transaction consumes the verified grant and stores the hash of a fresh session
handle atomically. The redirect goes to `/guest/sharing/view` and sets a signed HTTP-only
cookie. The continuation read checks the exact session and active grant against the database
clock in the same scoped query that reads the immutable packet.
An invitation with less than one second left stays unspent so the exchange cannot set
a continuation cookie that expires immediately.

The sharing issuer sets invitation expiry 24 hours after the scoped transaction's Postgres
`CURRENT_TIMESTAMP`. Signing uses those database timestamps. The general invitation maximum
is 72 hours. A guest session expires at the earlier of 15 minutes after the redemption
transaction's clock or the grant's expiry. Revocation uses the transaction clock with a floor
at the grant's existing issuance or redemption time when requests overlap.

## Replay locally

Run the app against a local database as [the README](../../README.md#run-the-app-against-a-local-database)
describes. Sign in with a recruiter token, approve a Shortlist in **Screening**, then publish it in
**Sharing** and open the copied link in a separate browser profile. Confirm the exchange and refresh
the resulting clean view. Restart the app with the same database and signing keys to check
persistence.
