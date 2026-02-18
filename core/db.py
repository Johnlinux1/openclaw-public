from __future__ import annotations

import os
import sqlite3
import json
import uuid
import datetime
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "../mission_control/mission.db")


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=10.0)
    c.execute("PRAGMA journal_mode=WAL;")
    c.execute("PRAGMA synchronous=NORMAL;")
    c.execute("PRAGMA foreign_keys=ON;")
    c.row_factory = sqlite3.Row
    return c


def create_task(user_request: str, owner_agent: str, priority: str = "P2", context: Optional[Dict[str, Any]] = None) -> str:
    if context is None:
        context = {}
    tid = str(uuid.uuid4())
    with conn() as c:
        c.execute(
            """INSERT INTO tasks (id, created_at, status, priority, owner_agent, user_request, context_json)
               VALUES (?, ?, 'NEW', ?, ?, ?, ?)""",
            (tid, utc_now(), priority, owner_agent, user_request, json.dumps(context)),
        )
        c.commit()
    return tid


def list_new_tasks_for(owner_agent: str, limit: int = 5) -> List[Dict[str, Any]]:
    with conn() as c:
        rows = c.execute(
            """SELECT id, owner_agent, priority, user_request, context_json
               FROM tasks
               WHERE status='NEW' AND owner_agent=?
               ORDER BY created_at ASC
               LIMIT ?""",
            (owner_agent, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def mark_task_done(task_id: str):
    with conn() as c:
        c.execute(
            "UPDATE tasks SET status='DONE', lease_expires_at=NULL WHERE id=?",
            (task_id,),
        )
        c.commit()


def add_deliverable(task_id: str, dtype: str, content: Any):
    did = str(uuid.uuid4())
    payload = json.dumps(content) if isinstance(content, (dict, list)) else str(content)
    with conn() as c:
        c.execute(
            "INSERT INTO deliverables (id, task_id, type, content, timestamp) VALUES (?, ?, ?, ?, ?)",
            (did, task_id, dtype, payload, utc_now()),
        )
        c.commit()


# Backward-compatible helper
def list_new_tasks():
    with conn() as c:
        rows = c.execute(
            "SELECT id, owner_agent, priority, user_request FROM tasks WHERE status='NEW' ORDER BY created_at ASC"
        ).fetchall()
    return [dict(r) for r in rows]


# --- v4.1 task lifecycle helpers (used by task_runner / specialists) ---

def _get_task_columns() -> set:
    """Return the set of column names in the tasks table (for forward/backward compatible SQL)."""
    with conn() as c:
        rows = c.execute("PRAGMA table_info(tasks)").fetchall()
    return {r[1] for r in rows}  # r[1] = name


def _update_task_columns_sql(set_map: Dict[str, Any], where_sql: str, where_params: tuple) -> int:
    """Update only columns that exist in the tasks table. Returns rowcount."""
    cols = _get_task_columns()
    filtered = {k: v for k, v in set_map.items() if k in cols}
    if not filtered:
        return 0

    set_clause = ", ".join([f"{k}=?" for k in filtered.keys()])
    params = tuple(filtered.values()) + where_params

    with conn() as c:
        cur = c.execute(f"UPDATE tasks SET {set_clause} {where_sql}", params)
        c.commit()
        return cur.rowcount


def claim_tasks(agent_name: str, limit: int = 5, lease_minutes: int = 20) -> List[Dict[str, Any]]:
    """Atomically claim NEW tasks for an agent.

    Transitions NEW -> ASSIGNED and returns only the rows actually claimed.
    This is robust to schema differences (it only updates lifecycle columns if they exist).
    """
    with conn() as c:
        c.execute("BEGIN IMMEDIATE")

        rows = c.execute(
            """SELECT id FROM tasks
               WHERE owner_agent=? AND status='NEW'
               ORDER BY
                 CASE priority
                   WHEN 'P0' THEN 0
                   WHEN 'P1' THEN 1
                   ELSE 2
                 END ASC,
                 created_at ASC
               LIMIT ?""",
            (agent_name, limit),
        ).fetchall()

        ids = [r["id"] for r in rows]
        if not ids:
            c.execute("COMMIT")
            return []

        now_ts = utc_now()
        lease_exp = (
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=lease_minutes)
        ).isoformat().replace("+00:00", "Z")

        # Update only columns that exist
        task_cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)").fetchall()}
        set_parts = ["status='ASSIGNED'"]
        params: List[Any] = []

        if "claimed_at" in task_cols:
            set_parts.append("claimed_at=?")
            params.append(now_ts)
        if "lease_expires_at" in task_cols:
            set_parts.append("lease_expires_at=?")
            params.append(lease_exp)
        if "attempts" in task_cols:
            set_parts.append("attempts=COALESCE(attempts,0)+1")

        placeholders = ",".join(["?"] * len(ids))
        params.extend(ids)
        params.append(agent_name)

        c.execute(
            f"""UPDATE tasks
                 SET {', '.join(set_parts)}
                 WHERE id IN ({placeholders})
                   AND status='NEW'
                   AND owner_agent=?""",
            tuple(params),
        )

        # Return the rows actually claimed. If claimed_at exists we can use it to filter.
        if "claimed_at" in task_cols:
            claimed = c.execute(
                f"""SELECT * FROM tasks
                     WHERE id IN ({placeholders})
                       AND status='ASSIGNED'
                       AND claimed_at=?""",
                tuple(ids) + (now_ts,),
            ).fetchall()
        else:
            claimed = c.execute(
                f"""SELECT * FROM tasks
                     WHERE id IN ({placeholders})
                       AND status='ASSIGNED'""",
                tuple(ids),
            ).fetchall()

        c.execute("COMMIT")
        return [dict(r) for r in claimed]


