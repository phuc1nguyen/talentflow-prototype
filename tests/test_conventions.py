"""Conventions every module follows, found by walking the package rather than from a list."""

import ast
import importlib
import pkgutil
import re
from enum import StrEnum
from pathlib import Path
from types import ModuleType

import codeowners
import grimp

import talentflow
import talentflow.core
import talentflow.lib

ROOT = Path(__file__).parents[1]
SNAKE_CASE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
TABLES = re.compile(r"talentflow\.adapters\.postgres\.(?P<module>\w+)\.tables")
SEAM = ROOT / "src" / "talentflow" / "adapters" / "postgres" / "__init__.py"
CONNECTING = frozenset(
  {"create_engine", "create_async_engine", "engine_from_config", "connect", "raw_connection"}
)
CONTEXT_SQL = (
  "set_config",
  "current_setting",
  "app.tenant_id",
  "app.pod_ids",
  "app.clearance",
  "app.shortlist_id",
  "app.assignment_id",
  "app.admin",
)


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
  return {rule.pattern for rule in codeowners.read()}


SHARED_KERNEL = {"identity", "tenancy", "telemetry"}


def owned_modules() -> dict[str, frozenset[str]]:
  """Each core or lib package outside the shared kernel, by name, with its code owners."""
  rules = codeowners.read()
  return {
    name: codeowners.owners_of(
      rules, f"src/{package.__name__.replace('.', '/')}/{name}/__init__.py"
    )
    for package in (talentflow.core, talentflow.lib)
    for name in subpackages(package)
    if name not in SHARED_KERNEL
  }


def module_of(file: Path) -> str:
  relative = file.relative_to(ROOT / "src") if file.is_relative_to(ROOT / "src") else file
  return ".".join(relative.with_suffix("").parts)


