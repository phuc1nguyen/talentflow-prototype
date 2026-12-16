"""Identity, part of the shared kernel.

Owns who is acting: a Recruiter, whose verified token names their actor id and `RecruiterScope`,
or a Reviewer who opened a Guest Review Link. Issuing and revoking links stays in sharing.
"""

from talentflow.core.identity.model import (
  GUEST_REVIEW_LINK_LIFETIME_MAX,
  GuestReviewLinkId,
  Recruiter,
  Rejection,
  Reviewer,
)
from talentflow.core.identity.ports import TokenVerifier

__all__ = [
  "GUEST_REVIEW_LINK_LIFETIME_MAX",
  "GuestReviewLinkId",
  "Recruiter",
  "Rejection",
  "Reviewer",
  "TokenVerifier",
]
