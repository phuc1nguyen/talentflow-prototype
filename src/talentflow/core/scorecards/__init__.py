"""Typed identities for the scorecards module."""

from talentflow.core.telemetry import RefKind
from talentflow.core.tenancy import TypedId


class PanelId(TypedId):
  kind = RefKind.panel


class RubricId(TypedId):
  kind = RefKind.rubric


class InterviewId(TypedId):
  kind = RefKind.interview


class ScorecardId(TypedId):
  kind = RefKind.scorecard
