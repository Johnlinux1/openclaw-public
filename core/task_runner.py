import os
import time

from core import db
from core.specialist import dispatch_packet_for_task

# Default agent that this runner works for.
# You can override at runtime:  OC_AGENT=frontdesk python -u -m core.task_runner
AGENT = os.environ.get("OC_AGENT", "frontdesk")

# Poll interval (seconds). Override: OC_POLL=0.5
try:
    POLL = float(os.environ.get("OC_POLL", "1.0"))
except Exception:
    POLL = 1.0

# How often to run lease cleanup (seconds). Override: OC_LEASE_CLEANUP_EVERY=15
try:
    LEASE_CLEANUP_EVERY = float(os.environ.get("OC_LEASE_CLEANUP_EVERY", "15"))
except Exception:
    LEASE_CLEANUP_EVERY = 15.0


def _best_effort_lease_cleanup():
    """If db exposes lease cleanup, run it without ever crashing the runner."""
    fn = getattr(db, "reset_expired_leases", None)
    if callable(fn):
        try:
            fn()
        except Exception:
            # Never let maintenance kill the loop.
            pass


def main():
    print(f"🟢 task_runner started for agent={AGENT} poll={POLL}s (Ctrl+C to stop)")

    last_cleanup = 0.0

    try:
        while True:
            now = time.time()
            if now - last_cleanup >= LEASE_CLEANUP_EVERY:
                _best_effort_lease_cleanup()
                last_cleanup = now

            tasks = db.claim_tasks(agent_name=AGENT, limit=5)
            for t in tasks:
                task_id = t["id"] if isinstance(t, dict) else t["id"]

                # Mark IN_PROGRESS (and extend lease) before we dispatch.
                # If your db.py doesn't enforce this transition yet, this still keeps intent clear.
                start_fn = getattr(db, "start_task", None)
                if callable(start_fn):
                    try:
                        start_fn(task_id)
                    except Exception:
                        # If transition fails, skip dispatch to avoid duplicate side-effects.
                        continue

                try:
                    dispatch_packet_for_task(task_id)
                    print(f"✅ dispatched packet for task {task_id[:8]}")
                except Exception as e:
                    # Best effort: mark task ERROR so it doesn't get stuck.
                    err_fn = getattr(db, "error_task", None)
                    if callable(err_fn):
                        try:
                            err_fn(task_id, f"dispatch_failed: {e}")
                        except Exception:
                            pass
                    print(f"❌ dispatch failed for task {task_id[:8]}: {e}")

            time.sleep(POLL)

    except KeyboardInterrupt:
        print("\n🛑 task_runner stopped")


if __name__ == "__main__":
    main()
