# Artifact 10 standalone simulators

Bench ERP and VN-PaySync run as separate local HTTP processes. They use only synthetic
fixtures and require no database, credentials, or TalentFlow process.

## Start

From the repository root, install the locked dependencies with `just sync`. Run one command
in each of two terminals and leave both running while you send the example requests. Stop
each with Ctrl-C when finished.

```sh
uv run --locked uvicorn scripts.bp09_bench_erp:app --host 127.0.0.1 --port 8909 --no-proxy-headers --no-access-log
```

```sh
uv run --locked uvicorn scripts.bp09_vn_paysync:app --host 127.0.0.1 --port 8910 --no-proxy-headers --no-access-log
```

Both services use fixture version `bp09-fixtures-v1.0.0` and fixture time
`2026-12-14T02:00:00Z` (09:00 in Vietnam). All IDs, timestamps, skills and window rules below
are assumptions for this demo. The examples show HTTP 200 response bodies.

## Bench ERP

Read the assignment scheduled to roll off 21 days after the fixture time.

```sh
curl -fsS 'http://127.0.0.1:8909/roll-offs'
```

```json
{
  "fixture_time": "2026-12-14T02:00:00Z",
  "roll_offs": [
    {
      "assignment_id": "assignment_fixture_01",
      "consultant_id": "consultant_fixture_01",
      "origin_pod_id": "pod_fixture_01",
      "skills": ["Python", "SQL"],
      "rolls_off_at": "2027-01-04T02:00:00Z"
    }
  ]
}
```

Submit the known synthetic placement for that assignment.

```sh
curl -fsS 'http://127.0.0.1:8909/placements' \
  -H 'Content-Type: application/json' \
  -d '{"assignment_id":"assignment_fixture_01","placement_id":"placement_fixture_01"}'
```

```json
{
  "assignment_id": "assignment_fixture_01",
  "placement_id": "placement_fixture_01",
  "receipt_id": "receipt_fixture_01",
  "received_at": "2026-12-14T02:00:00Z"
}
```

Retries return the same fixture receipt. Unknown assignment or placement IDs return HTTP 404.
The receipt is generated on demand. Signed webhooks and durable recording are outside this
fixture contract.

## VN-PaySync

The fixture window lasts 48 hours. The start is included and the end is excluded. Omitting
`at` uses the fixture time. Supply a timestamp with `Z` or an explicit offset. To pass an
offset containing `+` with curl, use `--get --data-urlencode`. The response uses UTC.

Check a time inside the lock window.

```sh
curl -fsS 'http://127.0.0.1:8910/lock-calendar?at=2026-12-14T02:00:00Z'
```

```json
{
  "fixture_time": "2026-12-14T02:00:00Z",
  "at": "2026-12-14T02:00:00Z",
  "lock_start": "2026-12-13T02:00:00Z",
  "lock_end": "2026-12-15T02:00:00Z",
  "is_payroll_locked": true
}
```

Check the end of the window, when the lock has expired.

```sh
curl -fsS 'http://127.0.0.1:8910/lock-calendar?at=2026-12-15T02:00:00Z'
```

```json
{
  "fixture_time": "2026-12-14T02:00:00Z",
  "at": "2026-12-15T02:00:00Z",
  "lock_start": "2026-12-13T02:00:00Z",
  "lock_end": "2026-12-15T02:00:00Z",
  "is_payroll_locked": false
}
```

## Smoke check

Run the four requests against the two listeners and compare the JSON with the examples.
For an automated check of those responses, retries, lock boundaries and validation, run
the focused HTTP tests from the repository root. These tests start their own HTTP clients
and can run with the listeners stopped.

```sh
uv run --locked pytest -q tests/test_bp09_bench_erp.py tests/test_bp09_vn_paysync.py
```

This replay demonstrates the two standalone mocks. The TalentFlow app, its database
and the Stage 04 evaluator run independently.
