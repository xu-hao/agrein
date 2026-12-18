-- SQLite dump of a topology.sqlite3 written by agrein 0.8.0 (the last release that
-- tracked delegation). tests/test_legacy_state.py loads it into a state directory
-- and runs the current CLI against it. Generated deterministically with the 0.8.0
-- CLI against an empty project, then dumped with sqlite3.Connection.iterdump():
--
--   agrein session register --host agy    --session-id legacy-coord    --role workstream-coordinator   --now 2026-12-10T09:00:00Z
--   agrein session register --host claude --session-id legacy-epic     --role epic-coordinator --epic '#58' --route-id route-111111111111 --worker-name epic-58 --parent-session-id legacy-coord   --now 2026-12-10T09:01:00Z
--   agrein session register --host codex  --session-id legacy-leaf     --role leaf-worker --epic '#58' --ticket '#60' --parent-session-id legacy-epic   --now 2026-12-10T09:02:00Z
--   agrein session register --host codex  --session-id legacy-reviewer --role reviewer --ticket '#60'   --now 2026-12-10T09:03:00Z
--   agrein session release  --host codex  --session-id legacy-reviewer --status completed   --now 2026-12-10T09:04:00Z
--   agrein epic register '#70' --single-ticket   --now 2026-12-10T09:05:00Z
--   agrein pre-plan   (leaf-worker for #58/#61 from claude:legacy-epic, decision dec-legacy-1)   --now 2026-12-10T09:06:00Z
--   agrein coord --host codex --prompt 'Coordinate the legacy workstream.' --no-attach   (baton default, generation 1)
--   agrein handoff --to agy --prompt 'Continue coordinating.' --reason 'legacy handoff'   (baton generation 2, previous host codex)
--
-- Rows: 4 sessions (3 active, 1 completed), 2 epics, 1 admitted planned_dispatches
-- row, the default baton at generation 2 (agy, pending_launch), and 2 handoffs.
BEGIN TRANSACTION;
CREATE TABLE coordinator_baton (
    workstream TEXT PRIMARY KEY DEFAULT 'default',
    generation INTEGER NOT NULL DEFAULT 1 CHECK (generation >= 1),
    host TEXT NOT NULL CHECK (host IN ('codex', 'claude', 'agy')),
    session_id TEXT,
    attach_id TEXT,
    launch_mode TEXT NOT NULL DEFAULT 'tmux' CHECK (launch_mode IN ('tmux', 'agy-ls', 'codex-queue', 'interactive', 'claude-bg')),
    status TEXT NOT NULL CHECK (status IN ('pending_launch', 'active', 'released')),
    pending_prompt TEXT,
    reason TEXT,
    previous_host TEXT CHECK (previous_host IS NULL OR previous_host IN ('codex', 'claude', 'agy')),
    previous_session_id TEXT,
    last_handoff_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO "coordinator_baton" VALUES('default',2,'agy',NULL,NULL,'tmux','pending_launch','Continue coordinating.','legacy handoff','codex',NULL,'2026-12-10T09:20:00Z','2026-12-10T09:10:00Z','2026-12-10T09:20:00Z');
CREATE TABLE coordinator_handoffs (
    handoff_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workstream TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation >= 1),
    from_host TEXT CHECK (from_host IS NULL OR from_host IN ('codex', 'claude', 'agy')),
    from_session_id TEXT,
    to_host TEXT NOT NULL CHECK (to_host IN ('codex', 'claude', 'agy')),
    to_session_id TEXT,
    trigger TEXT NOT NULL CHECK (trigger IN ('start', 'manual', 'low-credit', 'attach-override')),
    reason TEXT,
    created_at TEXT NOT NULL
);
INSERT INTO "coordinator_handoffs" VALUES(1,'default',1,NULL,NULL,'codex',NULL,'start',NULL,'2026-12-10T09:10:00Z');
INSERT INTO "coordinator_handoffs" VALUES(2,'default',2,'codex',NULL,'agy',NULL,'manual','legacy handoff','2026-12-10T09:20:00Z');
CREATE TABLE epics (
    epic TEXT PRIMARY KEY,
    multi_ticket INTEGER NOT NULL DEFAULT 1 CHECK (multi_ticket IN (0, 1)),
    registered_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO "epics" VALUES('#58',1,'claude:legacy-epic','2026-12-10T09:01:00Z','2026-12-10T09:01:00Z');
INSERT INTO "epics" VALUES('#70',0,'operator','2026-12-10T09:05:00Z','2026-12-10T09:05:00Z');
CREATE TABLE planned_dispatches (
    dispatch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id TEXT NOT NULL,
    host_agent TEXT NOT NULL CHECK (host_agent IN ('codex', 'claude', 'agy')),
    target_agent TEXT NOT NULL,
    owner_session_id TEXT,
    route_id TEXT,
    worker_name TEXT,
    child_role TEXT NOT NULL CHECK (child_role IN ('epic-coordinator', 'leaf-worker', 'reviewer')),
    epic TEXT,
    ticket TEXT,
    profile TEXT,
    replaces_route_id TEXT,
    handoff INTEGER NOT NULL DEFAULT 0 CHECK (handoff IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('admitted', 'bound', 'released')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
INSERT INTO "planned_dispatches" VALUES(1,'dec-legacy-1','claude','codex','legacy-epic',NULL,NULL,'leaf-worker','#58','#61',NULL,NULL,0,'admitted','2026-12-10T09:06:00Z','2026-12-10T09:06:00Z');
CREATE TABLE sessions (
    host TEXT NOT NULL CHECK (host IN ('codex', 'claude', 'agy')),
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('workstream-coordinator', 'epic-coordinator', 'leaf-worker', 'reviewer')),
    parent_session_id TEXT,
    route_id TEXT,
    worker_name TEXT,
    epic TEXT,
    ticket TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'released', 'completed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (host, session_id)
);
INSERT INTO "sessions" VALUES('agy','legacy-coord','workstream-coordinator',NULL,NULL,NULL,NULL,NULL,'active','2026-12-10T09:00:00Z','2026-12-10T09:00:00Z');
INSERT INTO "sessions" VALUES('claude','legacy-epic','epic-coordinator','legacy-coord','route-111111111111','epic-58','#58',NULL,'active','2026-12-10T09:01:00Z','2026-12-10T09:01:00Z');
INSERT INTO "sessions" VALUES('codex','legacy-leaf','leaf-worker','legacy-epic',NULL,NULL,'#58','#60','active','2026-12-10T09:02:00Z','2026-12-10T09:02:00Z');
INSERT INTO "sessions" VALUES('codex','legacy-reviewer','reviewer',NULL,NULL,NULL,NULL,'#60','completed','2026-12-10T09:03:00Z','2026-12-10T09:04:00Z');
CREATE INDEX idx_sessions_active_ticket
    ON sessions (status, role, ticket);
CREATE INDEX idx_sessions_active_epic
    ON sessions (status, role, epic);
CREATE INDEX idx_dispatches_active_ticket
    ON planned_dispatches (status, child_role, ticket);
CREATE INDEX idx_dispatches_active_epic
    ON planned_dispatches (status, child_role, epic);
CREATE UNIQUE INDEX idx_dispatches_lookup_key
    ON planned_dispatches (decision_id, host_agent, owner_session_id, created_at);
CREATE UNIQUE INDEX idx_dispatches_lookup_key_without_session
    ON planned_dispatches (decision_id, host_agent, created_at) WHERE owner_session_id IS NULL;
CREATE INDEX idx_coordinator_handoffs_workstream
    ON coordinator_handoffs (workstream, generation);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('planned_dispatches',1);
INSERT INTO "sqlite_sequence" VALUES('coordinator_handoffs',2);
COMMIT;
