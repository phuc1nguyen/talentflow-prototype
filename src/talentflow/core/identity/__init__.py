"""Identity, part of the shared kernel.

Owns who is acting: a Recruiter, whose verified token names their actor id and `RecruiterScope`,
an Admin, whose token names one Tenant as an `AdminScope`, or a Reviewer holding a guest token for
one Shortlist or one Panel assignment. Issuing and checking those grants stays in sharing and
scorecards.
"""

from talentflow.core.identity.model import (
  GUEST_REVIEW_LINK_LIFETIME_MAX,
  Admin,
  GuestReviewLinkId,
  PanelReviewer,
  Recruiter,
  Rejection,
  Reviewer,
  ShortlistReviewer,
)
from talentflow.core.identity.ports import TokenVerifier

__all__ = [
  "GUEST_REVIEW_LINK_LIFETIME_MAX",
  "Admin",
  "GuestReviewLinkId",
  "PanelReviewer",
  "Recruiter",
  "Rejection",
  "Reviewer",
  "ShortlistReviewer",
  "TokenVerifier",
]
