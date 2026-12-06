"""The course listener's sharing dependencies."""

from dataclasses import dataclass

from fastapi import FastAPI, Request

from talentflow.adapters.identity.tokens import SigningKey
from talentflow.adapters.postgres.sharing import SharingStore
from talentflow.core.sharing.projection import ApprovedShortlists


@dataclass(frozen=True)
class CourseSharing:
  shortlists: ApprovedShortlists
  store: SharingStore
  guest_key: SigningKey


def configure_sharing(
  app: FastAPI, *, shortlists: ApprovedShortlists, store: SharingStore, guest_key: SigningKey
) -> None:
  app.state.course_sharing = CourseSharing(shortlists, store, guest_key)


def course_sharing(request: Request) -> CourseSharing | None:
  sharing = getattr(request.app.state, "course_sharing", None)
  return sharing if isinstance(sharing, CourseSharing) else None
