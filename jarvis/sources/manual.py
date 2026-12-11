import asyncio
import hashlib
from html import escape

import httpx
from bs4 import BeautifulSoup

from jarvis.llm.client import Unavailable, template
from jarvis.llm.schemas import ExtractedListing
from jarvis.pipeline.normalize import canonical_url, clean_text
from jarvis.sources.base import RawListing
from jarvis.sources.http import SourceBlocked

WALL = (
    "verify you are human",
    "captcha",
    "sign in to continue",
    "login required",
    "access denied",
)


async def extract(http, llm, *, url=None, text=None):
    title = ""
    if text is None:
        try:
            response = await http.read(url)
        except (httpx.HTTPError, SourceBlocked, OSError):
            raise SourceBlocked(
                "Cannot read this page. Paste the listing text instead."
            ) from None
        if response.status_code >= 400 or any(
            word in response.text[:10000].lower() for word in WALL
        ):
            raise SourceBlocked(
                "Cannot read this page. Paste the listing text instead."
            )
        page = BeautifulSoup(response.text, "lxml")
        title = page.title.get_text(strip=True) if page.title else ""
        text = clean_text(response.text)
    if not text.strip():
        raise ValueError("Listing text is empty")
    fallback = title or text.strip().splitlines()[0][:160]
    body = clean_text(text)
    try:
        out = await asyncio.to_thread(
            llm.complete_json,
            "extract_listing",
            template("system"),
            template("extract_listing").format(page_text=escape(body)),
            ExtractedListing,
        )
    except Unavailable:
        out = ExtractedListing(title=fallback, company="Unknown")
    # Only the owner supplies a fetchable URL. Pasted text has a local identity.
    return RawListing(
        source="manual",
        url=canonical_url(url)
        if url
        else "urn:jarvis:text:" + hashlib.sha256(body.encode()).hexdigest(),
        title=out.title,
        company=out.company,
        location=(out.location or "") + (" Remote" if out.is_remote else ""),
        description=body,
        employment_type=out.employment_type,
        deadline_text=out.deadline_text,
        stipend_text=out.stipend_text,
        raw={"text": body},
    )
