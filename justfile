# list available recipes
default:
    @just --list

# --- local dev ---

# install dependencies into .venv, and the Chromium the frame layout check drives
sync:
    uv sync --locked
    uv run playwright install chromium

# serve the app on $PORT (default 8090) against $DATABASE_URL, signing and verifying with `just token`'s keys
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    export RECRUITER_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys recruiter)"
    export GUEST_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys guest)"
    export GUEST_SIGNING_KEY_PATH="${GUEST_SIGNING_KEY_PATH:-.keys/guest.pem}"
    export RECRUITER_SIGNING_KEY_PATH="${RECRUITER_SIGNING_KEY_PATH:-.keys/recruiter.pem}"
    exec uv run --locked talentflow

# sign a synthetic token: `just token recruiter ten_silico --actor act_2c7hn5q8 --pod pod_7p2m --clearance 2`, `just token guest ten_silico shl_demo`
token *args:
    @uv run --locked python scripts/dev_token.py {{args}}

# migrate $MIGRATION_DATABASE_URL to the latest revision, logged in as the schema owner
migrate:
    uv run --locked alembic upgrade head

# run the Stage 04 worker against $DATABASE_URL: `just worker --scope ten_silico:pod_7p2m:2`
worker *args:
    uv run --locked talentflow --worker {{args}}

# print the OpenAPI contract
openapi:
    @uv run talentflow --dump-openapi

# re-download the vendored htmx, failing unless it matches the pinned sha256
vendor-htmx:
    #!/usr/bin/env bash
    set -euo pipefail
    version=2.0.11
    sha256=d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717
    tmp=$(mktemp -d)
    trap 'rm -rf "$tmp"' EXIT
    curl -fsSL "https://registry.npmjs.org/htmx.org/-/htmx.org-$version.tgz" \
      | tar -xz -C "$tmp" package/dist/htmx.min.js
    echo "$sha256  $tmp/package/dist/htmx.min.js" | shasum -a 256 -c -
    cp "$tmp/package/dist/htmx.min.js" src/talentflow/adapters/http/static/htmx.min.js

# re-download the self-hosted web fonts and their OFL licenses into static/fonts
vendor-fonts:
    uv run python scripts/vendor_fonts.py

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
    uv run codespell src tests scripts migrations .github README.md GLOSSARY.md

# strict type-check
check:
    uv run pyright

# run the test suite
test:
    uv run pytest

# full quality gate
ci: fmt-check lint check test
