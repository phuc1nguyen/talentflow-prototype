"""The demo accounts the sign-in page offers: synthetic people, each with the scope a presenter
switches to in one click.

Recruiter accounts sign in with a recruiter token whose `sub` is the account's actor id. Admin
accounts are listed but cannot sign in until the Admin pages (#51) exist.
"""

from dataclasses import dataclass
from types import MappingProxyType

from talentflow.core.identity import Recruiter
from talentflow.core.tenancy import (
  ActorId,
  ClientPodId,
  ConfidentialityTier,
  RecruiterScope,
  TenantId,
)

SILICO = TenantId("ten_silico")
CARBON_BANK = TenantId("ten_carbon_bank")


@dataclass(frozen=True)
class RecruiterAccount:
  recruiter: Recruiter
  name: str
  demonstrates: str


@dataclass(frozen=True)
class AdminAccount:
  actor: ActorId
  name: str
  tenant: TenantId
  demonstrates: str


def _recruiter(
  actor: str, name: str, tenant: TenantId, pods: tuple[str, ...], clearance: int, demonstrates: str
) -> RecruiterAccount:
  scope = RecruiterScope(
    tenant=tenant,
    pods=frozenset(ClientPodId(pod) for pod in pods),
    clearance=ConfidentialityTier(clearance),
  )
  return RecruiterAccount(Recruiter(ActorId(actor), scope), name, demonstrates)


RECRUITERS = (
  _recruiter(
    "act_2c7hn5q8",
    "Trần Mai Anh",
    SILICO,
    ("pod_7p2m",),
    2,
    "Silico's theme and density; sees only Client Pod pod_7p2m's Requisitions.",
  ),
  _recruiter(
    "act_9k2mz7r6",
    "Lê Hoàng Phong",
    SILICO,
    ("pod_8v6n",),
    2,
    "Pod isolation: same Tenant, and none of pod_7p2m's Candidates appear.",
  ),
  _recruiter(
    "act_4d7yr5v2",
    "Phạm Thu Trang",
    CARBON_BANK,
    (),
    3,
    "Carbon Bank's theme; Clearance 3 shows the executive-band Candidates.",
  ),
  _recruiter(
    "act_5y4js6t8",
    "Vũ Đức Minh",
    CARBON_BANK,
    (),
    2,
    "Clearance 2: the same Requisitions with every Clearance 3 Candidate hidden.",
  ),
)
ADMINS = (
  AdminAccount(
    ActorId("act_8s3vn6q1"),
    "Đoàn Hữu Tín",
    SILICO,
    "Admin for Silico only: Requisitions, Client Pods and the screening queue.",
  ),
  AdminAccount(
    ActorId("act_2w7kd4m9"),
    "Mạc Thị Lan",
    CARBON_BANK,
    "Admin for Carbon Bank only: the same console, scoped to the other Tenant.",
  ),
)
# By the actor id string a sign-in form posts.
RECRUITER_ACCOUNTS = MappingProxyType(
  {account.recruiter.actor.value: account for account in RECRUITERS}
)
NAMES = MappingProxyType(
  {account.recruiter.actor: account.name for account in RECRUITERS}
  | {account.actor: account.name for account in ADMINS}
)
