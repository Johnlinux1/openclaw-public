-- OpenClaw v4.1 minimal schema (Tasks + Deliverables + Processed Packets)
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEW',     -- NEW, ASSIGNED, IN_PROGRESS, BLOCKED, DONE, ERROR
    priority TEXT DEFAULT 'P2',             -- P0, P1, P2
    owner_agent TEXT NOT NULL,              -- frontdesk, scheduler, finance_guard, etc
    user_request TEXT,
    context_json TEXT,
    due_at TEXT,

    claimed_at TEXT,
    lease_expires_at TEXT,
    last_error TEXT,
    attempts INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS deliverables (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    type TEXT NOT NULL,
    content TEXT,
    timestamp TEXT NOT NULL,
    FOREIGN KEY(task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS processed_packets (
    packet_id TEXT PRIMARY KEY,
    first_seen_ts TEXT NOT NULL,
    packet_type TEXT NOT NULL,
    correlation_id TEXT,
    status TEXT NOT NULL,
    last_update_ts TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_claim ON tasks(owner_agent, status, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_lease ON tasks(lease_expires_at) WHERE status IN ('ASSIGNED','IN_PROGRESS');
CREATE INDEX IF NOT EXISTS idx_processed_packets_status ON processed_packets(status);
CREATE INDEX IF NOT EXISTS idx_deliverables_task ON deliverables(task_id, timestamp);
