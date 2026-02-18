import os
import time
import json
import sqlite3
import uuid
import datetime
import hashlib
import yaml

from modules.notifier import TelegramNotifier

try:
    from jsonschema import validate, FormatChecker
    try:
        from jsonschema.exceptions import ValidationError
    except Exception:
        ValidationError = Exception
except Exception:
    validate = None
    FormatChecker = None
    ValidationError = Exception

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DIRS = {
    "inbox": os.path.join(BASE_DIR, "inbox"),
    "processing": os.path.join(BASE_DIR, "processing"),
    "processed": os.path.join(BASE_DIR, "processed"),
    "failed": os.path.join(BASE_DIR, "failed"),
    "schemas": os.path.join(BASE_DIR, "schemas"),
    "db_dir": os.path.join(BASE_DIR, "mission_control"),
}
DB_PATH = os.path.join(DIRS["db_dir"], "mission.db")
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")

print("🔧 inbox_runner module loaded")


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def ensure_dirs():
    for p in (DIRS["inbox"], DIRS["processing"], DIRS["processed"], DIRS["failed"], DIRS["schemas"], DIRS["db_dir"]):
        os.makedirs(p, exist_ok=True)


# --- CRASH RECOVERY: move stranded files from processing/ back to inbox/ ---
def recover_processing_to_inbox():
    """If the runner was stopped mid-file, files can be stranded in processing/.
    On startup, move them back to inbox/ so they get processed."""
    proc_dir = DIRS["processing"]
    inbox_dir = DIRS["inbox"]
    stranded = [f for f in os.listdir(proc_dir) if f.endswith(".json")]
    if not stranded:
        return

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
    print(f"🛟 recovery: found {len(stranded)} stranded file(s) in processing/. Moving back to inbox/ ...")

    for name in stranded:
        src = os.path.join(proc_dir, name)
        dst = os.path.join(inbox_dir, name)
        if os.path.exists(dst):
            root, ext = os.path.splitext(name)
            dst = os.path.join(inbox_dir, f"{root}.recovered.{stamp}{ext}")
        try:
            os.rename(src, dst)
        except Exception as e:
            print(f"⚠️ recovery: could not move {name}: {e}")


def stable_invalid_packet_id(file_path: str) -> str:
    try:
        with open(file_path, "rb") as f:
            b = f.read()
        return "invalid_" + hashlib.sha256(b).hexdigest()[:16]
    except Exception:
        return "invalid_" + hashlib.sha256(("READ_FAIL:" + str(file_path)).encode("utf-8")).hexdigest()[:16]


