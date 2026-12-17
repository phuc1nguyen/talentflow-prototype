# The local Postgres container `just db` runs; override them to run a second one beside it.
db_container := env("TALENTFLOW_DB_CONTAINER", "talentflow-db")
db_port := env("TALENTFLOW_DB_PORT", "55432")
local_app_url := "postgresql://talentflow_local:local@127.0.0.1:" + db_port + "/talentflow"
local_owner_url := "postgresql://talentflow_owner:owner@127.0.0.1:" + db_port + "/talentflow"

# list available recipes
default:
    @just --list

# --- local dev ---

# install dependencies into .venv, and the Chromium the frame layout check drives
sync:
    uv sync --locked
    uv run playwright install chromium

# serve the app on $PORT (default 8090) against $DATABASE_URL (default: `just db`'s), signing and verifying with `just token`'s keys
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    export DATABASE_URL="${DATABASE_URL:-{{local_app_url}}}"
    export RECRUITER_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys recruiter)"
    export GUEST_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys guest)"
    export ADMIN_TOKEN_KEYS="$(uv run --locked python scripts/dev_token.py keys admin)"
    export GUEST_SIGNING_KEY_PATH="${GUEST_SIGNING_KEY_PATH:-.keys/guest.pem}"
    export RECRUITER_SIGNING_KEY_PATH="${RECRUITER_SIGNING_KEY_PATH:-.keys/recruiter.pem}"
    export ADMIN_SIGNING_KEY_PATH="${ADMIN_SIGNING_KEY_PATH:-.keys/admin.pem}"
    exec uv run --locked talentflow

# sign a synthetic token: `just token recruiter ten_silico --actor act_2c7hn5q8 --pod pod_7p2m --clearance 2`, `just token admin ten_silico --actor act_8s3vn6q1`, `just token guest ten_silico shl_demo`
token *args:
    @uv run --locked python scripts/dev_token.py {{args}}

# start or reuse the local Postgres 16 container, with the owner and app logins and the database
db:
    #!/usr/bin/env bash
    set -euo pipefail
    if ! docker container inspect {{db_container}} >/dev/null 2>&1; then
      docker run -d --name {{db_container}} -e POSTGRES_PASSWORD=postgres \
        -p 127.0.0.1:{{db_port}}:5432 postgres:16 >/dev/null
    fi
    docker start {{db_container}} >/dev/null
    until docker exec {{db_container}} pg_isready -q -h 127.0.0.1 -U postgres; do sleep 0.5; done
    docker exec -i {{db_container}} psql -q -v ON_ERROR_STOP=1 -U postgres < scripts/local_db.sql
    echo "Postgres is up on 127.0.0.1:{{db_port}} in container {{db_container}}"

# migrate $MIGRATION_DATABASE_URL (default: `just db`'s) to the latest revision, logged in as the schema owner
migrate:
    MIGRATION_DATABASE_URL="${MIGRATION_DATABASE_URL:-{{local_owner_url}}}" uv run --locked alembic upgrade head

# insert or update the demo Client Pods, Requisitions, Rubrics and approved Shortlist in `just db`'s database
seed-demo:
    docker exec -i {{db_container}} psql -q -v ON_ERROR_STOP=1 -U postgres -d talentflow < scripts/seed_demo.sql
    DATABASE_URL="{{local_app_url}}" uv run --locked python scripts/seed_demo_shortlist.py

# run the Stage 04 worker against $DATABASE_URL (default: `just db`'s): `just worker --scope ten_silico:pod_7p2m:2`
worker *args:
    DATABASE_URL="${DATABASE_URL:-{{local_app_url}}}" uv run --locked talentflow --worker {{args}}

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

# score the golden set with the mock and rewrite evals/golden; `just eval --real` runs OpenRouter once, stopping before a call could take it past $0.25
eval *args:
    uv run --locked python scripts/golden_eval.py {{args}}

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
