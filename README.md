OpenClaw (local macOS assistant) — repo snapshot

What it does (current build)
- macOS launchd runs two processes:
  1) task_runner: reads tasks and dispatches packets
  2) inbox_runner: executes “atomic packets” (Telegram notify, etc.)
- Telegram notifications are the only confirmed working side effect in this build.
- LaunchAgents are included in sanitized form (no secrets).

Important: secrets are NOT in this repo
- Real plists live on YOUR Mac at:
  ~/Library/LaunchAgents/com.openclaw.inbox_runner.plist
  ~/Library/LaunchAgents/com.openclaw.task_runner.plist
- Those local plists contain env vars like TELEGRAM_BOT_TOKEN.
- This repo only includes sanitized examples:
  system/LaunchAgents_sanitized/

How to run locally
- Create venv, install requirements
- Start manually:
  python inbox_runner.py
  python -m core.task_runner
