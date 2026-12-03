# list available recipes
default:
    @just --list

# --- local dev ---

# install dependencies into .venv
sync:
    uv sync --locked

# run the service on $PORT (default 8090)
dev:
    uv run talentflow

# print the OpenAPI contract
openapi:
    @uv run talentflow --dump-openapi

# --- quality ---

# format the code
fmt:
    uv run ruff format .

# verify formatting (CI)
fmt-check:
    uv run ruff format --check .

# lint, enforce the import contracts, and check American spelling
lint:
    uv run ruff check .
    uv run lint-imports
    uv run codespell src tests scripts .github README.md GLOSSARY.md

# strict type-check
check:
    uv run pyright

# run the test suite
test:
    uv run pytest

# full quality gate
ci: fmt-check lint check test
