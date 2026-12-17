---
title: Scorecards
date: 2026-12-17
tags: [agents, scorecards]
status: reserved
---

# Scorecards

Stage 07, Blind Scorecards and Structured Client Rubrics, is reserved and empty. The first build
rested on assumed answers, so it was removed (#26). The module is rebuilt to match
[#25](https://github.com/phuc1nguyen/talentflow-prototype/issues/25), whose Resolution and
follow-up decisions are the spec.

## What the module will own

- `core/scorecards/`: the Rubric, the Panel, Scorecards, Reveal and the Debrief, and their ports.
- `adapters/**/scorecards/`: the Postgres store and the guest and Recruiter pages.
- `tests/scorecards/` and this guide.

The glossary already defines the terms. The module reads a Shortlist only through Sharing's
`ApprovedShortlists` port ([ADR 0003](../adr/0003-module-contracts.md)), and the import contract
`sharing and scorecards never reach screening or intake` already covers it.

## What exists today

Only `core/scorecards/__init__.py`, its CODEOWNERS lines and its place in the import contracts.
No routes, tables, migration or tests.
