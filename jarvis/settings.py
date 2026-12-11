import hashlib
import json
from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import BaseModel, ValidationError
from sqlalchemy.dialects.sqlite import insert

from jarvis.config_models import Profile, Queries, Settings, Watchlist
from jarvis.db.models import ProfileSnapshot
from jarvis.db.session import utcnow

M = TypeVar("M", bound=BaseModel)


def load_yaml(path: Path, model: type[M]) -> M:
    try:
        return model.model_validate(yaml.safe_load(path.read_text()))
    except ValidationError as exc:
        issues = [
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
            for e in exc.errors(include_input=False)
        ]
        raise ValueError(f"{path}: " + ", ".join(issues)) from None
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError(f"Cannot read valid YAML from {path}") from None


def missing_fields(value, path=""):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from missing_fields(item, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from missing_fields(item, f"{path}[{i}]")
    elif isinstance(value, str) and (not value.strip() or "TODO" in value.upper()):
        yield path


class ProfileService:
    def __init__(self, root: Path):
        self.path = root / "config/profile.yaml"

    def load(self, require_complete=False) -> Profile:
        profile = load_yaml(self.path, Profile)
        if require_complete:
            missing = list(missing_fields(profile.model_dump()))
            if missing:
                raise ValueError("Fill owner fields: " + ", ".join(missing))
        return profile

    def snapshot(self, connection):
        profile = self.load().model_dump()
        normalized = json.dumps(profile, sort_keys=True, ensure_ascii=False)
        version = hashlib.sha256(normalized.encode()).hexdigest()
        connection.execute(
            insert(ProfileSnapshot)
            .values(version=version, created_at=utcnow(), yaml=yaml.safe_dump(profile))
            .on_conflict_do_nothing()
        )
        return version


def settings(root: Path) -> Settings:
    cfg = load_yaml(root / "config/settings.yaml", Settings)
    db = (root / cfg.db_path).resolve()
    if (
        not db.is_relative_to((root / "data").resolve())
        or db == (root / "data").resolve()
    ):
        raise ValueError("db_path must name a database inside data/")
    for route in cfg.llm.routing.fast + cfg.llm.routing.quality:
        if route.provider not in cfg.llm.providers:
            raise ValueError(f"Unknown provider in routing: {route.provider}")
    return cfg


def validate_configs(root: Path):
    load_yaml(root / "config/companies.yaml", Watchlist)
    load_yaml(root / "config/searches.yaml", Queries)
    ProfileService(root).load()
    return settings(root)
