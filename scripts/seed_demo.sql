-- The demo Client Pods and Requisitions the demo accounts and sample CVs fit, run as the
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
