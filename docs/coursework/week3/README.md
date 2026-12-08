# TalentFlow Week 3 coursework

This full coursework package demonstrates shared CV Screening for Silico and Carbon Bank,
no-seat Shortlist review for Silico, and independent interview Scorecards for Carbon Bank.
The workflows use the TalentFlow UI, application services and a local PostgreSQL 16 database
with synthetic records.

| Deliverable | Open |
| --- | --- |
| Artifact 10 · Full-stack prototype | [Workflow blueprints, impact statements and demo evidence](artifact-10.md) |
| Artifact 11 · Validation and change log | [Hands-on tasks, measures and clinic changes](artifact-11.md) |
| Run the prototype | [Startup, walkthrough and reset](startup-and-reset.md) |
| Evaluation mock and CVs | [Deterministic Evaluation](evaluation-mock.md) · [Synthetic PDF fixtures](../../../tests/screening/fixtures/README.md) |
| Standalone simulators | [Bench ERP and VN-PaySync walkthrough](standalone-simulators.md) · [Bench ERP fixture](../../../scripts/bp09_bench_erp.py) · [VN-PaySync fixture](../../../scripts/bp09_vn_paysync.py) |
| Architecture and dependencies | [Solo workflow ADR](../../adr/0005-course-solo-seams.md) · [Repository overview](../../../README.md) · [Dependency lockfile](../../../uv.lock) |

## Demonstrated scope

- **04 · CV Screening.** Both pilot configurations exercise multipart upload, installed
  worker, page evidence, an explicit human Disposition and exact revision approval.
- **05 · Guest Shortlist.** Silico has separate seeded and fresh-upload replays. The live
  relay includes native guest Redaction, a saved no-seat review and a refusal control.
  Carbon Bank supplies the independent seeded Stage 05 comparison.
- **07 · Blind Scorecards.** Two assigned reviewers submit against one seeded, completed
  Carbon Bank interview. Both submissions trigger reveal and an authorized Recruiter records
  the debrief. A Stage 05-only guest provides an access control comparison.
- **Standalone simulators.** Bench ERP serves a roll-off and deterministic placement receipt.
  VN-PaySync serves the synthetic payroll lock window. Each runs as its own local HTTP process.

The evidence covers scripted developer replays with a small synthetic workload. Participant
validation is planned and unscheduled. Artifact 10 labels case estimates, local assumptions
and measured fixture observations. Prototype proof is bounded to text-layer PDFs, deterministic
Evaluation, synthetic loopback identity and the documented mock contracts.

## Provenance

The source-evidence baseline is
`1fcd471583bf42ef7bed104a8dfb53666d71817c`. This solo coursework builds on the shared
TalentFlow core, Stage 04 foundation and team design work led by Phuc (`@phuc1nguyen`).
Slav (`@Slavster`) implemented and assembled the solo coursework. The
[repository guide](../../../AGENTS.md#who-owns-what) records upstream ownership.