def db_conn():
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def db_try_claim_packet(packet_id: str, correlation_id: str, packet_type: str) -> bool:
    conn = db_conn()
    try:
        now = utc_now()
        conn.execute(
            """INSERT INTO processed_packets
               (packet_id, first_seen_ts, packet_type, correlation_id, status, last_update_ts)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (packet_id, now, packet_type, correlation_id, "processing", now),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def db_update_status(packet_id: str, status: str):
    conn = db_conn()
    try:
        conn.execute(
            "UPDATE processed_packets SET status=?, last_update_ts=? WHERE packet_id=?",
            (status, utc_now(), packet_id),
        )
        conn.commit()
    finally:
        conn.close()


def load_schema(name: str):
    path = os.path.join(DIRS["schemas"], name)
    with open(path, "r") as f:
        return json.load(f)


def validate_packet(packet: dict, target_user=None):
    if validate is None:
        return

    base = load_schema("packet_v1.json")
    validate(instance=packet, schema=base, format_checker=FormatChecker())

    if target_user is not None:
        if packet.get("target_user") != target_user:
            raise ValueError(f"Invalid target_user: {packet.get('target_user')} (expected {target_user})")

    p_type = packet["packet_type"]
    mapping = {
        "telegram_notification": "telegram_notification.json",
    }
    if p_type not in mapping:
        raise ValueError("Unknown packet_type: " + str(p_type))

    payload_schema = load_schema(mapping[p_type])
    validate(instance=packet["payload"], schema=payload_schema, format_checker=FormatChecker())


def task_exists(task_id: str) -> bool:
    """Return True if task_id exists in tasks table (prevents FK failures)."""
    if not task_id:
        return False
    try:
        conn = db_conn()
        try:
            row = conn.execute("SELECT 1 FROM tasks WHERE id=? LIMIT 1", (task_id,)).fetchone()
            return row is not None
        finally:
            conn.close()
    except Exception:
        return False


def db_add_deliverable(task_id: str, dtype: str, content):
    """Insert a deliverable row tied to task_id. Best-effort; only logs when the task exists."""
    try:
        if not task_id or not task_exists(task_id):
            return
        payload = json.dumps(content) if isinstance(content, (dict, list)) else str(content)
        conn = db_conn()
        try:
            conn.execute(
                "INSERT INTO deliverables (id, task_id, type, content, timestamp) VALUES (?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), task_id, dtype, payload, utc_now()),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        # keep runner resilient; deliverables are observational
        return


# --- Task status helpers ---
def db_mark_task_done_best_effort(task_id: str, packet_id: str = None):
    """Best-effort: mark task DONE after a packet executes successfully.

    We do NOT require the task to be in a specific state because terminals/processes may restart.
    """
    if not task_id or not task_exists(task_id):
        return

    conn = None
    try:
        conn = db_conn()
        # Prefer a rich update when optional columns exist
        try:
            conn.execute(
                """UPDATE tasks
                   SET status='DONE', lease_expires_at=NULL
                   WHERE id=?""",
                (task_id,),
            )
        except Exception:
            # Minimal schema fallback
            conn.execute("UPDATE tasks SET status='DONE' WHERE id=?", (task_id,))
        conn.commit()
    except Exception:
        return
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass


def db_mark_task_error_best_effort(task_id: str, message: str):
    """Best-effort: mark task ERROR after a packet fails."""
    if not task_id or not task_exists(task_id):
        return

    conn = None
    try:
        conn = db_conn()
        # Try a "rich" update first (if columns exist)
        try:
            conn.execute(
                """UPDATE tasks
                   SET status='ERROR', last_error=?, lease_expires_at=NULL
                   WHERE id=?""",
                (message, task_id),
            )
        except Exception:
            # Fallback: only update status
            conn.execute(
                "UPDATE tasks SET status='ERROR' WHERE id=?",
                (task_id,),
            )
        conn.commit()
    except Exception:
        return
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass


def process_one(filename: str, notifier: TelegramNotifier, target_user=None):
    inbox_path = os.path.join(DIRS["inbox"], filename)
    proc_path = os.path.join(DIRS["processing"], filename)
    done_path = os.path.join(DIRS["processed"], filename)
    fail_path = os.path.join(DIRS["failed"], filename)

    try:
        os.rename(inbox_path, proc_path)
    except OSError:
        return

    packet = None
    try:
        with open(proc_path, "r") as f:
            packet = json.load(f)

        if "packet_id" not in packet:
            packet["packet_id"] = str(uuid.uuid4())

        # Extract task_id early so validation failures can still be attributed to the task.
        task_id = packet.get("task_id") if isinstance(packet, dict) else None

        validate_packet(packet, target_user=target_user)

        pid = packet["packet_id"]
        p_type = packet["packet_type"]
        corr = packet.get("correlation_id") or "unknown"

        claimed = db_try_claim_packet(pid, corr, p_type)
        if not claimed:
            db_add_deliverable(
                task_id,
                "packet_deduped",
                {"packet_id": pid, "packet_type": p_type, "correlation_id": corr, "file": filename},
            )
            os.rename(proc_path, done_path)
            print(f"🟡 {filename} -> DEDUPED (packet_id={pid[:8]})")
            return

        db_add_deliverable(
            task_id,
            "packet_received",
            {"packet_id": pid, "packet_type": p_type, "correlation_id": corr, "file": filename},
        )

        if p_type == "telegram_notification":
            notifier.send_message(packet["payload"]["text"])

        db_update_status(pid, "success")
        db_add_deliverable(
            task_id,
            "packet_executed",
            {"packet_id": pid, "packet_type": p_type, "correlation_id": corr, "status": "success"},
        )
        # If this packet came from a task, close the loop: mark task DONE.
        db_mark_task_done_best_effort(task_id, packet_id=pid)
        os.rename(proc_path, done_path)
        if task_id:
            print(f"✅ {filename} -> SUCCESS (packet_id={pid[:8]}, type={p_type}, task={str(task_id)[:8]})")
        else:
            print(f"✅ {filename} -> SUCCESS (packet_id={pid[:8]}, type={p_type})")

    except Exception as e:
        pid = None
        task_id = None
        try:
            if isinstance(packet, dict):
                pid = packet.get("packet_id")
                corr = packet.get("correlation_id")
                task_id = packet.get("task_id")
        except Exception:
            pass
        if not pid:
            pid = stable_invalid_packet_id(proc_path)

        # Ensure a row exists in processed_packets for observability.
        best_corr = "unknown"
        best_type = "unknown"
        try:
            if isinstance(packet, dict):
                best_corr = packet.get("correlation_id") or best_corr
                best_type = packet.get("packet_type") or best_type
        except Exception:
            pass

        try:
            db_try_claim_packet(pid, best_corr, best_type)
        except Exception:
            pass
        # classify failures: schema/validation vs runtime
        status = "failed"
        if isinstance(e, ValidationError) or "Failed validating" in str(e) or str(e).startswith("Invalid target_user"):
            status = "validation_failed"

        try:
            db_update_status(pid, status)
        except Exception:
            pass

        db_add_deliverable(
            task_id,
            "packet_failed" if status == "failed" else "packet_validation_failed",
            {
                "task_id": task_id,
                "packet_id": pid,
                "packet_type": (packet.get("packet_type") if isinstance(packet, dict) else None),
                "correlation_id": (packet.get("correlation_id") if isinstance(packet, dict) else None),
                "error": str(e),
                "file": filename,
                "status": status,
            },
        )

        # If this packet came from a task, mark the task ERROR (best-effort).
        db_mark_task_error_best_effort(task_id, message=str(e))

        try:
            os.rename(proc_path, fail_path)
        except Exception:
            pass

        print(f"❌ {filename} -> FAILED ({e})")


def main():
    print("🔧 inbox_runner __main__ entry")
    ensure_dirs()
    recover_processing_to_inbox()

    with open(CONFIG_PATH, "r") as f:
        config = yaml.safe_load(f) or {}

    policy = config.get("policy") or {}
    user_cfg = config.get("user") or {}

    poll = float(policy.get("runner_poll_interval", 0.5))
    dry_run = bool(policy.get("dry_run", True))
    chat_id = user_cfg.get("telegram_chat_id", None)
    target_user = user_cfg.get("target_user", None)

    notifier = TelegramNotifier(chat_id=chat_id, dry_run=dry_run)

    print(f"🟢 inbox_runner started. Watching inbox/ ... dry_run={dry_run} poll={poll}s target_user={target_user} (Ctrl+C to stop)")

    while True:
        files = [f for f in os.listdir(DIRS["inbox"]) if f.endswith(".json")]
        for f in files:
            process_one(f, notifier, target_user=target_user)
        time.sleep(poll)


if __name__ == "__main__":
    main()
