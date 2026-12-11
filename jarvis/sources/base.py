from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field, field_validator


class RawListing(BaseModel):
    source: str
    source_id: str | None = None
    url: str
    title: str
    company: str
    location: str | None = None
    description: str = ""
    posted_at: datetime | None = None
    employment_type: str | None = None
    stipend_text: str | None = None
    deadline_text: str | None = None
    raw: dict = Field(default_factory=dict)

    @field_validator("url")
    @classmethod
    def normalize_url(cls, value):
        import re

        from jarvis.pipeline.normalize import canonical_url

        if re.fullmatch(r"urn:jarvis:text:[a-f0-9]{64}", value):
            return value
        return canonical_url(value)


class Connector(Protocol):
    name: str

    async def fetch(self) -> list[RawListing]: ...
