# Deploy to Dokku

The repo deploys to a Dokku host as one app with two processes from the [Procfile](../Procfile): `web` serves the pages and `worker` screens CVs for every demo account's scope. Every deploy migrates the database first ([app.json](../app.json)'s predeploy). Synthetic data only, as everywhere else.

The commands below use the app name `talentflow` and the service `talentflow-db`. `$HOST` is your Dokku host; run `dokku` commands on it, or as `ssh dokku@$HOST <command>`.

## Why the setup has more steps than `postgres:link`

- `postgres:link` sets `DATABASE_URL` to the superuser, and a superuser skips row-level security. The setup replaces it with `talentflow_web`, a member of `talentflow_app`, so every tenant policy applies. Migrations log in as `talentflow_owner`, as in [scripts/local_db.sql](../scripts/local_db.sql). Linking or unlinking again resets `DATABASE_URL` to the superuser, so set it back afterward.
- The sign-in cookie is `Secure` on any host but localhost, so the app needs HTTPS.
- `web` and `worker` run in separate containers and share the Events console's file, so `.data` is a mounted directory. The token signing keys live in a mounted `.keys` too, made on the first start, so sign-ins survive redeploys.

## First deploy

On the host, once (needs the [postgres](https://github.com/dokku/dokku-postgres) and [letsencrypt](https://github.com/dokku/dokku-letsencrypt) plugins):

```sh
dokku apps:create talentflow
dokku postgres:create talentflow-db --image-version 16
dokku postgres:link talentflow-db talentflow --no-restart
dokku domains:set talentflow talentflow.example.com
dokku ports:set talentflow http:80:5000
dokku storage:ensure-directory talentflow-data
dokku storage:ensure-directory talentflow-keys
dokku storage:mount talentflow /var/lib/dokku/data/storage/talentflow-data:/app/.data
dokku storage:mount talentflow /var/lib/dokku/data/storage/talentflow-keys:/app/.keys
```

The link puts the app on the database's network. The storage directories belong to uid 32767, the user the image runs as.

From your machine, create the two logins in the service's database, `talentflow_db`, and replace the linked superuser URL:

```sh
OWNER_PW=$(openssl rand -hex 24) WEB_PW=$(openssl rand -hex 24)
{ echo "\\set ON_ERROR_STOP 1"; echo "\\set owner_password '$OWNER_PW'"; echo "\\set app_password '$WEB_PW'"; cat deploy/roles.sql; } \
  | ssh dokku@$HOST postgres:connect talentflow-db
DB=dokku-postgres-talentflow-db:5432/talentflow_db
ssh dokku@$HOST config:set --no-restart talentflow \
  MIGRATION_DATABASE_URL=postgresql://talentflow_owner:$OWNER_PW@$DB \
  DATABASE_URL=postgresql://talentflow_web:$WEB_PW@$DB
unset OWNER_PW WEB_PW
```

Deploy, seed the demo data, start the worker and turn on HTTPS:

```sh
git remote add dokku dokku@$HOST:talentflow
git push dokku HEAD:main
ssh dokku@$HOST postgres:connect talentflow-db < scripts/seed_demo.sql
ssh dokku@$HOST run talentflow python scripts/seed_demo_shortlist.py
ssh dokku@$HOST ps:scale talentflow web=1 worker=1
ssh dokku@$HOST letsencrypt:set talentflow email you@example.com
ssh dokku@$HOST letsencrypt:enable talentflow
```

Open `https://<domain>/sign-in` and pick a demo account.

## Later deploys

`git push dokku HEAD:main` builds, migrates and restarts both processes. Run the two seed commands again only after they change.

## Optional: a real model

```sh
ssh dokku@$HOST config:set talentflow OPENROUTER_API_KEY=... OPENROUTER_SPEND_LIMIT_USD=1.00
```

Unset it to go back to the mock. The spend limit counts from each worker start, so every deploy or restart allows another full limit; set a credit limit on the key in OpenRouter to cap the total, since anyone with the URL can pick a demo account. [ADR 0006](adr/0006-openrouter-for-demos.md) lists the guardrails; they hold on the host as they do locally.
