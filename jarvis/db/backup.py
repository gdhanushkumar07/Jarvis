import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path


def backup(path: Path, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        with (
            closing(
                sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(tmp.name)) as dest,
        ):
            src.backup(dest)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = directory / f"jarvis-{stamp}.db"
        # Publish only complete snapshots.
        import os

        os.link(tmp.name, target)
    for old in sorted(directory.glob("jarvis-*.db"))[:-14]:
        old.unlink(missing_ok=True)
    return target
