# Local Hermes Agent

A local-first autonomous Python agent with modular tools for browser automation, email, file management, system operations, and WhatsApp integration.

## Structure

- `main.py` — Entry point
- `src/cli.py` — Interactive CLI interface
- `src/config.py` — Environment and runtime configuration
- `src/orchestrator.py` — Agent loop and task orchestration
- `src/tool_registry.py` — Tool registration and dispatch
- `src/tools/` — Modular tool implementations (`browser_tools.py`, `email_tools.py`, `file_tools.py`, `system_tools.py`, `whatsapp_tools.py`)
- `tests/` — Verification tests

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python main.py
```

> **Note:** Local browser session data (`data/`), runtime logs (`logs/`), and `.env` secrets are excluded via `.gitignore`.
