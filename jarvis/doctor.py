import sqlite3
import stat
import subprocess
from contextlib import closing
from pathlib import Path

import httpx
from dotenv import dotenv_values
from weasyprint import HTML

from jarvis.settings import validate_configs


def diagnose(root: Path):
    cfg = validate_configs(root)
    tracked = subprocess.run(
        ["git", "ls-files", "--", ".env", "credentials", "data"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    if tracked.stdout:
        raise ValueError("Private files are tracked by Git")
    private = [root / ".env", *(root / "credentials").rglob("*")]
    for file in private:
        if file.is_file() and stat.S_IMODE(file.stat().st_mode) != 0o600:
            raise ValueError(f"Set file mode 600 on {file.relative_to(root)}")
    yield "Config structure, Git tracking and secret file modes OK"
    path = (root / cfg.db_path).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("pragma integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Database integrity check failed")
        if conn.execute("select version_num from alembic_version").fetchall() != [
            ("0001",)
        ]:
            raise ValueError("Run make migrate")
    yield "SQLite integrity OK"
    doc = HTML(string="<p>JARVIS diagnostic</p>").render()
    if len(doc.pages) != 1 or not doc.write_pdf().startswith(b"%PDF-"):
        raise ValueError("One-page PDF render failed")
    yield "One-page PDF render OK"
    secrets = dotenv_values(root / ".env", interpolate=False)
    probes: list[tuple[str, str, dict[str, str]]] = []
    if cfg.notifications.telegram.enabled and secrets.get("TELEGRAM_BOT_TOKEN"):
        probes.append(
            (
                "Telegram",
                f"https://api.telegram.org/bot{secrets['TELEGRAM_BOT_TOKEN']}/getMe",
                {},
            )
        )
    else:
        yield "Telegram skipped (disabled or no token)"
    for name, provider in cfg.llm.providers.items():
        key = secrets.get(provider.api_key_env) if provider.api_key_env else None
        configured = any(
            r.provider == name and not r.model.startswith("TODO")
            for r in cfg.llm.routing.fast + cfg.llm.routing.quality
        )
        if not configured or (provider.api_key_env and not key):
            yield f"{name} skipped (model or credential not configured)"
            continue
        if key and not provider.base_url.startswith("https://"):
            raise ValueError("Hosted provider credentials require HTTPS")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        probes.append((name, provider.base_url.rstrip("/") + "/models", headers))
    client_file = root / (
        secrets.get("GOOGLE_OAUTH_CLIENT_FILE") or "credentials/google_client.json"
    )
    if client_file.is_file():
        probes.append(
            (
                "Gmail discovery",
                "https://gmail.googleapis.com/$discovery/rest?version=v1",
                {},
            )
        )
    else:
        yield "Gmail skipped (OAuth client not configured)"
    for name, url, headers in probes:
        try:
            response = httpx.get(url, headers=headers, timeout=5, trust_env=False)
            response.raise_for_status()
        except httpx.HTTPError:
            raise ValueError(f"{name} reachability failed") from None
        yield f"{name} reachable"
