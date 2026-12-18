---
title: 0004. Render pages on the server with Jinja2 and htmx
date: 2026-12-05
status: proposed (accepted when both owners approve PR #30)
implements: the target architecture in ADR 0001, the guest review link with a signed token and redacted scope
tags: [adr, adapters, http, frontend]
---

# 0004. Render pages on the server with Jinja2 and htmx

## Context

Stages 04, 05 and 07 need two kinds of page. Recruiters work through Screening Runs, Evaluations
with evidence cited from the CV, and Shortlists. A client Reviewer opens a Guest Review Link with no
account and must see one redacted Shortlist and nothing else. The target architecture in
[ADR 0001](0001-adopt-shared-talentflow-core.md) sets that rule for guest links, and the client
brief's solution architecture draws a recruiter UI and a guest review link without choosing how to
build them.

Three facts shape the choice:

- Two owners build in parallel for a week, and `just ci` is the only gate both teams' agents run.
  A rule that is not a failing check does not hold.
- Every page shows text from CVs, which arrive as uploaded PDFs. That text is untrusted.
- Core already knows nothing about HTTP. The import contracts forbid `core` from importing
  `fastapi` or `starlette`.

## Decision

We will render every page on the server with Jinja2 templates and use htmx for partial updates.
There is no frontend framework, no JavaScript build step and no JSON API behind the pages.

A module declares its pages in `adapters/http/<module>/` and keeps its templates there. Guest
pages render from a template environment that receives no layout data. htmx 2.0.11 is one vendored
file that `just vendor-htmx` reproduces. [Pages](../agents/pages.md) explains how to add a page.

## Why

The guest page's HTML is the only thing that leaves the server, so redaction has one output to get
right and one place to test it. With a single-page app, the browser fetches JSON and holds whatever
the API returned. Guest redaction would then depend on trimming every API response for guests, and
a field the page hides is still in the browser's memory.

Pages need no second toolchain. They are Python and Jinja, checked by the same pyright, pytest and
import contracts as the rest of the repo. A single-page app adds Node, a second lockfile, a second
test runner and a build step that `just ci` would have to learn.

Ownership needs no new rule. Templates sit in the module's own folder, which CODEOWNERS already
assigns, so the owner who reviews a module's Python also reviews its pages.

The choice is cheap to reverse. HTML lives only in `adapters/http`. If production needs a
single-page app, a JSON adapter replaces the page routes and core does not change.

## Consequences

- Rich client interaction is harder. htmx covers forms, inline edits and polling a Screening Run's
  progress. Drag-and-drop ranking or live multi-user editing would need hand-written JavaScript in
  a static file, or a new ADR.
- Template variables are not type-checked. Pyright stops at `render(request, name, **context)`.
  `StrictUndefined` turns a missing variable into an error, but only when a test renders the page.
- There is no component library. When a second module repeats markup, move it into a Jinja macro
  beside the layouts.
- Pages run under a Content-Security-Policy that allows only same-origin resources. A page cannot
  use an inline script, an inline style, an `hx-on` attribute or a CDN.

## Rules CI enforces

| Rule | Check |
| :--- | :--- |
| A guest page cannot show navigation or recruiter layout data | `test_a_guest_template_cannot_borrow_the_recruiter_layout` |
| Guest responses keep the token out of referrers and caches | `test_the_guest_review_page_keeps_its_link_out_of_referrers_and_caches` |
| Every page sends the Content-Security-Policy | `test_every_page_allows_only_same_origin_scripts_and_styles` |
| No template or page module bypasses autoescape | `test_no_template_or_page_module_turns_autoescape_off` |
| Every template compiles, including partials no route test reaches | `test_every_template_compiles_and_finds_the_templates_it_names` |
| Pages stay out of the OpenAPI contract | `test_pages_stay_out_of_the_api_contract` |

The guest rule covers only data the layout injects. A guest handler can still pass too much, so the
sharing module must resolve a token to exactly one Shortlist.

## Alternatives considered

| Option | What it offers | Why not |
| :--- | :--- | :--- |
| Single-page app (React or similar) over a JSON API | Rich interaction and a component ecosystem | A second toolchain and gate; guest redaction depends on trimming every API response |
| JSON API with hand-written JavaScript | No build step | Every page hand-builds its DOM; the same redaction problem |
| Jinja2 with full page reloads only | No JavaScript at all | Screening Run progress and inline Dispositions need partial updates |
| htmx loaded from a CDN | No vendored file | A third-party script on guest pages at runtime, and a CSP that must allow another origin |
