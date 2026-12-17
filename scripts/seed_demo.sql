-- The demo Client Pods, Requisitions and Rubrics the demo accounts and sample CVs fit, run as the
-- superuser by `just seed-demo` after `just migrate`. Running it again converges
-- the rows to these values.
INSERT INTO client_pods (id, tenant_id, name) VALUES
  ('pod_7p2m', 'ten_silico', 'Reference Pod'),
  ('pod_8v6n', 'ten_silico', 'Second Pod')
ON CONFLICT (id) DO UPDATE SET name = excluded.name;

INSERT INTO intake_requisitions (tenant_id, id, pod_id, title, policy_version, criteria)
SELECT tenant_id, id, pod_id, 'Case systems specialist', 'bp02-criteria-v1', '[
  {"key": "sql", "label": "SQL for case reconciliation", "points": 25, "span": "SQL joins for case reconciliation"},
  {"key": "queue", "label": "Async job queues", "points": 35, "span": "Hàng đợi bất đồng bộ / async job queue"},
  {"key": "audit", "label": "Audit trail reconciliation", "points": 25, "span": "Đối soát nhật ký / audit trail reconciliation"},
  {"key": "continuity", "label": "Disaster-recovery rehearsal", "points": 15, "span": "Disaster-recovery rehearsal"}
]'::jsonb
FROM (VALUES
  ('ten_silico', 'req_2c7hn5q8', 'pod_7p2m'),
  ('ten_silico', 'req_9k2mz7r6', 'pod_8v6n'),
  ('ten_carbon_bank', 'req_7w3vk2r9', NULL)
) AS demo (tenant_id, id, pod_id)
ON CONFLICT (tenant_id, id) DO UPDATE SET
  pod_id = excluded.pod_id,
  title = excluded.title,
  policy_version = excluded.policy_version,
  criteria = excluded.criteria;

-- One Rubric per demo Requisition (#25): each criterion is rated 1 to 5 against its anchors.
INSERT INTO scorecard_rubrics (tenant_id, id, revision, requisition_id, criteria)
SELECT tenant_id, 'rub_' || substr(requisition_id, 5), 1, requisition_id, '[
  {"key": "reconciliation", "label": "Case reconciliation", "anchors": [
    "Cannot say how two case records would be matched.",
    "Matches records by hand with no check for gaps.",
    "Matches records with SQL joins and spots obvious gaps.",
    "Explains joins, gaps and duplicates with a worked example.",
    "Designs a repeatable reconciliation others can audit."]},
  {"key": "queues", "label": "Async job queues", "anchors": [
    "Has not worked with background jobs.",
    "Has used a queue someone else set up.",
    "Can retry a failed job safely.",
    "Explains idempotent retries and dead letters.",
    "Has designed a queue that survives restarts and duplicates."]},
  {"key": "findings", "label": "Explaining findings to the client", "anchors": [
    "Findings are unclear or missing.",
    "States findings without evidence.",
    "States findings with some evidence.",
    "States findings with evidence and next steps.",
    "Tailors evidenced findings to the client''s decision."]}
]'::jsonb
FROM (VALUES
  ('ten_silico', 'req_2c7hn5q8'),
  ('ten_silico', 'req_9k2mz7r6'),
  ('ten_carbon_bank', 'req_7w3vk2r9')
) AS demo (tenant_id, requisition_id)
ON CONFLICT (tenant_id, id, revision) DO UPDATE SET
  requisition_id = excluded.requisition_id,
  criteria = excluded.criteria;
