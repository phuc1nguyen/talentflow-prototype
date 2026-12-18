# TalentFlow prototype

The shared screening and sharing core of the TalentFlow ATS, serving two pilot tenants (Carbon Bank and Silico) from one codebase.

## Tenancy

**Tenant**:
One pilot customer whose data is isolated from every other: Carbon Bank or Silico.
_Avoid_: Client, customer, company

**Client Pod**:
A Silico team serving one foreign hiring client; candidate notes and searches stay within it.
_Avoid_: Pod team, client team

**Confidentiality Tier**:
How sensitive a candidate's data is, deciding which recruiters may see it; executive pay band L9 is tier 3.
_Avoid_: Rank, exec band

**Clearance**:
The highest Confidentiality Tier a recruiter may see, carried on their token; candidates above it are hidden, locked or not.
_Avoid_: Access level, tier (for a recruiter), permission

**Exclusivity Lock**:
A Client Pod's exclusive right to work a candidate; other pods see the candidate marked locked, with only its id, skills, seniority and the date the lock was taken.
_Avoid_: Reservation, claim, hold

**AI scoring switch**:
A Tenant's on or off setting, held by its Admin; while it is off, that Tenant's CVs go to manual triage with no model call and no score, and the other Tenant is unaffected.
_Avoid_: Kill switch (in code), feature flag, AI toggle

## Hiring

**Recruiter**:
A member of a Tenant's recruiting team who works candidates through requisitions, within their Clearance and Client Pods.
_Avoid_: User, agent, hiring manager

**Admin**:
The one operator of a Tenant who switches its AI scoring and retries its screening jobs; sees every Client Pod's jobs and events, but no candidate, CV, Evaluation or Disposition.
_Avoid_: Superuser, operator, owner

**Requisition**:
A request to fill one role, carrying the job description text.
_Avoid_: JD, job, opening, req

**Screening Job**:
A scoped, durable request to evaluate one consented CV under a fixed Requisition policy.
Its states are queued, running, completed, and manual triage.
_Avoid_: Screening Run, run, batch

**Candidate**:
A person who may be matched to requisitions, held once per tenant.
_Avoid_: Applicant, profile, resume

**CV**:
The document a candidate supplies, read in full on every page.
_Avoid_: Resume, profile

**Sample CV**:
A synthetic CV the Intake page lists for a demo, with the Band the deterministic mock is expected to give it; screening one goes through the same intake as an upload.
_Avoid_: Fixture (in the app), demo upload

## Screening

**Evaluation**:
One candidate's result for a Screening Job: a score, a band and evidence cited from the CV's pages.
_Avoid_: Score, match, rating

**Evidence**:
A quote that supports one Requisition criterion, cited by its page in the model-safe CV text. It must appear on that page.
_Avoid_: Citation, excerpt

**Band**:
Where an evaluation lands for human review: `strong` (0.80 and above), `partial` (0.55 to below 0.80), `low` (0.30 to below 0.55) or `insufficient` (below 0.30).
_Avoid_: Bucket, tier, grade

**Disposition**:
The decision a recruiter records about a candidate for a requisition. When the Evaluation's Band is `low` or `insufficient`, its rationale needs at least 20 characters.
_Avoid_: Status, verdict, outcome

**Scoring model**:
The model a Screening Job asks to score its CV, recorded when it is queued: the deterministic mock, or the real model; a Tier 3 CV is scored by the mock either way.
_Avoid_: Engine, provider (for the choice)

**Real-model allowance**:
How many Sample CVs each visitor of the demo, and all visitors together, may have scored by the real model in one UTC day; past it, the mock scores them.
_Avoid_: Quota, credits, rate limit

**Redaction**:
Removing personal data from text before it leaves the core.
_Avoid_: Masking, anonymization, scrubbing

## Sharing

**Approved Shortlist revision**:
An exact Recruiter-approved revision that supplies ordered guest-redacted pages for release.
The source Shortlist has an `ssl_` reference. Its publication has a separate `shl_` reference
and retains the guest page content as released.
_Avoid_: Draft Shortlist

**Publication**:
The immutable, guest-redacted release of one Approved Shortlist revision, with its own `shl_`
reference and one Guest Review Link grant. It ends when withdrawn or replaced by a newer revision.
_Avoid_: Packet

**Shortlist**:
The candidates a recruiter approves to show reviewers for one requisition.
_Avoid_: Packet, short list, finalists

**Guest Review Link**:
A time-limited link that lets a reviewer without a seat open one shortlist.
_Avoid_: Share link, packet link, guest URL

**Reviewer**:
A person outside the recruiting team who assesses a Shortlist or serves on an assigned interview
panel, such as Carbon Bank’s risk committee or a Silico client’s hiring manager.
_Avoid_: Guest, client, approver


## Scorecards

**Panel**:
The fixed assignments for reviewers to assess one Candidate on an approved Shortlist revision,
created and owned by one Recruiter.

**Rubric**:
A versioned set of criteria with anchored ratings and a required reason for each criterion.

**Scorecard**:
One Reviewer's immutable submitted responses for their assignment and rubric revision.

**Reveal**:
The moment a Panel's Scorecards become visible: when every assignment has a Scorecard, or when the
owner closes the Panel early, which marks the rest "did not submit". After it the Panel's owner
sees every Scorecard; a Reviewer sees only their own.

**Debrief**:
The Panel owner's locked Hire or No-hire decision with a required reason, recorded after the Reveal.
A correction is a new Debrief that supersedes it; both stay in the audit trail.
