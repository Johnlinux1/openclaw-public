# OpenClaw (local macOS assistant) — repo snapshot

OpenClaw is a small local automation skeleton for macOS. It runs as two `launchd` processes and uses a simple “task → packet → side effect” flow.

## What it does (current build)

macOS `launchd` runs two processes:

1) **task_runner**
- Reads tasks from the local SQLite DB (mission_control/mission.db)
- Dispatches “atomic packets” into the inbox directory (JSON files)

2) **inbox_runner**
- Watches the inbox directory
- Validates packets against JSON schemas
- Executes the packet side effect

✅ **Confirmed working side effect (this build):**
- **Telegram notifications** (`telegram_notification` packets)

⚠️ **Not included / not implemented in this public repo:**
- Google Sheets / Calendar integrations
- Metrics logger / replay
- Any other packet types beyond Telegram

## Repo structure (high level)

- `core/`
  - `task_runner.py` — polls tasks and dispatches packets
  - `db.py` — SQLite helpers for tasks / deliverables / packet state
  - `frontdesk.py`, `specialist.py` — scaffolding for routing/agent workflow (not required for Telegram-only demo)

- `inbox_runner.py`
  - The execution engine: validates packets and performs the Telegram side effect

- `modules/`
  - `notifier.py` — Telegram sender (uses env var `TELEGRAM_BOT_TOKEN`)

- `schemas/`
  - `packet_v1.json` — base packet schema
  - `telegram_notification.json` — payload schema

- `system/LaunchAgents_sanitized/`
  - Example LaunchAgents plists with secrets removed

## Secrets / local-only files (NOT in this repo)

This repo is intentionally sanitized. These stay on your Mac only:

### Real LaunchAgents (local machine only)
- `~/Library/LaunchAgents/com.openclaw.inbox_runner.plist`
- `~/Library/LaunchAgents/com.openclaw.task_runner.plist`

Those real plists contain env vars like:
- `TELEGRAM_BOT_TOKEN`  (required)
- any other local settings you want

### Also excluded
- `.venv/`
- runtime folders: `logs/ inbox/ processing/ processed/ failed/`
- SQLite DB files under `mission_control/*.db`
- `credentials.json`
- `config.yaml` (if you use one locally)

## Run locally (manual)

From repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Terminal A: run inbox runner (executes packets)
python inbox_runner.py

# Terminal B: run task runner (dispatches packets)
python -m core.task_runner
