"""SQLite schema migrations."""

SCHEMA_VERSION = 16
REQUIRED_TABLES = {
    "schema_migrations", "sessions", "threads", "turns", "items", "events", "tool_calls",
    "workflows", "jobs", "artifacts", "blobs", "leases", "legacy_imports",
    "conversation_bindings", "conversation_turns",
    "workflow_runs_v3", "workflow_nodes_v3", "teams_v3", "team_messages_v3", "goals_v3",
    "monitors_v4", "monitor_events_v4", "channels_v4", "channel_events_v4",
    "automations_v4", "automation_runs_v4",
    "runtime_bridge_sessions_v5", "runtime_bridge_events_v5",
    "runtime_bridge_operations_v6",
    "plugin_packages_v7", "plugin_state_v7", "plugin_authorizations_v7", "plugin_events_v7",
    "async_hook_runs_v7",
    "async_hook_requests_v8",
    "decision_inbox_v9", "memory_facts_v9",
    "traces_v10", "trace_spans_v10",
    "workflow_cache_v11",
    "large_results_v12",
    "execution_outcomes_v13",
    "process_sessions_v15", "process_output_v15",
    "team_members_v16", "checkpoints_v16",
}

MIGRATION_1 = """
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, label TEXT NOT NULL, status TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}',
  outcome_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS threads(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  parent_id TEXT REFERENCES threads(id), status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns(
  id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(thread_id, sequence)
);
CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY, turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, type TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(turn_id, sequence)
);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, idempotency_key TEXT NOT NULL, type TEXT NOT NULL, message TEXT NOT NULL,
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(session_id, sequence), UNIQUE(session_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS tool_calls(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  turn_id TEXT, tool TEXT NOT NULL, status TEXT NOT NULL, request_json TEXT NOT NULL,
  result_json TEXT, idempotency_key TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(session_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS workflows(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  status TEXT NOT NULL, state_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, operation TEXT NOT NULL, status TEXT NOT NULL, command_json TEXT NOT NULL,
  cwd TEXT NOT NULL, pid INTEGER, started_at TEXT, updated_at TEXT NOT NULL, finished_at TEXT,
  returncode INTEGER, stdout TEXT NOT NULL DEFAULT '', stderr TEXT NOT NULL DEFAULT '',
  metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS artifacts(
  id TEXT PRIMARY KEY, session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE, blob_digest TEXT,
  path TEXT, media_type TEXT, provenance_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blobs(
  digest TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL, media_type TEXT, path TEXT NOT NULL,
  ref_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leases(
  resource TEXT PRIMARY KEY, owner TEXT NOT NULL, fencing_token INTEGER NOT NULL,
  expires_at REAL NOT NULL, heartbeat_at REAL NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS legacy_imports(
  source_path TEXT NOT NULL, content_hash TEXT NOT NULL, backup_path TEXT NOT NULL,
  imported_count INTEGER NOT NULL, imported_at TEXT NOT NULL,
  PRIMARY KEY(source_path, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_events_session_sequence ON events(session_id, sequence);
CREATE INDEX IF NOT EXISTS idx_jobs_status_updated ON jobs(status, updated_at);
"""

MIGRATION_2 = """
CREATE TABLE IF NOT EXISTS conversation_bindings(
  id TEXT PRIMARY KEY, host TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  native_session_id TEXT NOT NULL, native_response_id TEXT, parent_id TEXT REFERENCES conversation_bindings(id),
  inherited_through_sequence INTEGER, snapshot_json TEXT NOT NULL, status TEXT NOT NULL,
  active_turn_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversation_turns(
  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversation_bindings(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, native_turn_id TEXT NOT NULL, input_text TEXT NOT NULL, output_text TEXT NOT NULL,
  status TEXT NOT NULL, usage_json TEXT NOT NULL, request_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL, UNIQUE(conversation_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_conversation_turns_sequence
  ON conversation_turns(conversation_id, sequence);
"""

MIGRATIONS = {1: MIGRATION_1, 2: MIGRATION_2}

