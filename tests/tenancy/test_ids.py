"""Stored ids: one shape for the database, the token claim and the telemetry `Ref`."""

import pytest

from talentflow.core.telemetry import Ref
from talentflow.core.tenancy import ClientPodId, ShortlistId, TenantId


def test_a_stored_id_is_its_own_telemetry_ref() -> None:
  assert TenantId("ten_silico").ref == Ref("ten_silico")


@pytest.mark.parametrize(
  ("kind", "value"),
  [(TenantId, "pod_alpha"), (ClientPodId, "ten_silico"), (ShortlistId, "silico"), (TenantId, "")],
)
def test_a_stored_id_of_another_kind_is_refused(
  kind: type[TenantId | ClientPodId | ShortlistId], value: str
) -> None:
  with pytest.raises(ValueError):
    kind(value)
