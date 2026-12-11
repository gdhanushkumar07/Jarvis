from urllib.parse import quote

from jarvis.pipeline.normalize import canonical_url, clean_text
from jarvis.sources.base import RawListing

ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true",
}


def parse_feed(kind, company, payload):
    rows = payload if kind == "lever" else payload["jobs"]
    if not isinstance(rows, list):
        raise TypeError("Expected a list of postings")
    items = []
    for job in rows:
        if kind == "greenhouse":
            url, title, location, body = (
                job.get("absolute_url"),
                job.get("title"),
                (job.get("location") or {}).get("name"),
                job.get("content"),
            )
            posted = job.get("first_published")
        elif kind == "lever":
            url, title, location = (
                job.get("hostedUrl"),
                job.get("text"),
                (job.get("categories") or {}).get("location"),
            )
            body = " ".join(
                [
                    job.get("descriptionPlain") or "",
                    *(x.get("content", "") for x in job.get("lists", [])),
                    job.get("additionalPlain") or "",
                ]
            )
            posted = job.get("createdAt")
        else:
            if job.get("isListed") is False:
                continue
            url, title = job.get("jobUrl"), job.get("title")
            location = ", ".join(
                filter(
                    None,
                    [
                        job.get("location"),
                        *(x.get("location") for x in job.get("secondaryLocations", [])),
                        "Remote" if job.get("isRemote") else None,
                    ],
                )
            )
            body = job.get("descriptionPlain") or job.get("descriptionHtml")
            posted = job.get("publishedAt")
        if not title or not url:
            continue
        items.append(
            RawListing(
                source=kind,
                source_id=str(job.get("id") or url),
                url=canonical_url(url),
                title=clean_text(title, 300),
                company=company,
                location=location,
                description=clean_text(body or ""),
                employment_type=job.get("employmentType")
                or (job.get("categories") or {}).get("commitment"),
                stipend_text=(job.get("compensation") or {}).get(
                    "compensationTierSummary"
                ),
                posted_at=posted,
                raw=job,
            )
        )
    return items


class Board:
    def __init__(self, company, http, cache):
        self.company = company
        self.name = f"{company.ats}:{company.board}"
        self.url = ENDPOINTS[company.ats].format(quote(company.board, safe=""))
        self.http = http
        self.cache = cache

    async def fetch(self):
        response = await self.http.read(
            self.url, official=True, headers=self.cache.get("headers", {})
        )
        if response.status_code == 304 and "payload" in self.cache:
            return parse_feed(
                self.company.ats, self.company.name, self.cache["payload"]
            )
        response.raise_for_status()
        payload = response.json()
        items = parse_feed(self.company.ats, self.company.name, payload)
        self.cache.update(
            payload=payload,
            headers={
                target: response.headers[key]
                for key, target in [
                    ("etag", "If-None-Match"),
                    ("last-modified", "If-Modified-Since"),
                ]
                if key in response.headers
            },
        )
        return items
