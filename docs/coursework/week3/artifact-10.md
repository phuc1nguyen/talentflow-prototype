# Artifact 10 · Full-stack workflow prototype

[Coursework index](README.md) · [Start and reset](startup-and-reset.md) · [Artifact 11 validation](artifact-11.md) · [Coursework architecture decision](../../adr/0005-course-solo-seams.md)

Stage 04 exercises a shared Screening workflow for Carbon Bank and Silico. Stage 05 follows the Silico Shortlist from a fresh CV upload to a no-seat guest view and includes a separate seeded comparison for Carbon Bank. Stage 07 follows a Carbon Bank panel from independent rubrics to a saved debrief. The local UI calls the installed app and persists state in Postgres using synthetic data.

The selection builds on the shared Stage 04 anchor and Stage 05 deal path. The earlier comparison preferred Stage 01 requisition approval over Stage 07 at 4.25/5 versus 3.45/5. This coursework chose Stage 07 because a seeded completed interview supports a bounded panel proof, while Stage 01 would need two distinct approval paths. The panel starts from its own seed. The course references are the earlier workflow comparison in `Class 6 Hands On/Artifact_10_TalentFlow_Workflow_Prioritization` and the selection rubric in `Class Recordings and Notes/FDE_Session_6_Slide_Deck-v2.pptx.pdf`, pp. 7–8.

## Blueprint 1 · Stage 04 · Shared CV screening

| Pilot lane | As-Is | To-Be · Zero-Switch Path |
| --- | --- | --- |
| Carbon Bank · CB-F4 | **CB04.1** CVs arrive in virtual-desktop folders and the legacy scan can miss later pages → **CB04.2** the Recruiter looks up qualifications in a separate PDF viewer → **CB04.3** the Recruiter records a free-text disposition in Excel. The case flags restricted compensation exposure and incomplete decision evidence. The screening slice takes **6 calendar days** in the model. | **CB04.1** Upload to an authorized Requisition and open the saved job → **CB04.2** review cited and missing criteria for the full text-layer CV within Clearance → **CB04.3** save the human Disposition and explicitly approve one Shortlist revision. The supported path removes ~~separate PDF viewer for screening~~ and ~~Excel Shortlist and disposition notes~~. The modeled target is **2 calendar days**. |
| Silico · SI-F4 | **SI04.1** Large bilingual uploads can time out, leading to split-tab retries → **SI04.2** incomplete scans can miss later-page qualifications and expose notes across Client Pods → **SI04.3** the Recruiter skims local PDFs and ranks Candidates in Excel. The bulk ingest and screening slice takes **11.5 working hours** in the model. | **SI04.1** Submit a CV against the assigned Client Pod's Requisition and open the saved job → **SI04.2** check later-page evidence and missing criteria in the scoped workbench → **SI04.3** save the human Disposition and approve the exact revision. The supported path removes ~~manual PDF skimming~~ and ~~Excel ranking and disposition~~. The modeled target is **1.25 working hours**. |

**Exact Mechanism.** The Intake multipart form submits to `POST /intake/requisitions/{requisition}/uploads`. The HTTP adapter requires Recruiter authentication and validates consent. `IntakeStore` checks the Requisition and upload against that scope before persisting CV bytes and a queued job through `PostgresJobQueue`. `IntakeStore` implements the Screening-owned `ScreeningInputs` read port for the consented Candidate CV and Requisition policy. The installed worker claims a lease, extracts ordered PDF text, applies `Profile.model` Redaction and evaluates the frozen criteria through the deterministic mock. `GET /intake/jobs/{job_id}` shows job status. The Jinja Screening workbench at `GET /screening/jobs/{job_id}` uses `PostgresScreeningReview` to show the advisory band, page and span, and missing criteria. The workbench's `POST /screening/jobs/{job_id}/disposition` saves the human decision. A separate `POST /screening/jobs/{job_id}/approve` approves the exact eligible revision. A bound browser form and Recruiter scope guard writes. Postgres row-level security enforces Tenant, Client Pod where applicable, and Clearance under the non-owner app role. [Evaluation and replay guide](evaluation-mock.md) · [Screening guide](../../agents/screening.md).

