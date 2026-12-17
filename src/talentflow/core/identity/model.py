"""Who is acting, as a verified token says: a Recruiter, an Admin, or a Reviewer holding a guest
token."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from talentflow.core.tenancy import (
  ActorId,
  AdminScope,
  AssignmentScope,
  RecruiterScope,
  ShortlistScope,
)
from talentflow.core.tenancy import GuestReviewLinkId as GuestReviewLinkId

GUEST_REVIEW_LINK_LIFETIME_MAX = timedelta(hours=72)


@dataclass(frozen=True)
class Recruiter:
  """A signed-in Recruiter: `actor` is who every audit column records, `scope` what they may see."""

  actor: ActorId
  scope: RecruiterScope


@dataclass(frozen=True)
class Admin:
  """A Tenant's signed-in Admin: `actor` is who the events record, `scope` the one Tenant."""

  actor: ActorId
  scope: AdminScope


@dataclass(frozen=True)
class ShortlistReviewer:
  """A person outside the recruiting team holding a Guest Review Link to one Shortlist (05).

  Verification proves the link was issued and has not expired. Whether it was revoked is
  sharing's to check, by `link`, before it reads the Shortlist.
  """

  link: GuestReviewLinkId
  scope: ShortlistScope
  expires_at: datetime


@dataclass(frozen=True)
class PanelReviewer:
  """A person outside the recruiting team holding a scorecard grant for one Panel assignment
  (07). The assignment id is the grant id; scorecards checks the grant on every request."""

  scope: AssignmentScope
  expires_at: datetime


type Reviewer = ShortlistReviewer | PanelReviewer
"""A verified guest token carries exactly one of the two scopes, so a route asks for its own."""


class Rejection(StrEnum):
  """Why a token was refused. Logged, never shown to the caller."""

  malformed = "malformed"
  unknown_key = "unknown_key"
  bad_signature = "bad_signature"
  wrong_audience = "wrong_audience"
  expired = "expired"
  too_long_lived = "too_long_lived"
  bad_claims = "bad_claims"
