# list available recipes
default:
    @just --list

# --- local dev ---

# install dependencies into .venv
sync:
    uv sync --locked

# run the service on $PORT (default 8090), verifying tokens signed by `just token`
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    export RECRUITER_TOKEN_KEYS="$(uv run python scripts/dev_token.py keys recruiter)"
    export GUEST_TOKEN_KEYS="$(uv run python scripts/dev_token.py keys guest)"
    uv run talentflow

# sign a dev token: `just token recruiter ten_silico --pod pod_alpha --clearance 2`, `just token guest ten_silico shl_demo`
token *args:
    @uv run python scripts/dev_token.py {{args}}

# migrate $MIGRATION_DATABASE_URL to the latest revision, logged in as the schema owner
migrate:
    uv run --locked python scripts/local_demo_db.py migrate

# start or reuse a synthetic Postgres 16 profile on a loopback port
db-up profile="demo":
    uv run --locked python scripts/local_demo_db.py up {{quote(profile)}}

# erase only the explicitly named synthetic Docker profile
db-reset profile:
    uv run --locked python scripts/local_demo_db.py reset {{quote(profile)}}

# prepare the base synthetic runtime with an empty approved Shortlist projection
seed-demo:
    uv run --locked python scripts/local_demo_db.py seed-demo

# prepare the initial Stage 05 projections
seed-stage05:
    uv run --locked python scripts/local_demo_db.py seed-stage05

# explicitly approve the replacement fixture for a separate rehearsal
seed-stage05-replacement:
    uv run --locked python scripts/local_demo_db.py seed-stage05 --replacement

# install only the separate Carbon Bank publication control projection
seed-stage05-carbon:
    uv run --locked python scripts/local_demo_db.py seed-stage05 --carbon-control

# install the completed Carbon Bank interview and its two fixed assignments
seed-stage07:
    uv run --locked python scripts/local_demo_db.py seed-stage07

# serve the opt-in loopback demo with the Stage 04 worker; sign-in codes are written to the local key directory
demo:
    #!/usr/bin/env bash
    set -euo pipefail
    export LOCAL_DEMO_MODE=true HOST=127.0.0.1
    export RECRUITER_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys recruiter)"
    export GUEST_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys guest)"
    export GUEST_SIGNING_KEY_PATH="${GUEST_SIGNING_KEY_PATH:-.keys/guest.pem}"
    exec uv run --locked python scripts/demo_launcher.py

# poll one or more explicit synthetic Stage 04 worker scopes with the app login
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
