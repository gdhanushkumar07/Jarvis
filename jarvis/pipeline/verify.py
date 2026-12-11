from urllib.parse import urlsplit

import httpx

from jarvis.pipeline.normalize import clean_text
from jarvis.pipeline.scoring import CLOSED
from jarvis.sources.manual import WALL


async def verify(http, url, title):
    if url.startswith("urn:"):
        return "unknown", "Pasted text has no source URL"
    try:
        for method in ("HEAD", "GET"):
            r = await http.read(url, method=method)
            if r.status_code in (404, 410):
                return "expired", f"HTTP {r.status_code}"
            if r.status_code in (401, 403, 429) or r.status_code >= 500:
                return "unknown", f"HTTP {r.status_code}"
        if r.status_code != 200:
            return "unknown", f"HTTP {r.status_code}"
        text = clean_text(r.text).casefold()
        if any(word in text for word in WALL):
            return "unknown", "Access wall"
        if CLOSED.search(text):
            return "expired", "Page explicitly says applications closed"
        if str(r.url) != url and urlsplit(str(r.url)).path.rstrip("/") in {
            "",
            "/jobs",
            "/careers",
        }:
            return "expired", "Redirected to generic careers page"
        if title.casefold() in text:
            return "active", "Posting title present"
        return "unknown", "Posting content could not be confirmed"
    except (ValueError, httpx.HTTPError, OSError) as exc:
        return "unknown", type(exc).__name__
