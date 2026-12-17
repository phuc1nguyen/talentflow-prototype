"""Seed the demo's one approved Shortlist through the app login, so row-level security applies.

Run by `just seed-demo` after `scripts/seed_demo.sql`. Running it again changes nothing.
"""

import os

from talentflow.adapters.postgres import Database
from talentflow.adapters.postgres.shortlists.seed import seed_demo_shortlist

database = Database(os.environ["DATABASE_URL"])
try:
  seed_demo_shortlist(database)
finally:
  database.dispose()
