# Artifact 11 · Validation plan and clinic change log

**December 6, 2026** · The three tasks are ready for moderated sessions with pilot-role participants. **Participant validation is planned and unscheduled.** The developer replays below exercised the application with synthetic data, a deterministic Evaluation mock, and scripted Recruiter and Reviewer roles. The proposed usability thresholds apply to the first unassisted attempt. [Week 3 coursework](README.md) · [Startup and reset](startup-and-reset.md)

## Run a validation session

1. Prepare fresh synthetic state and separate browser profiles for each role. Give participants the task goal and starting materials. Keep the walkthrough and expected results with the moderator.
2. Observe the first attempt before coaching. Record where the participant paused, retried, changed tools, or asked for help. Mark assisted completion separately. Ask the past-behavior questions afterward. Ask for the most recent real example and reconstruct the events, tools, handoffs, and consequences. Keep real CVs, examples, and identifying details out of the demo and public notes.
3. Record the date, pilot configuration, role, anonymous participant code, build SHA, fixture case and version, acceptance IDs, and outcome. Record elapsed time, active handling time, retries, prompts, assistance, and workarounds. Mark the stated task criteria **Pass**, **Fail**, or **Pending**. Record observed behavior and the participant's account of past behavior as distinct evidence.

The task setups use the admitted `bp02-fixtures-v1.0.1` scenarios. The linked guides contain the runnable synthetic fixtures, expected outcomes and role setup. [Screening fixtures](../../../tests/screening/fixtures/README.md) · [Sharing guide](../../agents/sharing.md) · [Scorecards guide](../../agents/scorecards.md)

## Three hands-on tasks

### Stage 04 · Make a screening decision you can explain

**Setup.** Conduct one session with a Silico Recruiter in the reference Client Pod and one with a Carbon Bank Recruiter cleared for the tier-3 case. Give each a seeded Requisition and an eligible, consented four-page bilingual CV. Stage the worker and the separate low-fit companion case. The moderator checks S04-1 through S04-3 using positive and denial controls. [Evaluation replay and fixtures](evaluation-mock.md)

**Task card.** “Screen this Candidate for the Requisition. Leave a decision another Recruiter could pick up, and show what evidence you used and what you still need to check.”

**Mom Test prompts**

- “Walk me through the last CV you screened for an actual Requisition. What did you open first, and where did you save your decision?”
- “Think of the last screening result that made you reopen the original CV. What led you to do that, and where did you record what you found?” Ask what happened if their work was interrupted or moved to another tool.

**Proposed pass.** In each configuration the Recruiter reaches the completed Screening Job, finds the relevant later-page citation, identifies a missing criterion, and saves a human Disposition with a reason in the app without a spreadsheet. Reload and verify the saved decision. In a Shortlist case, the Recruiter explicitly approves the intended revision. In the companion low-fit case, ask the Recruiter to explain who owns the decision. The developer control checks that the advisory Evaluation leaves the decision awaiting human action and creates zero rejection notifications.

**After a pass.** Repeat with a fresh CV and a citation on another page. Record intake-to-reviewable time and active Recruiter handling by pilot configuration.

**After a fail.** If the evidence or decision controls are missed, place the matched and missing criteria beside the Disposition controls and retest with a new CV. If interruptions lose the participant's place, clarify the queued and saved states and repeat with a deliberate reload. If the decision boundary fails, correct it and rerun the low-fit controls before another participant trial.

### Stage 05 · Get the approved Silico Shortlist to an invited Reviewer

