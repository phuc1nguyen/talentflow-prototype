"""The sharing dependencies the composition root installs."""

from dataclasses import dataclass

from fastapi import FastAPI, Request

from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres.sharing import SharingStore
from talentflow.core.sharing.projection import ApprovedShortlists


@dataclass(frozen=True)
class Sharing:
  shortlists: ApprovedShortlists
  store: SharingStore
  guest_key: SigningKey


def configure_sharing(
  app: FastAPI, *, shortlists: ApprovedShortlists, store: SharingStore, guest_key: SigningKey
) -> None:
  app.state.sharing = Sharing(shortlists, store, guest_key)


def sharing_of(request: Request) -> Sharing | None:
  sharing = getattr(request.app.state, "sharing", None)
  return sharing if isinstance(sharing, Sharing) else None
