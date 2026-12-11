import hashlib
import json
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from openai import APIError, BadRequestError, DefaultHttpxClient, OpenAI, RateLimitError
from pydantic import ValidationError
from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from jarvis.db.models import LLMCache, LLMCall
from jarvis.db.session import utcnow

PROMPTS = Path(__file__).with_name("prompts")


def template(task):
    return (PROMPTS / f"{task}.md").read_text()


def version(task):
    return hashlib.sha256(template(task).encode()).hexdigest()[:12]


class Unavailable(RuntimeError):
    pass


class LLMClient:
    def __init__(self, root, cfg, engine, profile_version):
        self.cfg = cfg
        self.db = engine
        self.version = profile_version
        self.secrets = dotenv_values(root / ".env", interpolate=False)
        self.slots = threading.BoundedSemaphore(max(1, cfg.max_concurrency))
        self.lock = threading.Lock()
        self.next_call: dict[str, float] = {}
        self.clients: dict[str, OpenAI] = {}
        self.unreachable_until: dict[str, float] = {}
        self.ready: set[str] = set()

    def client(self, name):
        provider = self.cfg.providers[name]
        key = self.secrets.get(provider.api_key_env) if provider.api_key_env else None
        url = urlsplit(provider.base_url)
        if name == "ollama":
            if url.hostname not in {"localhost", "127.0.0.1", "::1"}:
                return None
        elif not key or url.scheme != "https":
            return None
        if name not in self.clients:
            self.clients[name] = OpenAI(
                http_client=DefaultHttpxClient(trust_env=False, follow_redirects=False),
                base_url=provider.base_url,
                api_key=key or "ollama",
                max_retries=0,
                timeout=self.cfg.request_timeout_seconds,
            )
        if self.unreachable_until.get(name, 0) > time.monotonic():
            return None
        if name not in self.ready:
            try:
                self.clients[name].models.list(
                    timeout=min(self.cfg.request_timeout_seconds, 5)
                )
            except APIError:
                self.unreachable_until[name] = time.monotonic() + 300
                return None
            self.ready.add(name)
        return self.clients[name]

    def reserve(self, task, route):
        # Serialise the quota check with the call reservation across CLI processes.
        with self.db.begin() as c:
            c.execute(update(LLMCall).where(LLMCall.id == -1).values(error=None))
            count = c.scalar(
                select(func.count())
                .select_from(LLMCall)
                .where(
                    LLMCall.cache_hit == 0,
                    LLMCall.created_at >= datetime.now(UTC).date().isoformat(),
                )
            )
            if count >= self.cfg.max_calls_per_day:
                raise Unavailable("Daily LLM cap reached")
            return c.execute(
                insert(LLMCall).values(
                    task=task,
                    provider=route.provider,
                    model=route.model,
                    created_at=utcnow(),
                )
            ).lastrowid

    def request(self, task, route, client, messages, format_json):
        with self.lock:
            time.sleep(max(0, self.next_call.get(route.provider, 0) - time.monotonic()))
            self.next_call[route.provider] = time.monotonic() + 1
        call_id = self.reserve(task, route)
        start = time.monotonic()
        stats = {}
        try:
            response = client.chat.completions.create(
                model=route.model,
                messages=messages,
                **({"response_format": {"type": "json_object"}} if format_json else {}),
            )
            if response.usage:
                stats.update(
                    tokens_in=response.usage.prompt_tokens,
                    tokens_out=response.usage.completion_tokens,
                )
            return response.choices[0].message.content or ""
        except (APIError, IndexError) as exc:
            stats["error"] = type(exc).__name__
            raise
        finally:
            with self.db.begin() as c:
                c.execute(
                    update(LLMCall)
                    .where(LLMCall.id == call_id)
                    .values(**stats, latency_ms=int((time.monotonic() - start) * 1000))
                )

    def _complete(self, task, system, user, schema, tier):
        local = task in self.cfg.privacy.local_only_tasks
        digest = hashlib.sha256(
            json.dumps(
                [
                    task,
                    self.version,
                    system,
                    user,
                    local,
                    tier,
                    schema.model_json_schema() if schema else None,
                ],
                sort_keys=True,
            ).encode()
        ).hexdigest()
        with self.db.begin() as c:
            cached = c.scalar(
                select(LLMCache.response_json).where(LLMCache.key == digest)
            )
            if cached:
                c.execute(
                    insert(LLMCall).values(task=task, cache_hit=1, created_at=utcnow())
                )
                return (
                    schema.model_validate_json(cached) if schema else json.loads(cached)
                )
        for route in getattr(self.cfg.routing, tier):
            if local and route.provider != "ollama" or route.model.startswith("TODO"):
                continue
            client = self.client(route.provider)
            if not client:
                continue
            limit = (
                self.cfg.max_input_chars.local
                if route.provider == "ollama"
                else self.cfg.max_input_chars.hosted
            )
            if schema:
                instructions = (
                    system
                    + "\nOutput JSON schema: "
                    + json.dumps(schema.model_json_schema(), ensure_ascii=False)
                )
            else:
                instructions = system
            # Reserve space for the single validation retry. Truncate only the data
            # between delimiters so neither candidate rules nor the closing tag is lost.
            budget = limit - len(instructions) - 200
            if budget <= 0:
                continue
            body = user
            if len(user) > budget:
                tagged = re.search(
                    r"(<untrusted_(\w+)>)(.*?)(</untrusted_\2>)", user, re.DOTALL
                )
                if tagged:
                    room = budget - (len(user) - len(tagged[3]))
                    if room < 1:
                        continue
                    body = (
                        user[: tagged.start(3)]
                        + tagged[3][:room]
                        + user[tagged.end(3) :]
                    )
                else:
                    body = user[:budget]
            messages = [
                {"role": "system", "content": instructions},
                {"role": "user", "content": body},
            ]
            format_json = schema is not None
            for attempt in range(2):
                try:
                    try:
                        raw = self.request(task, route, client, messages, format_json)
                    except BadRequestError:
                        if not format_json:
                            raise
                        format_json = False
                        raw = self.request(task, route, client, messages, False)
                    result = schema.model_validate_json(raw) if schema else raw.strip()
                    if not result:
                        raise ValueError("Empty output")
                    with self.db.begin() as c:
                        c.execute(
                            sqlite_insert(LLMCache)
                            .values(
                                key=digest,
                                response_json=result.model_dump_json()
                                if schema
                                else json.dumps(result),
                                created_at=utcnow(),
                            )
                            .on_conflict_do_nothing()
                        )
                    return result
                except RateLimitError:
                    with self.lock:
                        self.next_call[route.provider] = time.monotonic() + 2 ** (
                            attempt + 1
                        )
                    break
                except (ValidationError, ValueError) as exc:
                    if attempt:
                        raise Unavailable("Invalid structured response twice") from None
                    details = (
                        [e["type"] for e in exc.errors()]
                        if isinstance(exc, ValidationError)
                        else ["empty"]
                    )
                    messages.append(
                        {
                            "role": "user",
                            "content": "Correct validation errors: "
                            + ", ".join(details)[:160],
                        }
                    )
                except (APIError, IndexError):
                    self.unreachable_until[route.provider] = time.monotonic() + 60
                    break
        raise Unavailable("LLM scoring unavailable")

    def complete_json(self, task, system, user, schema, tier="fast"):
        with self.slots:
            return self._complete(task, system, user, schema, tier)

    def complete_text(self, task, system, user, tier="quality"):
        with self.slots:
            return self._complete(task, system, user, None, tier)
