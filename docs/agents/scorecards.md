---
title: Scorecards
date: 2026-12-06
tags: [agents, scorecards]
status: active
---

# Scorecards

The module reserves typed IDs for a Panel, Interview, Rubric and Scorecard. A future panel handler
can use the verified local `ReviewerActorScope` to look up its exact assignment. The scope carries
a Tenant and actor. The assignment and reveal rules belong to the Scorecards module.

See [the Scorecards module](../../src/talentflow/core/scorecards/__init__.py) and
[the tenancy guide](tenancy.md).
