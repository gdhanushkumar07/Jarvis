import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Literal

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from jarvis.db.models import Approval

Artifacts = Mapping[str, bytes]


class ApprovalRequired(PermissionError):
    pass


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    permission: Literal["auto", "approval_required"]
    side_effects: Literal["none", "local_write", "external"]
    run: Callable[[Artifacts], object]


def payload_hash(name: str, artifacts: Artifacts):
    entries = [
        (key, hashlib.sha256(data).hexdigest())
        for key, data in sorted(artifacts.items())
    ]
    return hashlib.sha256(
        json.dumps([name, entries], ensure_ascii=False).encode()
    ).hexdigest()


class Registry:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.tools: dict[str, Tool] = {}

    def register(self, tool: Tool):
        if tool.name in self.tools or tool.permission not in {
            "auto",
            "approval_required",
        }:
            raise ValueError("Duplicate tool or invalid permission")
        self.tools[tool.name] = tool

    def invoke(self, name: str, artifacts: Artifacts, approval_id=None, deadline=None):
        tool = self.tools[name]
        # The executor receives precisely the bytes checked here, even if files change later.
        snapshot = MappingProxyType({k: bytes(v) for k, v in artifacts.items()})
        if tool.permission == "auto":
            return tool.run(snapshot)
        digest = payload_hash(name, snapshot)
        now = datetime.now(UTC)
        with self.engine.begin() as conn:
            if approval_id is None:
                expiry = now + timedelta(days=14)
                if deadline is not None:
                    expiry = min(expiry, deadline)
                result = conn.execute(
                    insert(Approval).values(
                        type=name,
                        summary=tool.description,
                        payload_hash=digest,
                        created_at=now.isoformat(),
                        expires_at=expiry.isoformat(),
                        status="pending" if expiry > now else "expired",
                    )
                )
                approval_id = result.lastrowid
            else:
                row = conn.execute(
                    select(Approval.__table__).where(
                        Approval.id == approval_id, Approval.type == name
                    )
                ).one_or_none()
                if row and row.status in {"approved", "pending"}:
                    status = row.status
                    if datetime.fromisoformat(row.expires_at) <= now:
                        status = "expired"
                    elif row.payload_hash != digest:
                        status = "invalidated"
                    if status == "approved":
                        return tool.run(snapshot)
                    if status != row.status:
                        conn.execute(
                            update(Approval)
                            .where(Approval.id == approval_id)
                            .values(status=status)
                        )
        raise ApprovalRequired(f"Owner approval required (id {approval_id})")
