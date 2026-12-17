"""The port inbound adapters verify tokens through."""

from typing import Protocol

from talentflow.core.identity.model import Admin, Recruiter, Rejection, Reviewer


class TokenVerifier(Protocol):
  """One method per token kind, so a guest page can only ever obtain a Reviewer.

  Neither raises on a bad token: a refusal is a value the caller must handle.
  """

  def recruiter(self, token: str) -> Recruiter | Rejection:
    """A recruiter token's Recruiter; a guest token is refused here, whatever it claims."""
    ...

  def admin(self, token: str) -> Admin | Rejection:
    """An Admin token's Admin; a recruiter or guest token is refused here, whatever it claims."""
    ...

  def reviewer(self, token: str) -> Reviewer | Rejection:
    """A guest token's Reviewer, lived at most `GUEST_REVIEW_LINK_LIFETIME_MAX`: a
    `ShortlistReviewer` or a `PanelReviewer`, never both. Each guest route refuses the other."""
    ...
