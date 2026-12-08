"""The results of publishing approved packets and opening one-time Guest Review Links."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

from talentflow.core.tenancy import GuestReviewLinkId, ShortlistId, SourceShortlistId

type SharingAction = Literal["publish", "reissue", "replace", "withdraw", "revoke"]
type PublicationStatus = Literal["ready", "redeemed", "expired", "revoked", "withdrawn", "replaced"]


@dataclass(frozen=True)
class PublicationState:
  publication: ShortlistId
  source: SourceShortlistId
  revision: int
  status: PublicationStatus
  grant: GuestReviewLinkId | None


@dataclass(frozen=True)
class IssueResult:
  publication: ShortlistId
  grant: GuestReviewLinkId
  issued_at: datetime
  expires_at: datetime
  show_invite: bool


class ChangeFailure(StrEnum):
  unavailable = "unavailable"
  conflict = "conflict"


@dataclass(frozen=True)
class RedeemedSession:
  issued_at: datetime
  expires_at: datetime


class RedeemFailure(StrEnum):
  unavailable = "unavailable"
  expired = "expired"
