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

The course recruiter opens `/sharing/` to preview approved revisions and manage saved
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

The course issuer sets invitation expiry 24 hours after the scoped transaction's Postgres
`CURRENT_TIMESTAMP`. Signing uses those database timestamps. The general invitation maximum
is 72 hours. A guest session expires at the earlier of 15 minutes after the redemption
transaction's clock or the grant's expiry. Revocation uses the transaction clock with a floor
at the grant's existing issuance or redemption time when requests overlap.

## Replay locally

Use the synthetic demo setup in the checkout. Give each rehearsal its own database profile.

```sh
just db-up stage05-demo
source .keys/demo-stage05-demo.env
just migrate
just seed-stage05
just demo
```

Sign in with the synthetic recruiter code from the local credentials file. Publish the approved
revision and open its copied link in a separate browser profile. Confirm the exchange and refresh
the resulting clean view. Restart the listener with the same profile and signing keys to check
persistence. To exercise replacement, run `just seed-stage05-replacement` with the same profile
environment, then publish the newer approved revision using the replacement action.

For a separate Carbon Bank Stage 05 control, use a fresh profile and
`just seed-stage05-carbon` instead of `just seed-stage05`. Publish using the Carbon Bank
tier-2 recruiter and redeem in a separate no-seat guest profile.
