import os
import shutil
import tempfile
from pathlib import Path

import structlog

from jarvis.db.migrate import migrate
from jarvis.db.session import engine_for
from jarvis.settings import ProfileService, validate_configs


def initialize(root: Path):
    for name in ("logs", "backups", "outputs"):
        (root / "data" / name).mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("settings", "profile", "companies", "searches"):
        target = root / "config" / f"{name}.yaml"
        if target.exists():
            continue
        # Publish a fully written private copy. Concurrent initializers never overwrite edits.
        with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
            with target.with_suffix(".example.yaml").open("rb") as source:
                shutil.copyfileobj(source, tmp)
            tmp.flush()
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                pass
    cfg = validate_configs(root)
    path = root / cfg.db_path
    migrate(path, root / "data/backups")
    db = engine_for(path)
    try:
        with db.begin() as conn:
            ProfileService(root).snapshot(conn)
    finally:
        db.dispose()
    with (root / "data/logs/jarvis.jsonl").open("a") as stream:
        log = structlog.wrap_logger(
            structlog.PrintLogger(stream),
            processors=[
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.JSONRenderer(),
            ],
        )
        log.info("initialized")
    return path
