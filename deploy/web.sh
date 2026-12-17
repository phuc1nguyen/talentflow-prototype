#!/bin/sh
# Serve the app the way `just dev` does, with the signing keys kept in the persistent .keys mount.
# The first start makes the keys; later starts reuse them, so sign-ins survive a redeploy.
set -eu
RECRUITER_TOKEN_KEYS="$(python scripts/dev_token.py keys recruiter)"
GUEST_TOKEN_KEYS="$(python scripts/dev_token.py keys guest)"
ADMIN_TOKEN_KEYS="$(python scripts/dev_token.py keys admin)"
export RECRUITER_TOKEN_KEYS GUEST_TOKEN_KEYS ADMIN_TOKEN_KEYS
export RECRUITER_SIGNING_KEY_PATH=.keys/recruiter.pem GUEST_SIGNING_KEY_PATH=.keys/guest.pem
export ADMIN_SIGNING_KEY_PATH=.keys/admin.pem
exec talentflow
