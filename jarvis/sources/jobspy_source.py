"""Run pinned JobSpy parsers with JARVIS controlling every network request."""

import asyncio

import httpx

from jarvis.pipeline.normalize import clean_text
from jarvis.sources.base import RawListing
from jarvis.sources.http import SourceBlocked


class SearchTransport:
    """Bridge synchronous JobSpy pagination to the shared event-loop HTTP client."""

    def __init__(self, http, loop, site):
        self.http, self.loop, self.site = http, loop, site
        self.cookies = httpx.Cookies()
        self.failure = None

    def read(self, url, params):
        if self.failure:
            raise self.failure
        try:
            target = httpx.URL(url).copy_merge_params(params)
            response = asyncio.run_coroutine_threadsafe(
                self.http.read(str(target)), self.loop
            ).result()
            if response.status_code in {401, 403, 406}:
                raise SourceBlocked(
                    "Search endpoint requires access or blocked this client"
                )
            response.raise_for_status()
            return response
        except (httpx.HTTPError, ValueError, OSError) as exc:
            self.failure = exc
            raise

    def get(self, url, *, params=None, headers=None):
        # JobSpy's browser headers, tracking cookies and tokens never leave this adapter.
        allowed = {
            "https://www.naukri.com/jobapi/v3/search",
            "https://taxonomy-suggest.naukri.com/suggest/taxonomyCommonSuggester",
        }
        if self.site != "naukri" or url not in allowed:
            raise SourceBlocked("Unsupported search endpoint")
        return self.read(url, params or {})

    def post(self, url, *, json):
        # Issue the library's read-only GetJobData operation as an ordinary HTTP GET.
        query = json.get("query", "").strip()
        if (
            self.site != "indeed"
            or url != "https://apis.indeed.com/graphql"
            or not query.startswith("query GetJobData {")
        ):
            raise SourceBlocked("Unsupported search operation")
        return self.read(url, {"query": query})


class GuardedSession:
    @property
    def session(self):
        return self.transport

    @session.setter
    def session(self, unused):
        # Pinned JobSpy initializes its own session at scrape start. It never services a request.
        unused.close()

    def fail(self, message):
        self.error = "JobSpy could not parse the public search response"


def parse_row(site, row):
    location = row.get("location") or ""
    if row.get("is_remote"):
        location += " Remote"
    pay = "–".join(
        str(x) for x in (row.get("min_amount"), row.get("max_amount")) if x is not None
    )
    raw = {k: v for k, v in row.items() if k != "emails" and v is not None}
    return RawListing(
        source=site,
        source_id=row.get("id"),
        url=row["job_url"],
        title=clean_text(row["title"], 300),
        company=row.get("company") or "Unknown",
        location=location,
        posted_at=row.get("date_posted"),
        description=clean_text(row.get("description") or ""),
        employment_type=row.get("job_type"),
        stipend_text=f"{row.get('currency') or ''} {pay} {row.get('interval') or ''}".strip()
        if pay
        else None,
        raw=raw,
    )


class Aggregator:
    def __init__(self, site, query, http):
        self.site, self.query, self.http = site, query, http
        self.name = f"{site}:{query.term}:{query.location}"

    async def fetch(self):
        if self.site not in {"indeed", "naukri"}:
            raise SourceBlocked("Use manual intake for this source")
        transport = SearchTransport(self.http, asyncio.get_running_loop(), self.site)
        return await asyncio.to_thread(self.scrape, transport)

    def scrape(self, transport):
        from jobspy.indeed import Indeed
        from jobspy.model import ScraperInput
        from jobspy.naukri import Naukri

        class IndeedSearch(GuardedSession, Indeed):
            pass

        class NaukriSearch(GuardedSession, Naukri):
            pass

        scraper = IndeedSearch() if self.site == "indeed" else NaukriSearch()
        scraper.transport = transport
        options = ScraperInput.model_validate(
            {
                "site_name": self.site,
                "search_term": self.query.term,
                "location": self.query.location,
                "results_wanted": 30,
                "country_indeed": "India",
                "hours_old": self.query.hours_old,
                "user_agent": self.http.agent,
                "fetch_description": False,
            }
        )
        rows = scraper.scrape(options)
        if transport.failure:
            raise transport.failure
        if scraper.error:
            raise ValueError(scraper.error)
        return [parse_row(self.site, row.model_dump(mode="json")) for row in rows]