**Setup.** Use a Silico Recruiter and a Reviewer without an ATS seat in separate browser profiles. First use the seeded approved revision for the delivery exercise. In a fresh profile for the live preparation exercise, start with an empty approved picker and use a real synthetic upload, worker and explicit human approval. Record which setup each participant ran. The moderator checks S05-1 through S05-5 and uses the fresh live Silico path for S05-I1. The Carbon Bank Stage 05 setup is the seeded authorization comparison. [Sharing guide](../../agents/sharing.md) · [Live Screening to Guest Review](evaluation-mock.md#live-screening-to-guest-review)

**Task card.** Recruiter, “Share the approved Shortlist for this Requisition with the invited Reviewer, then show which revision you shared.” Reviewer, “Open the Shortlist you received and show what information you would use to decide whom to interview.”

**Mom Test prompts**

- Recruiter, “Take me through the last Shortlist you sent. What versions did you start with, what did you actually send, and how did you check what the recipient could see?”
- Reviewer, “Tell me about the last Shortlist you opened. What did you do when it arrived, and how did you tell it was the right one?”

**Proposed pass.** The Recruiter previews and publishes the exact approved revision. The Reviewer independently opens that revision through the Guest Review Link and sees the permitted content after refresh, with zero prohibited fixture markers and zero attachment transfers. The moderator compares the saved publication with the approved source and runs the expiration, withdrawal, scope and refusal controls. Credit the live handoff only when the approval, native guest Redaction and release of that new revision are correlated.

**After a pass.** Repeat with another approved revision. In the live preparation exercise, record the work from finalized selection to readiness and measure guest delivery on its own clock.

**After a fail.** If the wrong revision was selected, improve preview and approval cues and retest with two eligible revisions. If the Reviewer gets stuck, revise confirmation or expired-link recovery at the observed point and retry from a fresh profile. If disallowed content appears, stop the exercise, correct the guest boundary and rerun the safe and refused fixture cases before resuming participant sessions.

### Stage 07 · Submit and retrieve an independent Carbon Bank panel review

**Setup.** Use one synthetic completed interview, two assigned Reviewers in separate browser profiles, the same two-criterion Rubric revision, and the authorized Recruiter. The local Reveal threshold of both assigned submissions is **assumed** for this coursework. Run the missing Reviewer and access controls separately for S07-1 through S07-3. [Scorecards guide](../../agents/scorecards.md)

**Task card.** Reviewers, “Record your assessment of this interview. When the Panel record becomes available to you, use it to prepare for the Debrief.” Recruiter, “Retrieve the completed Panel review and leave the decision and its reason for the next authorized reader.”

**Mom Test prompts**

- Reviewers, “Think of the most recent interview for which someone asked you for feedback. When were you asked, what did you open, and when and how did you submit it?”
- Recruiter, “Walk me through the last Panel Debrief you assembled. Which responses arrived when, how did you follow up, and where did you record the decision?”

**Proposed pass.** Each Reviewer independently submits both criterion ratings and reasons in the app. After A submits, B sees zero peer answers until B submits. Both authorized submissions and the Recruiter's saved Debrief decision and reason survive refresh. The moderator checks that an incomplete Panel remains blind, an unassigned actor is denied, and a same-Tenant Carbon Bank Reviewer with a valid Stage 05-only grant can open the approved Shortlist and is denied Stage 07 submission, Scorecard reads, and Reveal.

**After a pass.** Repeat with a fresh Panel. Capture time from interview end to final required submission, the conditions under which each Reviewer could open the form, and any outside follow-up.

**After a fail.** If someone moves to email or misses the task, reconstruct their timeline. Retest the device and sign-in for an access problem, the reminder timing for a scheduling problem, or a shorter form for an effort problem. If peer responses appear early or unauthorized access succeeds, fix the assignment or Reveal boundary and repeat the incomplete and denied controls before another participant trial.

## Measures by audience

Time samples are descriptive until a comparable pilot baseline and cohort exist. Use counts with denominators and record incomplete attempts.

| Audience | Measures and decision |
| --- | --- |
| Daily Recruiters · usability and trust | Unassisted passes ÷ attempts started by stage and pilot configuration. In Stage 04 record the citation, missing criterion, saved Disposition, retries and tool switches. Intake-to-reviewable runs from accepted upload to first visible usable evidence. Sum active Recruiter handling through saved Disposition and record wait time separately. In Stage 05 check the approved revision selected, preview mistakes, and active preparation from finalized selection to guest-safe readiness. In Stage 07 check that the authorized Recruiter can retrieve the completed Panel and recover the saved Debrief reason. |
| Invited and Panel Reviewers · usability and completion | Stage 05 records correct guest opens ÷ invited attempts, seat and attachment use, assistance, and time of first successful view. Stage 07 records independent submissions ÷ assignments started, active form time, access conditions, tool switches, and interview end to last required submission. For an incomplete Panel record time outstanding and the missing assignment. |
| Business stakeholders · workflow outcomes | Compare like-for-like steps for each Stage 04 pilot. In Stage 05 capture approval-to-ready, publish-to-first-guest-view, and approval-to-first-guest-view. Approval and readiness can share a timestamp. Confirm the end-to-end urgent Shortlist boundary with the sponsor. In Stage 07 use in-app required rubrics received ÷ required assignments and the presence of a saved Debrief reason. In a pilot, deduplicate submissions by assignment when comparing the app's share of feedback across channels. The fixture target is 2/2 saved submissions and one saved reason. The feedback interval is measured separately from the unchanged interviews-to-debrief case rollup. |
| Finance · handling cost and ROI | Compare active staff time for the same work unit and role. Estimate labor change as active hours saved × agreed fully loaded role rate × evidenced period volume. Track elapsed waits and service or inference costs separately. A quantified ROI needs comparable measurements, an evidenced volume and rate, and incremental costs. These inputs are pending pilot measurements. |
| Security and platform · scoped access and refusal | Pair allowed actions with the consent, Tenant, Client Pod and Clearance denials in Stage 04. Check exact revision scope, downstream fixtures containing zero tested raw values, refusal producing zero new release state, and expiry and revocation in Stage 05. Check zero premature peer answers and denied actions for the unassigned actor and the valid Stage 05-only Reviewer in Stage 07. Record allowed persisted state under the application role and zero forbidden reads, writes or disclosures in the tested cases. Enterprise identity, deployment and regulatory acceptance require their own evidence. |

The causal metrics, case figures and workload scope are in the [blueprints and impact statements](artifact-10.md). The Stage 05 end-to-end sponsor target is identified in course source `00_exec_brief/0.1_company_onboarding_memo.md` (DOC-0.1-EXEC-BRIEF §4). Security criteria cite `05_tech_sandbox/5.4_security_compliance_nfrs.md` (SEC-NFR-2026-5.4 §§2–3, 5). The dual-audience brief is `Class Recordings and Notes/FDE_Session_6_Slide_Deck-v2.pptx.pdf`, p. 12.

## Dated clinic change log

The observations are paraphrases of clinic guidance and role-play. All prototype changes and developer checks cited below were recorded on **December 6, 2026**. Participant sessions remain **planned and unscheduled** for every row.

| Clinic observation and source locator | Design response on December 6 | Recorded developer proof and participant follow-up |
| --- | --- | --- |
| **Nov 28, 00:45:58 and 00:54:33.** The clinic requested an in-app Recruiter walkthrough and discussed dedicated versus shared database arrangements. | Run the workflows using app screens and synthetic data, and pair authorized results with scope denials. | **BP04, BP06, BP07** exercised scoped browser flows and application-role checks on local Postgres. Observe whether Recruiters actually need a spreadsheet and assess deployment isolation separately with security stakeholders. |
| **Dec 5, 00:00:01–00:02:56 · Stage 04.** Clinic guidance emphasized human ownership and visible grounds for the Evaluation. | Display matched page evidence and missing qualifications alongside explicit Disposition and approval. | **BP06** checked labeled model-safe excerpts, including changed later-page citations, and saved scoped approvals. Observe whether Recruiters can find and explain the evidence and their own Disposition. |
| **Dec 5, 01:07:12–01:08:16 · Stage 04.** Carbon Bank role-play linked manual workarounds to trust and interruptions in virtual desktop access. | Keep the queued job, Evaluation and Disposition in the app with scoped saved state. | **BP06** checked the Carbon Bank approval, the Silico comparison and the Clearance and Client Pod controls. Observe interruption recovery in the actual access environment and ask for the most recent workaround. The deck's 15-minute virtual desktop example is case context. |
| **Dec 5, 01:32:43–01:35:13 · Stage 04.** Clinic guidance called for real backend work, varied outcomes and explicit human sign-off. | Run the installed worker on actual synthetic PDFs, show all three advisory bands, and save the human decision separately. | **BP06** ran seven uploads, checked all three bands, and saved a low-fit Hold through the Recruiter role. Observe how a Recruiter handles a low-fit result. |
| **Dec 5, 00:46:32–00:51:53 · Stage 05.** Silico role-play described a manual document-editing detour and a concern about candidate re-identification. The converter example is at 00:47:58–00:49:09. | Preview and release the chosen revision in-app. Block publication when native guest Redaction refuses. | **BP04** verified the seeded handoff. **BP08** produced one live Silico publication from a new upload, then checked the no-seat view after refresh and restart. The refusal preserved the human Disposition with zero new release state. Observe a real Recruiter and invited Reviewer completing the task. |
| **Dec 5, 01:17:42–01:18:54 · Stage 05.** Silico role-play raised whether the broader four-hour Shortlist expectation was feasible. | Give preparation and delivery separate clocks and confirm the broader interval with the sponsor. | **BP08** measured one scripted fixture at 0.694 seconds approval and readiness to publication, 0.494 seconds publication to first guest view, and 1.188 seconds overall across that interval. Approval and readiness were one transaction. Collect comparable real urgent Shortlist examples for handling and end-to-end timing. |
| **Dec 5, 00:09:52–00:11:16 · Stage 07.** Carbon Bank role-play suggested that device access and form effort contributed to email feedback. | Use a short assigned Rubric and save the authorized Debrief in-app. | **BP07** recorded both assigned submissions, blind pre-Reveal state and a durable Debrief on a synthetic Panel. Observe actual Reviewers in their normal access conditions. |
| **Dec 5, 00:17:11–00:18:24 · Stage 07.** The instructor identified the access explanation as a Recruiter's hypothesis and raised timing pressure as a separate explanation. | Capture when feedback was requested, when the Reviewer could open the form, and when feedback arrived. | **BP07** verified the Rubric and Reveal mechanism. Reminder changes and tests of the access and timing hypotheses remain planned. Ask the Reviewer for the last real episode and compare it with the Recruiter's account. |

**Clinic source locators.** November 28 and December 5, 2026 clinic notes and transcripts in the course-relative `Class Recordings and Notes/` folder, at the timestamps above. The virtual desktop example is in `Class Recordings and Notes/FDE_Session_6_Slide_Deck-v2.pptx.pdf`, p. 13. The automated transcript and deck render that detail differently. Direct observation in the actual environment is pending.

### Admitted developer replay revisions

| Replay | Local test commit | Scope |
| --- | --- | --- |
| BP04 | `58c10145e8c52512ba481b609e79cd8c9598f1cc` | Seeded Silico Stage 05 and seeded Carbon Bank comparison, S05-1 through S05-5 |
| BP06 | `7fdb4d9d352ebc1eff46e37edab7be87c8fd70a8` | Shared Stage 04 browser, installed worker and application-role proof, S04-1 through S04-3 |
| BP07 | `ee2c58d77cbdafc43616e97e49ede1b6e347682f` | Carbon Bank blind review and Debrief, with assignment and Stage 05-only controls, S07-1 through S07-3 |
| BP08 | `25edcde81c063d6f571a3774e02f673a2fca0a73` | Live Silico Screening-to-Guest Review and refusal control, S05-I1 |

These local pre-publication revisions identify the earlier developer checks for the clinic responses. Follow the [startup and reset instructions](startup-and-reset.md) to rehearse the same workflows.
