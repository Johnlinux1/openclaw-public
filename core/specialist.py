import os
import json
import uuid
import datetime
import sqlite3
from typing import Any, Dict, Optional, Tuple

import yaml

# NOTE:
# This module is responsible for turning a claimed TASK into a packet dropped into /inbox
# (which inbox_runner.py will later consume). It should NOT contain the inbox runner logic.

# core/ directory
CORE_DIR = os.path.dirname(os.path.abspath(__file__))
# repo root (openclaw/)
REPO_ROOT = os.path.dirname(CORE_DIR)

INBOX_DIR = os.path.join(REPO_ROOT, "inbox")
CONFIG_PATH = os.path.join(REPO_ROOT, "config.yaml")


def utc_now() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def load_config() -> Dict[str, Any]:
    """Best-effort config loader."""
    try:
        with open(CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


def ensure_inbox_dir() -> None:
    os.makedirs(INBOX_DIR, exist_ok=True)


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    """Write JSON atomically (tmp -> rename)."""
    tmp_path = path + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, path)


def _get_task_user_request(task_id: str) -> Optional[str]:
    """Best-effort lookup of the task's user_request text."""
    try:
        from core import db

        # Prefer db.conn() if available (returns sqlite3 connection with row_factory).
        if hasattr(db, "conn"):
            with db.conn() as c:
                row = c.execute("SELECT user_request FROM tasks WHERE id=?", (task_id,)).fetchone()
                if not row:
                    return None
                # sqlite3.Row supports both index and key access
                return row[0]

        # Fallback: open the db path relative to repo
        db_path = os.path.join(REPO_ROOT, "mission_control", "mission.db")
        c = sqlite3.connect(db_path)
        try:
            row = c.execute("SELECT user_request FROM tasks WHERE id=?", (task_id,)).fetchone()
            return row[0] if row else None
        finally:
            c.close()
    except Exception:
        return None


def dispatch_packet_for_task(
    task_id: str,
    *,
    owner_agent: str = "frontdesk",
    packet_type: str = "telegram_notification",
    payload: Optional[Dict[str, Any]] = None,
    correlation_id: Optional[str] = None,
) -> Tuple[str, str]:
    """Create a packet file in /inbox for a given task.

    Returns: (packet_id, packet_path)

    Packet format (v1-ish):
      {
        "packet_id": "uuid",
        "packet_type": "telegram_notification",
        "correlation_id": "...",
        "target_user": "SKY",
        "task_id": "...",
        "timestamp": "...Z",
        "payload": {...}
      }
    """
    if not task_id:
        raise ValueError("task_id is required")

    ensure_inbox_dir()

    cfg = load_config()
    user_cfg = cfg.get("user") or {}
    target_user = user_cfg.get("target_user")

    pid = str(uuid.uuid4())
    corr = correlation_id or task_id

    # Ensure payload is valid for the packet type.
    final_payload: Dict[str, Any]
    if payload is None:
        # Default: use the task's user_request as the message.
        msg = _get_task_user_request(task_id) or f"[specialist task={task_id[:8]}]"
        final_payload = {"text": msg}
    else:
        final_payload = dict(payload)
        # For telegram notifications, enforce a text field (schema requires it).
        if packet_type == "telegram_notification" and not final_payload.get("text"):
            msg = _get_task_user_request(task_id) or f"[specialist task={task_id[:8]}]"
            final_payload["text"] = msg

    body = {
        "packet_id": pid,
        "task_id": task_id,
        "packet_type": packet_type,
        "correlation_id": corr,
        "target_user": target_user,
        "timestamp": utc_now(),
        "payload": final_payload,
    }

    # filename uses full uuid to avoid collisions
    filename = f"{pid}.json"
    out_path = os.path.join(INBOX_DIR, filename)

    _atomic_write_json(out_path, body)

    # Best-effort deliverable log
    try:
        from core import db

        db.add_deliverable(
            task_id,
            "packet_dispatched",
            {
                "packet_id": pid,
                "packet_type": packet_type,
                "correlation_id": corr,
                "owner_agent": owner_agent,
                "path": out_path,
            },
        )
    except Exception:
        pass

    return pid, out_path


def _cli():
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m core.specialist <task_id> [text]")
        raise SystemExit(2)

    task_id = sys.argv[1]
    text = sys.argv[2] if len(sys.argv) > 2 else f"[specialist task={task_id[:8]}]"

    pid, path = dispatch_packet_for_task(
        task_id,
        payload={"text": text},
    )
    print(f"✅ dispatched packet {pid[:8]} -> {path}")


if __name__ == "__main__":
    _cli()
