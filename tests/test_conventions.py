"""Conventions every module follows, found by walking the package rather than from a list."""

import importlib
import pkgutil
import re
from enum import StrEnum
from pathlib import Path
from types import ModuleType

import grimp

import talentflow
import talentflow.core
import talentflow.tools

ROOT = Path(__file__).parents[1]
SNAKE_CASE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
TABLES = re.compile(r"talentflow\.adapters\.postgres\.(?P<module>\w+)\.tables")


def every_module() -> list[str]:
  return [
    module.name
    for module in pkgutil.walk_packages(talentflow.__path__, prefix="talentflow.")
    if module.name != "talentflow.__main__"
  ]


def every_str_enum() -> list[type[StrEnum]]:
  enums: dict[str, type[StrEnum]] = {}
  for name in every_module():
    for value in vars(importlib.import_module(name)).values():
      if isinstance(value, type) and issubclass(value, StrEnum) and value.__module__ == name:
        enums[f"{name}.{value.__qualname__}"] = value
  return list(enums.values())


def is_within(module: str, package: str) -> bool:
  return module == package or module.startswith(package + ".")


def subpackages(package: ModuleType) -> set[str]:
  return {module.name for module in pkgutil.iter_modules(package.__path__) if module.ispkg}


def code_owner_paths() -> set[str]:
  lines = (ROOT / ".github" / "CODEOWNERS").read_text().splitlines()
  return {line.split()[0] for line in lines if line.strip() and not line.startswith("#")}


def test_the_walk_finds_the_package_enums() -> None:
  assert "Band" in {enum.__name__ for enum in every_str_enum()}


def test_every_enum_value_is_lowercase_snake_case() -> None:
  offending = [
    f"{enum.__module__}.{enum.__qualname__}.{member.name} = {member.value!r}"
    for enum in every_str_enum()
    for member in enum
    if not SNAKE_CASE.fullmatch(member.value)
  ]

  assert offending == []


def test_a_modules_tables_are_imported_only_by_that_module() -> None:
  graph = grimp.build_graph("talentflow")

  offending = [
    f"{importer} imports {tables}"
    for tables in graph.modules
    if (match := TABLES.fullmatch(tables))
    for importer in graph.find_modules_that_directly_import(tables)
    if not is_within(importer, f"talentflow.adapters.postgres.{match['module']}")
  ]

  assert offending == []


def test_every_core_and_tools_package_has_code_owners() -> None:
  expected = {
    f"/src/{package.__name__.replace('.', '/')}/{name}/"
    for package in (talentflow.core, talentflow.tools)
    for name in subpackages(package)
  }

  assert expected - code_owner_paths() == set()
