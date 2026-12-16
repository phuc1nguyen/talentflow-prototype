"""The results of publishing approved Shortlists and opening their Guest Review Links."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

from talentflow.core.tenancy import GuestReviewLinkId, ShortlistId, SourceShortlistId

type SharingAction = Literal["publish", "replace", "withdraw", "revoke"]
type PublicationStatus = Literal["ready", "expired", "revoked", "withdrawn", "replaced"]


@dataclass(frozen=True)
class PublicationState:
  publication: ShortlistId
  source: SourceShortlistId
  revision: int
  status: PublicationStatus


@dataclass(frozen=True)
class IssuedLink:
  publication: ShortlistId
  grant: GuestReviewLinkId
  issued_at: datetime
  expires_at: datetime


class ChangeFailure(StrEnum):
  unavailable = "unavailable"
  conflict = "conflict"


class OpenFailure(StrEnum):
  unavailable = "unavailable"
  expired = "expired"