**Recovery Path.** Supply consent before submitting a CV. An exact upload retry returns the existing job and changed inputs under the same key return a conflict. An expired worker lease can be retried. Unreadable or model-refused input moves to manual triage with a reason. An authorized Recruiter can inspect the original CV and submit a corrected one. A valid low-fit Evaluation stays available for a human decision. The scripted Recruiter saved Hold in the replay. Scope failures withhold the protected record. [Intake guide](../../agents/intake.md) · [Screening guide](../../agents/screening.md).

| Boundary | Case estimates and fixture observations |
| --- | --- |
| CB04.1–3 · Carbon Bank receipt through completed screening | The case chart estimates **6 → 2 calendar days**, **6 − 2 = 4 calendar days** saved for the screening slice. Its manual effort of 15–20 hours per vacancy and fallback range of 4–7 calendar days describe overlapping observations. The chart supplies one stage total. Times for individual steps and an observed pilot before/after remain pending. |
| SI04.1–3 · Silico bulk ingest through completed screening | The case chart estimates **11.5 → 1.25 working hours**, **11.5 − 1.25 = 10.25 working hours** saved for the bulk ingest and screening slice. The chart supplies one stage total. Individual step durations and an observed pilot before/after remain pending. |
| Both pilot fixture paths | The December 6 scripted screening replay processed **7 synthetic uploads** across scopes, with a revision-one approval each for Silico and Carbon Bank. The Silico four-page files showed the original citation on page 3 and a changed qualification on page 4. The workbench displayed all **3 advisory bands** across the fixtures, a saved human Hold, and a model-redaction refusal with no Evaluation. Carbon Bank used the same workbench for tier-3 approval. The browser checked **7 denied job and review pairs** alongside the permitted cases. The application login corroborated controls for Tenant, Client Pod and clearance. |

The case estimates come from `Class 6 Hands On/FDE_Session_6_Combined_Flows_Handout.html`, CB-F4 and SI-F4, and row 3 of `chartCarbonTime` and `chartSilicoTime`. The dated developer replay used the browser, installed worker and scoped Postgres application login. For a comparable pilot measure, record intake to first reviewable result and review start to saved decision separately. Measure active Recruiter handling separately from elapsed time. The current evidence covers small batches, single-Candidate Shortlists and text-layer PDFs. OCR, model quality and loads above 25 CVs remain unmeasured. [PDF fixtures](../../../tests/screening/fixtures/README.md) · [PDF replay tests](../../../tests/screening/test_pdf_replay.py).

### Duplicate-board fixture and Stage 04 replay

Load both synthetic sourcing rows from the repository root. The ITviec and TopDev entries
have different source references and share one fictional Candidate key, one existing high-fit
CV and the seeded Carbon Bank reconciliation analyst Requisition (`req_4d7yr5v2`). The
references and their association with one Candidate are **assumed**. The Session 6 deck
calls for duplicate board entries in the Artifact 10 test data
(`Class Recordings and Notes/FDE_Session_6_Slide_Deck-v2.pptx.pdf`, PDF pp. 12–13).
The combined handout places automated board intake and Candidate merging in Stage 03
(`Class 6 Hands On/FDE_Session_6_Combined_Flows_Handout.html`, CB-F3 and SI-F3).
[Fixture inventory](../../../tests/screening/fixtures/README.md) · [Sourcing rows](../../../tests/screening/fixtures/duplicate-board-entries.json).

```sh
uv run --locked python -m json.tool tests/screening/fixtures/duplicate-board-entries.json
uv run --locked pytest tests/screening/test_duplicate_board_entries.py
```