MIGRATION_3 = """
CREATE TABLE IF NOT EXISTS workflow_runs_v3(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL, graph_json TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_nodes_v3(
  run_id TEXT NOT NULL REFERENCES workflow_runs_v3(id) ON DELETE CASCADE, node_id TEXT NOT NULL,
  status TEXT NOT NULL, result_json TEXT, error TEXT, input_hash TEXT, updated_at TEXT NOT NULL,
  PRIMARY KEY(run_id,node_id)
);
CREATE TABLE IF NOT EXISTS teams_v3(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, lead TEXT NOT NULL, members_json TEXT NOT NULL,
  ownership_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS team_messages_v3(
  id TEXT PRIMARY KEY, team_id TEXT NOT NULL REFERENCES teams_v3(id) ON DELETE CASCADE,
  sender TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL, payload_json TEXT NOT NULL,
  kind TEXT NOT NULL, idempotency_key TEXT NOT NULL, acked_by_json TEXT NOT NULL,
  created_at TEXT NOT NULL, UNIQUE(team_id,idempotency_key)
);
CREATE TABLE IF NOT EXISTS goals_v3(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, objective TEXT NOT NULL, conditions_json TEXT NOT NULL,
  evidence_json TEXT NOT NULL, budget_json TEXT NOT NULL, usage_json TEXT NOT NULL, deadline TEXT,
  blocker_policy_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""

MIGRATIONS[3] = MIGRATION_3

MIGRATION_4 = """
CREATE TABLE IF NOT EXISTS monitors_v4(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, command_json TEXT NOT NULL, pid INTEGER,
  status TEXT NOT NULL, timeout_seconds REAL, reason TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_events_v4(
  id INTEGER PRIMARY KEY AUTOINCREMENT, monitor_id TEXT NOT NULL REFERENCES monitors_v4(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, line TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(monitor_id,sequence)
);
CREATE TABLE IF NOT EXISTS channels_v4(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, identity_json TEXT NOT NULL, pairing_json TEXT NOT NULL,
  next_offset INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS channel_events_v4(
  id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels_v4(id) ON DELETE CASCADE,
  event_id TEXT NOT NULL, sender TEXT NOT NULL, payload_json TEXT NOT NULL, offset INTEGER NOT NULL,
  acked INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
  UNIQUE(channel_id,event_id), UNIQUE(channel_id,offset)
);
CREATE TABLE IF NOT EXISTS automations_v4(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, trigger_json TEXT NOT NULL, next_run_at REAL NOT NULL,
  timezone TEXT NOT NULL, missed_run_policy TEXT NOT NULL, concurrency_policy TEXT NOT NULL,
  workflow_ref TEXT NOT NULL, active_run_id TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_runs_v4(
  id TEXT PRIMARY KEY, automation_id TEXT NOT NULL REFERENCES automations_v4(id) ON DELETE CASCADE,
  status TEXT NOT NULL, scheduled_at REAL NOT NULL, started_at REAL NOT NULL, finished_at REAL,
  created_at TEXT NOT NULL
);
"""

MIGRATIONS[4] = MIGRATION_4

MIGRATION_5 = """
CREATE TABLE IF NOT EXISTS runtime_bridge_sessions_v5(
  id TEXT PRIMARY KEY, native_id TEXT NOT NULL, host TEXT NOT NULL, thread_id TEXT NOT NULL,
  component TEXT NOT NULL, lineage_json TEXT NOT NULL, status TEXT NOT NULL,
  pending_question TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runtime_bridge_events_v5(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES runtime_bridge_sessions_v5(id) ON DELETE CASCADE,
  cursor INTEGER NOT NULL, type TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(session_id,cursor)
);
CREATE INDEX IF NOT EXISTS idx_runtime_bridge_events_cursor_v5
  ON runtime_bridge_events_v5(session_id,cursor);
"""

MIGRATIONS[5] = MIGRATION_5

MIGRATION_6 = """
CREATE TABLE IF NOT EXISTS runtime_bridge_operations_v6(
  session_id TEXT PRIMARY KEY REFERENCES runtime_bridge_sessions_v5(id) ON DELETE CASCADE,
  request_json TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0,
  owner TEXT, fencing_token INTEGER, worker_pid INTEGER,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runtime_bridge_operations_status_v6
  ON runtime_bridge_operations_v6(status,updated_at);
"""

MIGRATIONS[6] = MIGRATION_6

MIGRATION_7 = """
CREATE TABLE IF NOT EXISTS plugin_packages_v7(
  name TEXT NOT NULL, version TEXT NOT NULL, digest TEXT NOT NULL, source_json TEXT NOT NULL,
  dependencies_json TEXT NOT NULL, authorizations_json TEXT NOT NULL, installed_at TEXT NOT NULL,
  PRIMARY KEY(name,version)
);
CREATE TABLE IF NOT EXISTS plugin_state_v7(
  name TEXT PRIMARY KEY, current_version TEXT NOT NULL, rollback_version TEXT,
  enabled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plugin_authorizations_v7(
  name TEXT NOT NULL, authorization TEXT NOT NULL, status TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY(name,authorization)
);
CREATE TABLE IF NOT EXISTS plugin_events_v7(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, action TEXT NOT NULL,
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plugin_events_v7 ON plugin_events_v7(name,id);
CREATE TABLE IF NOT EXISTS async_hook_runs_v7(
  id TEXT PRIMARY KEY, event TEXT NOT NULL, event_id TEXT NOT NULL, correlation_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE, payload_json TEXT NOT NULL, status TEXT NOT NULL,
  result_json TEXT, reason TEXT, attempt INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_async_hook_status_v7 ON async_hook_runs_v7(status,updated_at);
"""

MIGRATIONS[7] = MIGRATION_7

MIGRATION_8 = """
CREATE TABLE IF NOT EXISTS async_hook_requests_v8(
  run_id TEXT PRIMARY KEY REFERENCES async_hook_runs_v7(id) ON DELETE CASCADE,
  request_json TEXT NOT NULL, launch_generation INTEGER NOT NULL DEFAULT 0,
  worker_pid INTEGER, worker_owner TEXT, fencing_token INTEGER,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""

MIGRATIONS[8] = MIGRATION_8

MIGRATION_9 = """
CREATE TABLE IF NOT EXISTS decision_inbox_v9(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
  prompt TEXT NOT NULL, options_json TEXT NOT NULL, status TEXT NOT NULL,
  answer_json TEXT, actor TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(session_id,idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_decision_inbox_v9
  ON decision_inbox_v9(session_id,status,created_at,id);
CREATE TABLE IF NOT EXISTS memory_facts_v9(
  id TEXT PRIMARY KEY, scope TEXT NOT NULL, scope_id TEXT NOT NULL, key TEXT NOT NULL,
  value_json TEXT NOT NULL, source TEXT NOT NULL, artifact_id TEXT,
  version INTEGER NOT NULL, forgotten INTEGER NOT NULL DEFAULT 0,
  promoted_from TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(scope,scope_id,key,version)
);
CREATE INDEX IF NOT EXISTS idx_memory_facts_v9
  ON memory_facts_v9(scope,scope_id,key,version DESC);
"""

MIGRATIONS[9] = MIGRATION_9

MIGRATION_10 = """
CREATE TABLE IF NOT EXISTS traces_v10(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, operation TEXT NOT NULL,
  root_span_id TEXT NOT NULL, attributes_json TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trace_spans_v10(
  id TEXT PRIMARY KEY, trace_id TEXT NOT NULL REFERENCES traces_v10(id) ON DELETE CASCADE,
  parent_span_id TEXT, sequence INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
  status TEXT NOT NULL, usage_json TEXT NOT NULL, cost_json TEXT NOT NULL,
  attributes_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(trace_id,sequence)
);
CREATE INDEX IF NOT EXISTS idx_trace_spans_v10 ON trace_spans_v10(trace_id,sequence);
"""

MIGRATIONS[10] = MIGRATION_10

MIGRATION_11 = """
CREATE TABLE IF NOT EXISTS workflow_cache_v11(
  input_hash TEXT PRIMARY KEY, result_json TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""

MIGRATIONS[11] = MIGRATION_11

MIGRATION_12 = """
CREATE TABLE IF NOT EXISTS large_results_v12(
  id TEXT PRIMARY KEY, digest TEXT NOT NULL REFERENCES blobs(digest),
  media_type TEXT NOT NULL, original_bytes INTEGER NOT NULL,
  item_count INTEGER, created_at TEXT NOT NULL
);
"""

MIGRATIONS[12] = MIGRATION_12

MIGRATION_13 = """
CREATE TABLE IF NOT EXISTS execution_outcomes_v13(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL, layer TEXT NOT NULL, idempotency_key TEXT NOT NULL,
  status TEXT NOT NULL, outcome_json TEXT, owner TEXT, owner_pid INTEGER,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(session_id,layer,idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_execution_outcomes_v13_session
  ON execution_outcomes_v13(session_id,updated_at,id);
"""

MIGRATIONS[13] = MIGRATION_13

MIGRATION_14 = """
ALTER TABLE events ADD COLUMN schema_version TEXT NOT NULL DEFAULT 'runtime-event/v1';
"""

MIGRATIONS[14] = MIGRATION_14

MIGRATION_15 = """
CREATE TABLE IF NOT EXISTS process_sessions_v15(
  id TEXT PRIMARY KEY, command_json TEXT NOT NULL, cwd TEXT NOT NULL,
  pid INTEGER, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS process_output_v15(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL REFERENCES process_sessions_v15(id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL, stream TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(session_id,sequence)
);
CREATE INDEX IF NOT EXISTS idx_process_output_v15_session
  ON process_output_v15(session_id,sequence);
"""

MIGRATIONS[15] = MIGRATION_15

MIGRATION_16 = """
CREATE TABLE IF NOT EXISTS team_members_v16(
  team_id TEXT NOT NULL REFERENCES teams_v3(id) ON DELETE CASCADE,
  member TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL,
  PRIMARY KEY(team_id,member)
);
CREATE TABLE IF NOT EXISTS checkpoints_v16(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  label TEXT NOT NULL, workspace TEXT NOT NULL, snapshot_json TEXT NOT NULL,
  status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_v16_session
  ON checkpoints_v16(session_id,created_at,id);
"""

MIGRATIONS[16] = MIGRATION_16
