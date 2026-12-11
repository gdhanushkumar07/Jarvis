import html
import re
import unicodedata
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup


def clean_text(raw: str, limit: int = 12000) -> str:
    page = BeautifulSoup(html.unescape(raw[: limit * 8]), "lxml")
    for element in page(["script", "style"]):
        element.decompose()
    return " ".join(
        unicodedata.normalize("NFKC", page.get_text(" ", strip=True)).split()
    )[:limit]


@lru_cache(maxsize=2048)
def normalize_company(value: str) -> str:
    return re.sub(
        r"(?:[\s,.]+(?:pvt\.?\s+ltd|private limited|inc|ltd)\.?)+$",
        "",
        clean_text(value).casefold(),
    ).strip()


def canonical_url(value: str) -> str:
    u = urlsplit(value)
    if u.scheme not in {"https", "http"} or not u.hostname or u.username or u.password:
        raise ValueError("Expected an HTTP(S) listing URL")
    pairs = [
        (k, v)
        for k, v in parse_qsl(u.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
        and k.lower() not in {"ref", "gh_src", "src"}
    ]
    return urlunsplit(
        (u.scheme, u.netloc.lower(), u.path.rstrip("/"), urlencode(pairs), "")
    )