Select the **ITviec** row, `synthetic-itviec-bp13-01`, and use only its `cv_path` for the
upload. Start the [Stage 04 demo](startup-and-reset.md#stage-04--both-pilot-configurations)
with a fresh Postgres profile name, such as `week3-duplicate-board`, and a free loopback
port. Sign in as `CB_T3` and open the Carbon Bank reconciliation analyst Requisition.
Use the [high-fit CV's synthetic name and consent fields](evaluation-mock.md#four-page-cv-and-human-review-replay)
and set Confidentiality Tier to **3**. Submit the PDF once and open **Check job status**.
Confirm **Queued** before processing.

In a second shell at the repository root, source the same demo profile and run
`just worker --scope carbon-bank --once`. Refresh the original job and open its
Screening review. Check that the saved Evaluation recommends **Shortlist (0.85)**,
cites audit evidence on page 3 and shows Continuity missing. Confirm the review is
awaiting a Recruiter decision. Choose **Hold**, enter a rationale such as
“Confirm continuity experience”, and save the Disposition. Reload and verify both the
Evaluation and the saved Hold for that job. The replay records two loaded sourcing rows
and one explicitly selected CV upload to the ATS.

## Blueprint 2 · Stage 05 · Silico Shortlist preparation and guest delivery

| Step | As-Is | To-Be · Zero-Switch Path |
| --- | --- | --- |
| SI05.P · Prepare the packet | A Recruiter copies from raw CVs into Word or Docs, removes identifiers and stages local PDFs. Filenames, employer details or other identifiers can remain in exported copies. Modeled preparation is **5.5 working hours**. | The Recruiter approves the exact Shortlist revision. Native guest Redaction prepares the safe projection, which the Recruiter previews in TalentFlow. The supported path removes ~~manual PDF copy-out~~, ~~Word or Google Docs redaction~~ and ~~local PDF export and staging~~. The modeled preparation target is **15 minutes**. |
| SI05.D · Deliver the approved packet | A reviewer hits the paid-seat limit. The Recruiter moves copies through Slack Connect, email or a shared drive. Copies can reach the wrong Client Pod or remain accessible after sharing is withdrawn. The case reports **4–8 hours** of manual delivery. | The Recruiter publishes the approved revision and hands the reviewer a one-time Guest Review Link. The reviewer confirms it in a separate browser session and opens the saved packet. The supported path removes ~~legacy paid-seat login wall~~ and ~~Slack Connect, email or Drive PDF transfer~~. The case provides a combined target for locks and packet work. |

**Exact Mechanism.** `PostgresShortlistApprovals` in `adapters/postgres/shortlists` loads the consented source, runs `Profile.guest` Redaction and writes the projection in the same scoped Postgres transaction as Screening approval. `PostgresApprovedShortlists` implements Sharing's `ApprovedShortlists` read port for both seeded and live revisions. The Sharing picker and preview at `GET /sharing/` expose only eligible revisions. The **Publish Shortlist** form calls `POST /sharing/publish`. `SharingStore` rechecks the exact revision under Recruiter scope and persists an immutable publication and scoped grant. `GET /guest/sharing/{token}` renders an interstitial without opening the packet or spending the invitation. The matching POST checks Origin and a bound form nonce before the one-time exchange. It sets a signed continuation cookie and redirects to `GET /guest/sharing/view`. Each view checks the stored session and active grant against `ShortlistScope` for the exact Tenant and publication. The demo issues 24-hour invitations within a 72-hour maximum. [Sharing guide](../../agents/sharing.md) · [Joint handoff replay](evaluation-mock.md#live-screening-to-guest-review).

**Recovery Path.** Native guest refusal blocks approval and projection together and preserves the previously saved human Disposition. Inspect the CV in authorized scope, upload the corrected file and review the new result. An expired, already redeemed, revoked or out-of-scope invitation cannot be exchanged. Guest continuation checks the active scoped grant on each view. Authorized Recruiters can reissue or revoke a grant, or replace a publication with a newer approved revision. These changes invalidate the affected links and sessions. [Sharing guide](../../agents/sharing.md).

| Boundary | Case estimates and fixture observations |
| --- | --- |
| SI05.P · Start manual preparation to client-ready redacted revision | The case chart estimates **5.5 working hours → 15 minutes**. **15 ÷ 60 = 0.25 hours**, yielding **5.25 working hours** of modeled preparation savings. The separately described 20–40 minutes per CV gives at most **8 × 40 = 320 minutes** with five to eight finalists, short of the chart's **330 minutes**. The case gives no matching overhead breakdown, so use the chart totals. Prototype approval and projection commit together. Upload, Recruiter review and asynchronous guest arrival have separate start and end points. |
| SI05.D · Publication to first successful guest read | The case describes a **4–8 hour** manual delivery window. Its **7.5 → 1.25 hour** chart row combines locks and client-packet work and supplies no isolated delivery target. The deck's **9.25 hour** example combines **5.5 hours** of preparation and **4 hours** of delivery with a shared **0.25 hour** target. The claim here uses the preparation delta. Guest access is an observed fixture outcome. |
| Silico · Fresh upload and release | The December 6 scripted live replay started with an empty Stage 05 picker. **2** actual multipart uploads completed through the installed worker and led to **2** saved human-role Dispositions. The success case yielded **1** approved revision, **1** projection, **1** publication and **1** grant. The guest read all **4** safe pages after confirmation, reload and app restart. The separate refusal preserved its Disposition with **0** additional approvals, projections, publications or grants. |
| Silico · Scripted timing | The December 6 live replay observation was **0.694 s** from approval/ready to publish and **0.494 s** from publish to first guest read. **0.694 + 0.494 = 1.188 seconds** from approval/ready to first guest read. This interval begins after the human review and used a scripted, immediately available guest. A comparable preparation-time or delivery-time pilot result remains pending. |
| Seeded comparison | The December 6 scripted Silico seed replay started with an approved, guest-safe fixture and checked publishing, redemption, persistence and access changes. The separate seeded Carbon Bank case showed packet access under a valid Stage 05-only grant. Its live upload handoff and bank-authenticated Risk Committee review remain outside this proof. |

The case sources are `Class 6 Hands On/FDE_Session_6_Combined_Flows_Handout.html`, SI-F5/F7, CB-F5 and rows 4–5 of `chartSilicoTime`, and `Class Recordings and Notes/FDE_Session_6_Slide_Deck-v2.pptx.pdf`, p. 10. The December 6 developer replays exercised the seeded comparison and the live Silico handoff separately. The fixture hands the invitation between sessions. External message delivery is outside the replay. [Handoff and refusal fixtures](../../../tests/screening/fixtures/README.md) · [Joint handoff tests](../../../tests/test_shortlist_handoff.py).

## Blueprint 3 · Stage 07 · Carbon Bank blind scorecards and debrief

| Step | As-Is | To-Be · Zero-Switch Path |
| --- | --- | --- |
| CB07.1 · Collect feedback | After a completed interview, panelists fall back to Outlook reply-all, chat or separate Word forms. Seeing a peer's answers can influence independent feedback. | Each assigned reviewer opens the interview and submits an independent rubric in a separate TalentFlow session. The supported path removes ~~Outlook reply-all~~ and ~~chat or Word feedback forms~~. |
| CB07.2 · Reveal results | The Recruiter chases replies and copies fragments into Excel. The case reports a **3–5 day** feedback wait. | Reviewers see progress and their own submission while waiting. When every required rubric is present, reveal opens to assigned reviewers and the authorized debrief Recruiter. The supported path removes ~~Excel synthesis and missing-reply tracking~~. |
| CB07.3 · Record debrief | A verbal decision can leave its rationale outside TalentFlow. The broader Interviews & Debrief model stays at **8 → 8 calendar days**. | The authorized Recruiter records a debrief decision and reason against the revealed review. The stored trace can be checked after reload. |

**Exact Mechanism.** The `Scorecards` port connects the Jinja panel rubric at `GET /scorecards/{panel_id}` and `POST /scorecards/{panel_id}/submit` to `PostgresScorecards`. The adapter uses `ReviewerActorScope` and assignment-scoped, forced row-level security to read the seeded completed interview and persist one immutable submission for the assigned panel and rubric revision. The required roster is frozen in the synthetic panel. When its final submission commits, a Postgres trigger calls the reveal function owned by `talentflow_scorecard_reveal`, which locks the panel row and records the reveal once. The all-assigned threshold is a prototype assumption. `GET /scorecards/{panel_id}/results` checks assignment or configured debrief authority. The authorized Recruiter uses the result page's form at `POST /scorecards/{panel_id}/debrief` to save the decision, reason, actor and timestamp. [Scorecards guide](../../agents/scorecards.md).

**Recovery Path.** If a required reviewer is pending, follow up through an authorized channel. The reviewer returns to the same rubric while peer responses stay hidden. An exact retry returns the saved answer. A change needs a fresh authorized panel cycle. A valid Stage 05 packet-read grant alone does not confer access to Stage 07. [Scorecards permissions tests](../../../tests/scorecards/test_stage07_http.py).

| Boundary | Case estimates and fixture observations |
| --- | --- |
| CB07.1–2 · Interview end to final required submission | The case describes a **3–5 day** feedback wait. A matched pilot baseline and target for this isolated interval remain pending. |
| CB07.1–3 · Persisted submissions and authorized debrief | The December 6 scripted panel replay included **1 panel**. After the first submission, **1 ÷ 2 = 50%** of the assigned rubrics were persisted, with peer answers still hidden. The second brought the panel to **2 ÷ 2 = 100%** and triggered reveal. Those two rubrics and **1** persisted authorized debrief produced **1 complete synthetic review trace** after app restart and reseed. The same-Tenant guest successfully opened its Stage 05 packet, and that session and an unassigned actor were denied Stage 07 operations. |
| Carbon Bank time-to-offer model | The case chart leaves the wider Interviews & Debrief row at **8 − 8 = 0 calendar days** of modeled savings. The full seven-row model sums to **46 → 24 days**, or **22 days** of modeled savings. The feedback wait sits within the wider workflow, with no additive saving assigned to it. |

The case source is `Class 6 Hands On/FDE_Session_6_Combined_Flows_Handout.html`, CB-F7 and `chartCarbonTime`. The December 6 developer replay checked the panel in Chrome and scoped Postgres. The trace measures capture in one synthetic panel. Pilot submission timing, comparable capture rate and compliance outcomes remain unmeasured. Silico panel and interview scheduling are outside this proof.

## Four causal Impact Statements

1. **Stage 04 · Carbon Bank.** By implementing scoped full-document CV Screening and in-app human Disposition for Carbon Bank Recruiters, we eliminate the separate PDF-to-Excel screening detour on the supported path, improving modeled screening time from **6 calendar days** to **2 calendar days** — driving a **4-calendar-day modeled contribution** to shorter time-to-offer. Steps CB04.1–3.
2. **Stage 04 · Silico.** By implementing Client Pod-scoped full-document Screening and page evidence for Silico Recruiters, we eliminate manual PDF skimming and Excel ranking on the supported path, improving modeled bulk-ingest-to-screening time from **11.5 working hours** to **1.25 working hours** — driving a **10.25-working-hour modeled contribution** to shorter Requisition-to-Shortlist turnaround. Steps SI04.1–3. The small-batch prototype proof excludes runs above 25 CVs.
3. **Stage 05 · Silico.** By implementing native guest CV Redaction for Silico Recruiters, we eliminate manual Word or Google Docs redaction and local export on the supported path, improving modeled Shortlist preparation time from **5.5 working hours** to **15 minutes** — driving a **5.25-working-hour modeled contribution** to shorter Requisition-to-Shortlist turnaround. Step SI05.P. Step SI05.D establishes no-seat access for the fixture and supplies a distinct publish-to-open observation.
4. **Stage 07 · Carbon Bank.** By implementing blind scorecards and a saved debrief for Carbon Bank panelists and Recruiters, we eliminate reply-all feedback and Excel synthesis on the supported path, improving structured capture from a **pending comparable pilot baseline** to **2 of 2 required independent rubrics in the synthetic panel** — driving **1 complete review trace** with both rubrics and an authorized debrief. Steps CB07.1–3. The broader case model assigns **0 calendar days** of savings to Interviews & Debrief.

The workflow timing estimates are case inputs. The dated results are scripted developer replays with human-role actions. Participant usability, business outcomes, production isolation, model cost and margin remain unmeasured. [Participant and stakeholder validation plan](artifact-11.md).

## Standalone simulator evidence

| Simulator | December 6 developer replay | Fixture scope |
| --- | --- | --- |
| Bench ERP | The roll-off feed returned **1** forecast assignment. Posting its known synthetic placement and retrying returned the **same acknowledgment**. | Deterministic HTTP responses, with no durable placement recording in this fixture. |
| VN-PaySync | The calendar returned **locked** at the fixture time and **unlocked** at the 48-hour window's exclusive end. | Fixed 48-hour calendar, using an assumed inclusive start and exclusive end. |

The December 6 developer replay ran both localhost processes and checked the expected responses. Their synthetic fixture version is `bp09-fixtures-v1.0.0`. Each listener runs independently of TalentFlow and uses deterministic fixture responses. The app's Stage 04 Evaluation mock is a separate in-process dependency. [Standalone simulator commands and example fixtures](standalone-simulators.md) · [Bench ERP fixture implementation](../../../scripts/bp09_bench_erp.py) · [VN-PaySync fixture implementation](../../../scripts/bp09_vn_paysync.py) · [Stage 04 Evaluation mock](evaluation-mock.md).
