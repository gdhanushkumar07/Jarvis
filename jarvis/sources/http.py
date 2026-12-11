"""Read-only, bounded HTTP requests. Validate DNS at each redirect and pin the peer."""

import asyncio
import ipaddress
import random
import socket
import time
from urllib.parse import urljoin

import httpx

from jarvis.sources.robots import Robots


class SourceBlocked(ValueError):
    pass


class PublicHTTP:
    def __init__(self, cfg):
        self.agent = cfg.user_agent
        self.delay = cfg.default_delay_seconds
        self.last: dict[str, float] = {}
        self.robots: dict[str, Robots] = {}
        self.delays: dict[str, float] = {}
        self.guard = asyncio.Lock()

    async def request(self, url, method="GET", headers=None):
        target = httpx.URL(url)
        if (
            target.scheme not in {"http", "https"}
            or target.userinfo
            or target.port not in {None, 80, 443}
        ):
            raise ValueError("Expected a public HTTP(S) URL")
        addresses = await asyncio.get_running_loop().getaddrinfo(
            target.host,
            target.port or (443 if target.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
        peers = [str(a[4][0]) for a in addresses]
        if not peers or any(
            not ipaddress.ip_address(p).is_global
            or ipaddress.ip_address(p).is_multicast
            for p in peers
        ):
            raise SourceBlocked("Public hosts only")
        async with self.guard:
            await asyncio.sleep(
                max(
                    0,
                    self.last.get(target.host, 0)
                    + self.delays.get(target.host, self.delay)
                    - time.monotonic(),
                )
            )
            self.last[target.host] = time.monotonic()
        async with (
            httpx.AsyncClient(timeout=18, trust_env=False) as client,
            client.stream(
                method,
                target.copy_with(host=peers[0]),
                headers={
                    **(headers or {}),
                    "Host": target.netloc.decode(),
                    "User-Agent": self.agent,
                },
                extensions={"sni_hostname": target.host},
            ) as r,
        ):
            body = bytearray()
            async for chunk in r.aiter_bytes():
                if len(body) + len(chunk) > 24_000_000:
                    raise ValueError("Response exceeds size limit")
                body.extend(chunk)
            return httpx.Response(
                r.status_code,
                headers={
                    k: v
                    for k, v in r.headers.items()
                    if k not in {"content-encoding", "content-length"}
                },
                content=bytes(body),
                request=httpx.Request(method, url),
            )

    async def read(self, url, *, official=False, method="GET", headers=None):
        for _ in range(5):
            target = httpx.URL(url)
            origin = str(target.copy_with(raw_path=b"/robots.txt"))
            if not official:
                if origin not in self.robots:
                    r = await self.request(origin)
                    if r.status_code not in {200, 404, 410}:
                        raise SourceBlocked("Unable to establish robots policy")
                    rules = Robots(r.text if r.status_code == 200 else "", self.agent)
                    if rules.delay >= 86400:
                        raise SourceBlocked(
                            "Host requests a crawl delay of at least a day"
                        )
                    self.robots[origin] = rules
                    self.delays[target.host] = max(self.delay, rules.delay)
                if not self.robots[origin].permits(url):
                    raise SourceBlocked("Disallowed by robots policy")
            for attempt in range(3):
                try:
                    r = await self.request(url, method, headers)
                    if r.status_code < 500 or attempt == 2:
                        break
                except httpx.TransportError:
                    if attempt == 2:
                        raise
                await asyncio.sleep(2**attempt + random.uniform(0, 0.3))
            if r.status_code not in {301, 302, 303, 307, 308}:
                return r
            url = urljoin(url, r.headers["location"])
            official = False
            headers = None
        raise ValueError("Too many redirects")
