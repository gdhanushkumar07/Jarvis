# JARVIS

JARVIS is a local internship and job-search assistant. It discovers public postings, ranks matches against your local profile and queues a Telegram digest. It runs with rule-only scoring until you configure a model.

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

## Discovery and daily use

Replace the example companies with boards you want to follow. Each row needs a company name, an ATS type (`greenhouse`, `lever` or `ashby`) and the board slug from its official careers page. For an offline demonstration in a disposable checkout, use `jarvis scan --fixtures tests/fixtures/discovery.json`. Fixture imports write to the active database.

```sh
jarvis scan
jarvis list --min-score 55
jarvis show 1
jarvis shortlist 1
jarvis prepare 1
jarvis approvals
jarvis approve 1
jarvis applied 1
jarvis applications
jarvis skip 2 "Requires a completed degree"
jarvis add https://example.org/careers/role
jarvis add --text posting.txt
jarvis verify
jarvis digest
jarvis status
```

`jarvis why ID` shows the rule breakdown, model score when available, deadline boost and source. Listings pasted as text use a local identifier. Live verification records explicit closures and leaves uncertain pages eligible for rechecking. A blocked source falls back to manual intake. Indeed and Naukri may block search entirely.

For Telegram, create a private bot with BotFather, set the token locally and run `jarvis telegram-setup` with the server stopped. Send the bot a private message and put the printed ID in `TELEGRAM_OWNER_CHAT_ID`. Start `make run` for polling, scheduled discovery and catch-up after sleep. The bot accepts `/today`, `/top`, `/show ID`, `/shortlist ID`, `/skip ID`, `/prepare ID`, `/pending`, `/approve ID`, `/reject ID`, `/applied ID`, `/add URL` and `/status` from the owner. Without Telegram, `jarvis digest` previews due items locally and leaves the queue intact.

Application preparation requires a complete `config/profile.yaml` (`jarvis profile validate` must pass with no `TODO` values). Running `jarvis prepare ID` or `/prepare ID` writes `resume.pdf`, `cover_letter.pdf`, `cover_letter.md`, `answers.md`, and `provenance.json` under `data/outputs/<id>/`, transitions the opportunity and application to `prepared`, and creates a pending approval row hashed over the generated package files. Editing any package file after approval invalidates the approval. After reviewing and approving (`jarvis approve ID` or `/approve ID`), submit manually on the company site and record `jarvis applied ID` (or `/applied ID`) to schedule a 7-day follow-up reminder. Nothing is ever sent or submitted automatically.

Digest delivery observes local quiet hours, focus blocks and the daily cap. If `jarvis status` reports an uncertain delivery after a lost acknowledgement, check the chat, then use `jarvis delivery ID --received` or `jarvis delivery ID --retry`. During the seven-day acceptance trial, shortlist items you consider worth applying to. Status reports the number delivered and shortlisted in the past seven days.

For model scoring, configure a route in `config/settings.yaml` and the corresponding credential in `.env`, or select an installed local Ollama model. Use provider model IDs available to your account. The daily call cap applies across hosted and local models. Unavailable providers fall back to deterministic scores.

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
