"""The scorecards dependencies the composition root installs."""

from dataclasses import dataclass

from fastapi import FastAPI, Request

from talentflow.adapters.identity.tokens import SigningKey
from talentflow.core.scorecards.ports import GuestPanels, Panels, PanelSources


@dataclass(frozen=True)
class Scorecards:
  sources: PanelSources
  panels: Panels
  guests: GuestPanels
  guest_key: SigningKey


def configure_scorecards(
  app: FastAPI,
  *,
  sources: PanelSources,
  panels: Panels,
  guests: GuestPanels,
  guest_key: SigningKey,
) -> None:
  app.state.scorecards = Scorecards(sources, panels, guests, guest_key)


def scorecards_of(request: Request) -> Scorecards | None:
  scorecards = getattr(request.app.state, "scorecards", None)
  return scorecards if isinstance(scorecards, Scorecards) else None
