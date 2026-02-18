import sys
from core import db

def main():
    msg = sys.argv[1] if len(sys.argv) > 1 else "hello"
    # Create ONLY a task. No packet here.
    task_id = db.create_task(msg, owner_agent="frontdesk", priority="P2")
    print("✅ created task:", task_id)

if __name__ == "__main__":
    main()