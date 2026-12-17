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
guest pages in its `candidates` column. The app login can insert only the publication matching
the current projection. Each publication has exactly one grant, whose row holds the opaque link
ID and its timestamps. The URL credential never enters storage.
See [the Sharing migration](../../migrations/versions/0004_sharing.py).

A signed-in Recruiter opens `/sharing/` to preview approved revisions and manage saved
publications. The actions are publish, revoke, withdraw and replace. Publish returns the Guest Review Link once, in a read-only field with a
Copy button (`static/copy.js`, the app's only script besides htmx). A second publish of the same source returns 409. Replacement publishes
a newer approved revision, marks the old publication replaced and revokes its grant. Withdrawal
removes the approved revision from the picker and revokes the grant. Revoke and withdraw are safe
to repeat.

The Guest Review Link is the 72-hour guest token, signed with the grant's database issuance time.
Every guest request to `/guest/sharing/{token}` verifies the token, then reads the publication in
one scoped statement that joins the exact grant and checks it is not revoked and has not expired
on the database clock. A revoked grant is refused on the next request. The guest gets no cookie
and no session. [The access log filter](../../src/talentflow/adapters/http/access_log.py) prints
guest paths as `/guest/sharing/[redacted]`, so the token never reaches the uvicorn access log.
Every refusal renders the same page, with 410 for an expired link and 404 otherwise, a scorecard
grant's token included ([identity](identity.md#recruiter-admin-and-guest-jwts)).

## Events

Sharing emits usage events through the `EventSink` port; the builders are in
`core/sharing/events.py`. `SharingStore` emits each one only after its transaction commits, so a
refused or rolled-back change emits nothing, and a repeated revoke or withdraw, which changes no
grant, emits nothing again.

| Event | Trigger | Refs | Properties |
| :--- | :--- | :--- | :--- |
| `sharing.shortlist_published` | `publish_shortlist` or `replace_shortlist` | shortlist, guest_review_link, actor | `confidentiality_tier` (the publication's, the highest of its Candidates), `candidate_count` |
| `sharing.guest_link_revoked` | `revoke_link`, `withdraw_shortlist` or `replace_shortlist` | guest_review_link, actor | `reason` (`RevokeReason`): `revoked`, `withdrawn` or `replaced`; `confidentiality_tier` |
| `sharing.guest_link_opened` | none | guest_review_link | `outcome` (`LinkOutcome`): `shown`, `revoked` or `expired`; `confidentiality_tier` |

A guest request for a grant the token's scope does not hold emits nothing. A revoked link still
renders the same 404 page as an unknown one; only the event tells them apart.

## Replay locally

Run the app against a local database as [the README](../../README.md#run-it-locally)
describes. Sign in with a recruiter token, approve a Shortlist in **Screening**, then publish it in
**Sharing** and open the copied link in a separate browser profile. Revoke it and reload the guest
page to see the refusal. Restart the app with the same database and signing keys to check
persistence.
