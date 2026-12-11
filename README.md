# JARVIS

JARVIS is a local internship and job-search assistant. Phase 0 provides the local API, configuration, storage, permission checks and diagnostics. Discovery and the Telegram digest begin in Phase 1.

## Run locally on macOS

From the repository root, with Homebrew installed:

```sh
brew install uv pango
make setup
source .venv/bin/activate
jarvis init
make doctor
make run
```

Open http://127.0.0.1:8000/health for the service status. Stop it with Ctrl-C. Setup selects Python 3.12, installs the locked dependencies and initializes SQLite. Run repository commands from the checkout root. Repeating setup preserves local config files. No account or model is required.

## Owner TODO

- Fill the TODO fields in `config/profile.yaml` with true details, then run `jarvis profile validate`. The distributed example passes structural validation. The readiness check lists every unfinished field.
- Before discovery, edit `config/companies.yaml`, `config/searches.yaml` and the contact in the User-Agent. The example boards are placeholders.
- When enabling integrations, create a private environment file with `(umask 077 && cp -n .env.example .env)`. Enter keys only in this local file. For Telegram, obtain a bot token and owner chat ID. For model access, choose a free hosted model or a locally installed Ollama model and update the routing placeholders. Credentials are optional.
- Gmail setup and manual review of prepared materials apply in later phases. Keep OAuth files in `credentials/` with mode 600.

## Operations

| Command | Result |
|---|---|
| `make test` | Run offline tests, including the socket block and no-send checks |
| `make lint` | Check Python with Ruff and mypy |
| `make migrate` | Back up an existing database before applying pending revisions |
| `make backup` | Take an online SQLite snapshot in `data/backups/` and retain the latest 14 |
| `make doctor` | Check Git tracking, permissions, config structure, DB integrity, PDF rendering and configured endpoints |
| `make install-service` | Install and load a per-user macOS launch agent for the local API |
| `make uninstall-service` | Unload and remove that launch agent |

If WeasyPrint cannot load Pango when used directly from the shell, set `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`. The Makefile and service set the library path. Operational events are in `data/logs/jarvis.jsonl`. Keep `data/`, `.env`, credentials and personal YAML files private.

The audited scope and phase gates are in [plan.md](plan.md). Implementation decisions are in [docs/decisions.md](docs/decisions.md).