def imported_names(file: Path) -> set[str]:
  """Every dotted name a file imports, and each name imported from a module, resolving relative
  imports."""
  package = module_of(file).rsplit(".", 1)[0]
  names: set[str] = set()
  for node in ast.walk(ast.parse(file.read_text())):
    if isinstance(node, ast.Import):
      names.update(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
      base = node.module or ""
      if node.level:
        anchor = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
        base = f"{anchor}.{base}".rstrip(".")
      names.update([base, *(f"{base}.{alias.name}" for alias in node.names)])
  return names


def imported_modules(file: Path) -> set[str]:
  """Every core or lib package a file imports, by name."""
  found: set[str] = set()
  for name in imported_names(file):
    parts = name.split(".")
    if len(parts) >= 3 and parts[0] == "talentflow" and parts[1] in ("core", "lib"):
      found.add(parts[2])
  return found


def seam_bypasses(file: Path) -> list[str]:
  found: list[str] = []
  for node in ast.walk(ast.parse(file.read_text())):
    match node:
      case ast.Name(id=name) | ast.Attribute(attr=name) if name in CONNECTING:
        found.append(f"{file.relative_to(ROOT)}:{node.lineno} {name}")
      case ast.Constant(value=str(text)):
        found.extend(
          f"{file.relative_to(ROOT)}:{node.lineno} {needle}"
          for needle in CONTEXT_SQL
          if needle in text
        )
      case _:
        pass
  return found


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


def test_the_graph_finds_a_tables_module() -> None:
  assert any(TABLES.fullmatch(name) for name in grimp.build_graph("talentflow").modules)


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


def test_every_core_and_lib_package_has_code_owners() -> None:
  expected = {
    f"/src/{package.__name__.replace('.', '/')}/{name}/"
    for package in (talentflow.core, talentflow.lib)
    for name in subpackages(package)
  }

  assert expected - code_owner_paths() == set()


def test_every_code_owner_line_names_an_owner() -> None:
  assert [rule.pattern for rule in codeowners.read() if not rule.owners] == []


def test_the_walk_finds_the_owned_modules() -> None:
  assert {"intake", "screening", "sharing", "scorecards", "redaction"} <= owned_modules().keys()


def test_every_owned_module_owns_its_adapter_and_test_folders() -> None:
  rules = {rule.pattern: rule.owners for rule in codeowners.read()}

  offending = [
    f"CODEOWNERS needs `{pattern} {' '.join('@' + owner for owner in sorted(owners))}`"
    for name, owners in owned_modules().items()
    for pattern in (f"/src/talentflow/adapters/**/{name}/", f"/tests/{name}/")
    if rules.get(pattern) != owners
  ]

  assert offending == []


def test_a_file_that_imports_a_module_sits_in_that_modules_folder() -> None:
  rules = codeowners.read()
  owned = owned_modules()
  files = [*(ROOT / "src" / "talentflow").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]

  offending: list[str] = []
  for file in files:
    path = file.relative_to(ROOT).as_posix()
    if path.startswith(("src/talentflow/core/", "src/talentflow/lib/")):
      continue
    modules = sorted(imported_modules(file) & owned.keys())
    if not modules:
      continue
    expected = frozenset[str]().union(*(owned[name] for name in modules))
    if codeowners.owners_of(rules, path) != expected:
      offending.append(
        f"{path} imports {', '.join(modules)}, so it belongs under a `{modules[0]}/` folder"
      )

  assert offending == []


def test_the_walk_finds_the_seams_own_engine() -> None:
  assert any(found.endswith(" create_engine") for found in seam_bypasses(SEAM))


def test_only_the_database_seam_opens_a_connection_or_sets_context() -> None:
  offending = [
    found
    for file in (ROOT / "src" / "talentflow").rglob("*.py")
    if file != SEAM
    for found in seam_bypasses(file)
  ]

  assert offending == [], (
    "Take a `Database` and call `transaction(scope)`: only adapters/postgres/__init__.py opens a"
    " connection or names a context setting"
  )


SCRIPTS = frozenset(path.stem for path in (ROOT / "scripts").glob("*.py"))
COURSE_IDENTITY = "talentflow.adapters.identity.course"
SCRIPT_SUBJECTS = {
  "tests/identity/test_dev_token.py": {"dev_token"},
  "tests/screening/test_golden_cvs.py": {"golden_set", "make_golden_cvs"},
  "tests/screening/test_golden_eval.py": {"golden_eval", "golden_set"},
  "tests/screening/test_pdf_reader.py": {"make_reader_cvs"},
  "tests/test_bp09_bench_erp.py": {"bp09_bench_erp"},
  "tests/test_bp09_vn_paysync.py": {"bp09_vn_paysync"},
  "tests/test_check_owner_review.py": {"check_owner_review", "codeowners"},
  "tests/test_check_pr.py": {"check_pr"},
  "tests/test_conventions.py": {"codeowners"},
}


def test_the_walk_finds_the_scripts() -> None:
  assert {"dev_token", "check_pr"} <= SCRIPTS


def test_tests_take_synthetic_fixtures_from_support_not_scripts_or_the_course_identity() -> None:
  offending: set[str] = set()
  for file in (ROOT / "tests").rglob("*.py"):
    path = file.relative_to(ROOT).as_posix()
    for name in imported_names(file):
      script = name.split(".")[0]
      if script in SCRIPTS and script not in SCRIPT_SUBJECTS.get(path, set()):
        offending.add(f"{path} imports the {script} script")
      if name == COURSE_IDENTITY or name.startswith(f"{COURSE_IDENTITY}."):
        offending.add(f"{path} imports {COURSE_IDENTITY}")

  assert sorted(offending) == [], (
    "Take synthetic Tenants, Client Pods, actors and seeded rows from tests/support.py. A test"
    " imports a script only when that script is its subject, listed in SCRIPT_SUBJECTS"
  )


def test_the_local_course_identity_stays_deleted() -> None:
  leftovers = sorted(
    path.relative_to(ROOT).as_posix() for path in (ROOT / "src" / "talentflow").rglob("*course*")
  )

  assert leftovers == [], (
    "Recruiters sign in with a recruiter token in a cookie (#7); there are no local course actors"
  )
