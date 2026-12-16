# PROTOTYPE, throwaway: what should TalentFlow look like under the design system, and how should demo sign-in by picking an account feel? Four app frames on /prototype/* via ?variant=D|A|B|C (D, the default, is A's frame with B's Evaluation page; A rail + inspector, B top bar with full pages, C task-first band board), the account in ?as=; sub-shape B because the real pages lack seeded Evaluations and the demo picker does not exist yet.  # noqa: E501
"""A throwaway UI prototype on synthetic in-memory data, mounted at /prototype by `create_app`."""

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from talentflow.adapters.http.prototype.routes import STATIC, router


def mount(app: FastAPI) -> None:
  app.mount("/prototype/static", StaticFiles(directory=STATIC), name="prototype-static")
  app.include_router(router)