def start_task(task_id: str, extend_lease_minutes: int = 15) -> None:
    """Transition ASSIGNED -> IN_PROGRESS and optionally extend lease."""
    new_lease = (
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=extend_lease_minutes)
    ).isoformat().replace("+00:00", "Z")

    # Only update the columns that exist.
    updated = _update_task_columns_sql(
        {"status": "IN_PROGRESS", "lease_expires_at": new_lease},
        "WHERE id=? AND status='ASSIGNED'",
        (task_id,),
    )

    # If status column exists, enforce legal transition.
    if _get_task_columns().__contains__("status") and updated == 0:
        raise RuntimeError(f"Illegal transition: task {task_id} not in ASSIGNED state")


def complete_task(task_id: str, deliverable_type: str, content: Any) -> None:
    """Mark task DONE (from ASSIGNED/IN_PROGRESS) and attach a deliverable."""
    did = str(uuid.uuid4())
    payload = json.dumps(content) if isinstance(content, (dict, list)) else str(content)

    with conn() as c:
        c.execute("BEGIN IMMEDIATE")

        # Update task status; only set lease_expires_at NULL if column exists.
        task_cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)").fetchall()}
        set_parts = ["status='DONE'"]
        params: List[Any] = []
        if "lease_expires_at" in task_cols:
            set_parts.append("lease_expires_at=NULL")

        cur = c.execute(
            f"""UPDATE tasks
                 SET {', '.join(set_parts)}
                 WHERE id=? AND status IN ('ASSIGNED','IN_PROGRESS')""",
            (task_id,),
        )

        if cur.rowcount == 0:
            c.execute("ROLLBACK")
            raise RuntimeError(f"Illegal transition: task {task_id} not active")

        c.execute(
            "INSERT INTO deliverables (id, task_id, type, content, timestamp) VALUES (?, ?, ?, ?, ?)",
            (did, task_id, deliverable_type, payload, utc_now()),
        )

        c.execute("COMMIT")


def block_task(task_id: str, message: str) -> None:
    _update_task_columns_sql(
        {"status": "BLOCKED", "last_error": message, "lease_expires_at": None, "claimed_at": None},
        "WHERE id=?",
        (task_id,),
    )


def error_task(task_id: str, message: str) -> None:
    _update_task_columns_sql(
        {"status": "ERROR", "last_error": message, "lease_expires_at": None, "claimed_at": None},
        "WHERE id=?",
        (task_id,),
    )


def get_tasks_by_status(status: str) -> List[Dict[str, Any]]:
    with conn() as c:
        rows = c.execute("SELECT * FROM tasks WHERE status=? ORDER BY created_at ASC", (status,)).fetchall()
    return [dict(r) for r in rows]
