"""
Adapters for pulling job listings from each employer's career site.

Each adapter takes the `params` dict for that company from companies.yaml and
returns a list of normalized job dicts:

    {"id": str, "title": str, "location": str, "url": str}

Adapters should return everything they find without keyword/location filtering
(that happens once, centrally, in main.py) - except where the API itself takes
a location/country filter, which is a free performance win.

main.py wraps every adapter call in a try/except, so one company's API
changing shape doesn't take the rest of the run down with it. It also runs
the companies in parallel threads, so adapters must not share mutable state
(the one exception, the per-platform request throttles, use a lock).
"""

from __future__ import annotations

import html as html_lib
import os
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests

USER_AGENT = "germany-internship-finder/1.0 (personal project, low-frequency polling)"
TIMEOUT = 20


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


class _Throttle:
    """Paces requests to a platform that rate-limits per client IP across all
    of its customers (Workday, Eightfold). Companies are fetched in parallel,
    so without this several tenants of one platform hit it at the same moment
    and get 429s. Requests go out one at a time, at least `min_interval`
    seconds apart, and a 429 is retried after a growing pause."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._last_call = 0.0

    def request(self, send) -> requests.Response:
        resp = None
        for attempt in range(4):
            with self._lock:
                wait = self.min_interval - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                resp = send()
                self._last_call = time.monotonic()
            if resp.status_code != 429:
                break
            time.sleep(15 * (attempt + 1))
        resp.raise_for_status()
        return resp


def _in_germany(location: str) -> str:
    """Label a location as German. Used only where the source itself says the
    posting is in Germany (country code, country facet, country-filtered API)
    but the display text is just a city like "Warstein" - without the label,
    main.py's location filter would only recognise cities it has on its list."""
    loc = (location or "").strip().strip(",").strip()
    if re.search(r"germany|deutschland", loc, re.IGNORECASE):
        return loc
    return f"{loc}, Germany" if loc else "Germany"


def fetch_amazon(params: dict) -> list[dict]:
    """Amazon's own search API, filtered to one country server-side. Pages
    through every posting in that country (100 per request) rather than just
    the newest 100, so internships outside the big hubs aren't cut off."""
    country = params.get("country_code", "DEU")
    max_results = params.get("max_results", 2000)
    url = "https://www.amazon.jobs/en/search.json"
    session = _session()

    jobs: dict[str, dict] = {}
    offset = 0
    while offset < max_results:
        query = {
            "normalized_country_code[]": country,
            "offset": offset,
            "result_limit": 100,
            "sort": "recent",
        }
        resp = session.get(url, params=query, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("jobs", [])
        for job in batch:
            job_id = str(job.get("id_icims") or job.get("id"))
            jobs[job_id] = {
                "id": job_id,
                "title": job.get("title", ""),
                "location": job.get("normalized_location", ""),
                "url": "https://www.amazon.jobs" + job.get("job_path", ""),
            }
        offset += len(batch)
        if not batch or offset >= data.get("hits", 0):
            break
    return list(jobs.values())


def fetch_greenhouse(params: dict) -> list[dict]:
    token = params["board_token"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs"
    resp = _session().get(url, params={"content": "true"}, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for job in data.get("jobs", []):
        jobs.append({
            "id": str(job.get("id")),
            "title": job.get("title", ""),
            "location": (job.get("location") or {}).get("name", ""),
            "url": job.get("absolute_url", ""),
        })
    return jobs


def fetch_lever(params: dict) -> list[dict]:
    company = params["company"]
    url = f"https://api.lever.co/v0/postings/{company}"
    resp = _session().get(url, params={"mode": "json"}, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for job in data:
        location = (job.get("categories") or {}).get("location", "")
        # Lever carries an ISO country code next to the free-text location.
        if job.get("country") == "DE":
            location = _in_germany(location)
        jobs.append({
            "id": str(job.get("id")),
            "title": job.get("text", ""),
            "location": location,
            "url": job.get("hostedUrl", ""),
        })
    return jobs


WORKDAY_PAGE = 20          # Workday rejects larger pages
WORKDAY_FETCH_ALL = 200    # scopes up to this size are fetched completely
WORKDAY_SEARCHES = ("intern", "internship", "werkstudent", "working student",
                    "praktikum", "thesis")
_workday_throttle = _Throttle(0.5)


def _workday_germany_facet(facets: list) -> dict:
    """Find the facet Workday offers for filtering to Germany. Every tenant
    names its facets differently (locationCountry, locationHierarchy1, a
    custom field ...), so look for the value labelled "Germany" instead of
    hard-coding a name. Returns {} when the tenant has no such facet."""
    exact: dict[str, list[str]] = {}
    partial: dict[str, list[str]] = {}

    def walk(nodes: list, param: str | None) -> None:
        for node in nodes:
            current = node.get("facetParameter") or param
            label = (node.get("descriptor") or "").strip()
            if current and node.get("id"):
                if label.lower() in ("germany", "deutschland"):
                    exact.setdefault(current, []).append(node["id"])
                elif re.search(r"\b(germany|deutschland)\b", label, re.IGNORECASE):
                    partial.setdefault(current, []).append(node["id"])
            if node.get("values"):
                walk(node["values"], current)

    walk(facets or [], None)
    for found in (exact, partial):
        if found:
            param = max(found, key=lambda k: len(found[k]))
            return {param: found[param]}
    return {}


def fetch_workday(params: dict) -> list[dict]:
    tenant = params["tenant"]
    wd_host = params["wd_host"]
    site = params["site"]
    base = f"https://{tenant}.{wd_host}.myworkdayjobs.com"
    api_url = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    session = _session()

    def post(facets: dict, search_text: str, offset: int) -> dict:
        body = {"appliedFacets": facets, "limit": WORKDAY_PAGE, "offset": offset,
                "searchText": search_text}
        return _workday_throttle.request(
            lambda: session.post(api_url, json=body, timeout=TIMEOUT)).json()

    # The unfiltered first page doubles as facet discovery.
    first = post({}, "", 0)
    germany = _workday_germany_facet(first.get("facets"))
    if germany:
        first = post(germany, "", 0)

    jobs: dict[str, dict] = {}

    def collect(data: dict) -> int:
        postings = data.get("jobPostings", [])
        for posting in postings:
            path = posting.get("externalPath", "")
            location = posting.get("locationsText", "")
            jobs[path or posting.get("title", "")] = {
                "id": path or posting.get("title"),
                "title": posting.get("title", ""),
                # With the Germany facet applied, texts like "2 Locations" or
                # a bare city are known to be German postings.
                "location": _in_germany(location) if germany else location,
                "url": base + "/" + site + path,
            }
        return len(postings)

    def page_through(search_text: str, cap: int, data: dict | None = None) -> None:
        data = data or post(germany, search_text, 0)
        # Workday only reports `total` on the first page of a search.
        total = data.get("total", 0)
        offset = collect(data)
        while 0 < offset < min(total, cap):
            got = collect(post(germany, search_text, offset))
            if not got:
                break
            offset += got

    if first.get("total", 0) <= WORKDAY_FETCH_ALL:
        # Small enough to read completely - no reliance on full-text search.
        page_through("", WORKDAY_FETCH_ALL, first)
    else:
        # Too many postings to page through every run: use keyword passes.
        # Without a Germany facet, main.py's location filter does the scoping.
        for search_text in WORKDAY_SEARCHES:
            page_through(search_text, 100)
    return list(jobs.values())


def fetch_apple(params: dict) -> list[dict]:
    location_id = params.get("location_id", "postLocation-DEU")
    url = "https://jobs.apple.com/api/role/search"
    body = {
        "query": "intern",
        "locale": "en-us",
        "sortBy": "req_open_date",
        "sortOrder": "desc",
        "filters": {"postingpostLocation": [location_id]},
        "page": 1,
    }
    resp = _session().post(
        url, json=body, timeout=TIMEOUT,
        headers={"Referer": "https://jobs.apple.com/en-us/search"},
    )
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for job in data.get("searchResults", []):
        position_id = job.get("positionId") or job.get("id")
        jobs.append({
            "id": str(position_id),
            "title": job.get("postingTitle", ""),
            "location": (job.get("locationNames") or [""])[0],
            "url": f"https://jobs.apple.com/en-us/details/{position_id}",
        })
    return jobs


def fetch_successfactors(params: dict) -> list[dict]:
    """SuccessFactors career sites (e.g. jobs.volkswagen-group.com) render results as
    server-side HTML tables - parse rows directly. base_url + search_path
    identify the site; pagination is ?startrow=N, 25 rows per page."""
    base = params["base_url"].rstrip("/")
    search_paths = params.get("search_paths") or [params["search_path"]]
    max_rows = params.get("max_rows", 200)

    jobs: dict[str, dict] = {}
    session = _session()
    session.headers["Accept"] = "text/html"
    for search_path in search_paths:
      for startrow in range(0, max_rows, 25):
        sep = "&" if "?" in search_path else "?"
        resp = session.get(f"{base}{search_path}{sep}startrow={startrow}", timeout=TIMEOUT)
        resp.raise_for_status()
        rows = re.findall(r'<tr class="data-row">(.*?)</tr>', resp.text, re.S)
        if not rows:
            break
        for row in rows:
            link = re.search(r'<a[^>]*class="jobTitle-link"[^>]*href="([^"]+)"[^>]*>([^<]+)</a>', row)
            if not link:
                link = re.search(r'<a href="([^"]+)"[^>]*class="jobTitle-link"[^>]*>([^<]+)</a>', row)
            if not link:
                continue
            href, title = link.group(1), link.group(2)
            # Rows contain several jobLocation spans (desktop/mobile variants),
            # some whitespace-only - take the first with actual text.
            location = ""
            for loc in re.findall(r'class="jobLocation[^"]*"[^>]*>\s*([^<]+)', row):
                loc = re.sub(r"\s+", " ", loc).strip()
                if loc:
                    location = loc
                    break
            jobs[href] = {
                "id": href.rstrip("/").rsplit("/", 1)[-1],
                "title": html_lib.unescape(title).strip(),
                "location": location,
                "url": base + html_lib.unescape(href),
            }
        if len(rows) < 25:
            break
    return list(jobs.values())


COUNTRY_NAMES = {"de": "Germany", "at": "Austria", "ch": "Switzerland"}


def fetch_smartrecruiters(params: dict) -> list[dict]:
    """SmartRecruiters' documented public postings API. `company` is the
    identifier from careers.smartrecruiters.com URLs (e.g. BoschGroup)."""
    company = params["company"]
    country = params.get("country", "de")
    url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    session = _session()

    jobs = []
    offset = 0
    while True:
        resp = session.get(url, params={"country": country, "limit": 100, "offset": offset},
                           timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        for post in data.get("content", []):
            loc = post.get("location") or {}
            country_name = COUNTRY_NAMES.get(loc.get("country", ""), loc.get("country", ""))
            jobs.append({
                "id": str(post.get("id")),
                "title": post.get("name", ""),
                "location": f"{loc.get('city', '')}, {country_name}".strip(", "),
                "url": f"https://jobs.smartrecruiters.com/{company}/{post.get('id')}",
            })
        offset += 100
        if offset >= data.get("totalFound", 0) or offset >= 1000:
            break
    return jobs


# Eightfold answers 429 after a short burst, so its calls are spaced well apart.
EIGHTFOLD_SEARCHES = ("intern", "werkstudent", "working student", "praktikum", "thesis")
_eightfold_throttle = _Throttle(2.0)


def _eightfold_get(session: requests.Session, url: str, query: dict) -> dict:
    return _eightfold_throttle.request(
        lambda: session.get(url, params=query, timeout=TIMEOUT)).json()


def fetch_eightfold(params: dict) -> list[dict]:
    """Eightfold-hosted career sites (Microsoft, Infineon, Qualcomm): the
    JSON search endpoint the site's own frontend calls. `host` is the careers
    hostname, `domain` the customer id shown in the site's API calls. Results
    come 10 per page and are location-filtered server-side."""
    host = params["host"]
    domain = params["domain"]
    location = params.get("location", "Germany")
    searches = params.get("searches") or EIGHTFOLD_SEARCHES
    max_per_search = params.get("max_per_search", 60)
    url = f"https://{host}/api/pcsx/search"
    session = _session()

    jobs: dict[str, dict] = {}
    for search in searches:
        start = 0
        while start < max_per_search:
            query = {"domain": domain, "query": search, "location": location, "start": start}
            data = _eightfold_get(session, url, query).get("data") or {}
            positions = data.get("positions") or []
            for pos in positions:
                places = pos.get("locations") or []
                codes = pos.get("standardizedLocations") or []
                # Postings can span countries; the standardized form ends in
                # the ISO code ("Stuttgart, BW, DE" or just "DE").
                german = (
                    any(re.search(r"(^|,\s*)DE$", c.strip()) for c in codes)
                    or any(re.search(r"germany|deutschland", pl, re.IGNORECASE) for pl in places)
                    or not codes
                )
                if not german:
                    continue
                job_id = str(pos.get("id"))
                jobs[job_id] = {
                    "id": job_id,
                    "title": pos.get("name", ""),
                    "location": _in_germany("; ".join(places)),
                    "url": f"https://{host}{pos.get('positionUrl') or '/careers/job/' + job_id}",
                }
            start += len(positions)
            if not positions or start >= data.get("count", 0):
                break
    return list(jobs.values())


def fetch_ashby(params: dict) -> list[dict]:
    """Ashby's documented public job-board API. `board` is the name from
    jobs.ashbyhq.com/<board>. Returns the whole board in one call."""
    board = params["board"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    resp = _session().get(url, timeout=TIMEOUT)
    resp.raise_for_status()

    def place(name: str, address: dict | None) -> str:
        country = ((address or {}).get("postalAddress") or {}).get("addressCountry") or ""
        name = name or ""
        if country and country.lower() not in name.lower():
            return f"{name}, {country}".strip(", ")
        return name

    jobs = []
    for job in resp.json().get("jobs", []):
        if job.get("isListed") is False:
            continue
        places = [place(job.get("location", ""), job.get("address"))]
        for extra in job.get("secondaryLocations") or []:
            places.append(place(extra.get("location", ""), extra.get("address")))
        jobs.append({
            "id": str(job.get("id")),
            "title": job.get("title", ""),
            "location": "; ".join(pl for pl in places if pl),
            "url": job.get("jobUrl", ""),
        })
    return jobs


def fetch_phenom(params: dict) -> list[dict]:
    """Phenom-hosted career sites (Cisco): the /widgets search call the site's
    frontend makes, filtered to one country server-side."""
    base = params["base_url"].rstrip("/")
    country = params.get("country", "Germany")
    lang = params.get("lang", "en_global")
    session = _session()

    jobs: dict[str, dict] = {}
    offset = 0
    while offset < 1000:
        body = {
            "lang": lang, "deviceType": "desktop", "country": "global",
            "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "",
            "subsearch": "", "from": offset, "jobs": True, "counts": True,
            "all_fields": ["category", "country", "state", "city", "type"],
            "size": 50, "clearAll": False, "jdsource": "facets",
            "isSliderEnable": False, "siteType": "external", "keywords": "",
            "global": True, "selected_fields": {"country": [country]},
            "locationData": {},
        }
        resp = session.post(f"{base}/widgets", json=body, timeout=TIMEOUT)
        resp.raise_for_status()
        result = resp.json().get("refineSearch") or {}
        batch = (result.get("data") or {}).get("jobs") or []
        for job in batch:
            job_id = str(job.get("jobId") or job.get("jobSeqNo"))
            jobs[job_id] = {
                "id": job_id,
                "title": job.get("title", ""),
                "location": job.get("location") or job.get("cityStateCountry") or country,
                "url": f"{base}/global/en/job/{job_id}",
            }
        offset += len(batch)
        if not batch or offset >= result.get("totalHits", 0):
            break
    return list(jobs.values())


def fetch_jibe(params: dict) -> list[dict]:
    """Jibe (iCIMS) career sites (AMD): /api/jobs with a country filter."""
    base = params["base_url"].rstrip("/")
    country = params.get("country", "Germany")
    session = _session()

    jobs: dict[str, dict] = {}
    page = 1
    while page <= 20:
        resp = session.get(f"{base}/api/jobs",
                           params={"country": country, "page": page, "limit": 100},
                           timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("jobs") or []
        for entry in batch:
            job = entry.get("data") or {}
            job_id = str(job.get("req_id") or job.get("slug"))
            location = ", ".join(x for x in (job.get("city"), job.get("country")) if x)
            jobs[job_id] = {
                "id": job_id,
                "title": job.get("title", ""),
                "location": location or job.get("location_name", ""),
                "url": (job.get("meta_data") or {}).get("canonical_url")
                       or f"{base}/jobs/{job.get('slug')}",
            }
        if not batch or len(jobs) >= data.get("totalCount", 0):
            break
        page += 1
    return list(jobs.values())


def fetch_ibm(params: dict) -> list[dict]:
    """IBM's careers search API (the one ibm.com/careers/search calls),
    filtered to one country server-side."""
    country = params.get("country", "Germany")
    url = "https://www-api.ibm.com/search/api/v2"
    session = _session()

    jobs: dict[str, dict] = {}
    offset = 0
    while offset < 1000:
        body = {
            "appId": "careers", "scopes": ["careers2"],
            "query": {"bool": {"must": []}},
            "post_filter": {"bool": {"must": [{"term": {"field_keyword_05": country}}]}},
            "size": 100, "from": offset, "sort": [{"dcdate": "desc"}],
            "lang": "zz", "localeSelector": {}, "sm": {"query": "", "lang": "zz"},
            "_source": ["_id", "title", "url", "field_keyword_05", "field_keyword_19"],
        }
        resp = session.post(url, json=body, timeout=TIMEOUT)
        resp.raise_for_status()
        hits = resp.json().get("hits") or {}
        batch = hits.get("hits") or []
        for hit in batch:
            source = hit.get("_source") or {}
            job_url = source.get("url", "")
            # field_keyword_19 is "City, CC" or "Multiple Cities".
            city = re.sub(r",\s*[A-Z]{2}$", "", source.get("field_keyword_19") or "")
            # The index's own _id is a content hash; the jobId in the URL
            # is what stays the same for the life of a posting.
            id_match = re.search(r"jobId=(\d+)", job_url)
            job_id = id_match.group(1) if id_match else str(hit.get("_id") or job_url)
            jobs[job_id] = {
                "id": job_id,
                "title": source.get("title", ""),
                "location": ", ".join(x for x in (city, source.get("field_keyword_05")) if x),
                "url": job_url,
            }
        offset += len(batch)
        if not batch or offset >= (hits.get("total") or {}).get("value", 0):
            break
    return list(jobs.values())


def fetch_oracle(params: dict) -> list[dict]:
    """Oracle Recruiting Cloud career sites (Oracle's own): the public REST
    resource behind the candidate site. `location_id` is the site's id for
    the country - it shows up as locationId in the URL when you pick a
    country filter on the careers page."""
    host = params["host"]
    site_number = params["site_number"]
    site_name = params.get("site_name", "jobsearch")
    location_id = params["location_id"]
    url = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    session = _session()

    jobs: dict[str, dict] = {}
    offset = 0
    while offset < 1000:
        finder = (f"findReqs;siteNumber={site_number},locationId={location_id},"
                  f"limit=100,offset={offset},sortBy=POSTING_DATES_DESC")
        # Without the expand the API reports a total but an empty list.
        query = {"onlyData": "true", "expand": "requisitionList.secondaryLocations",
                 "finder": finder}
        resp = session.get(url, params=query, timeout=30)
        resp.raise_for_status()
        result = (resp.json().get("items") or [{}])[0]
        batch = result.get("requisitionList") or []
        for req in batch:
            job_id = str(req.get("Id"))
            jobs[job_id] = {
                "id": job_id,
                "title": req.get("Title", ""),
                "location": req.get("PrimaryLocation", ""),
                "url": f"https://{host}/hcmUI/CandidateExperience/en/sites/{site_name}/job/{job_id}",
            }
        offset += len(batch)
        if not batch or offset >= result.get("TotalJobsCount", 0):
            break
    return list(jobs.values())


def fetch_tiktok(params: dict) -> list[dict]:
    """TikTok / ByteDance careers API. Its location filter only accepts city
    codes (a country code returns nothing), so companies.yaml lists the codes
    of the German offices; the country is verified on each result."""
    location_codes = params["location_codes"]
    url = "https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts"
    session = _session()
    session.headers["website-path"] = "tiktok"

    jobs: dict[str, dict] = {}
    offset = 0
    while offset < 1000:
        body = {"recruitment_id_list": [], "location_code_list": location_codes,
                "keyword": "", "limit": 100, "offset": offset}
        resp = session.post(url, json=body, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json().get("data") or {}
        batch = data.get("job_post_list") or []
        for post in batch:
            city = post.get("city_info") or {}
            root = city
            while root.get("parent"):
                root = root["parent"]
            job_id = str(post.get("id"))
            jobs[job_id] = {
                "id": job_id,
                "title": post.get("title", ""),
                "location": ", ".join(x for x in (city.get("en_name"), root.get("en_name")) if x),
                "url": f"https://lifeattiktok.com/search/{job_id}",
            }
        offset += len(batch)
        if not batch or offset >= data.get("count", 0):
            break
    return list(jobs.values())


def fetch_avature(params: dict) -> list[dict]:
    """Avature career sites (Siemens): server-rendered search result pages.
    The country filter on these sites needs opaque per-site option ids, so
    instead run the configured keyword searches and keep postings whose
    listed country matches. Pages are fixed at 6 results (the site ignores
    larger page sizes, and its RSS feed stops at 20 items), which makes this
    the most request-heavy source. The searches run side by side to keep the
    run short; each one still walks its own pages one at a time."""
    base = params["base_url"].rstrip("/")
    searches = params["searches"]
    country = params.get("country", "Germany")
    max_pages = params.get("max_pages", 60)

    def span(block: str, cls: str) -> str:
        match = re.search(rf'class="list-item-{cls}">([^<]*)<', block)
        return html_lib.unescape(match.group(1)).strip() if match else ""

    def run_search(search: str) -> dict[str, dict]:
        session = _session()
        session.headers["Accept"] = "text/html"
        jobs: dict[str, dict] = {}
        seen_in_search: set[str] = set()
        for page in range(max_pages):
            resp = session.get(f"{base}/SearchJobs/{quote(search)}/",
                               params={"folderOffset": page * 6}, timeout=TIMEOUT)
            resp.raise_for_status()
            articles = re.findall(r'<article class="article article--result.*?</article>',
                                  resp.text, re.S)
            fresh = 0
            for article in articles:
                link = re.search(r'<a class="link" href="([^"]*/JobDetail/[^"]+)"[^>]*>(.*?)</a>',
                                 article, re.S)
                if not link:
                    continue
                url = html_lib.unescape(link.group(1))
                job_id = url.rstrip("/").rsplit("/", 1)[-1]
                if job_id in seen_in_search:
                    continue
                seen_in_search.add(job_id)
                fresh += 1
                if span(article, "jobCountry").lower() != country.lower():
                    continue
                title = re.sub(r"\s+", " ", html_lib.unescape(link.group(2))).strip()
                places = [span(article, c) for c in ("jobCity", "jobState", "jobCountry")]
                jobs[job_id] = {
                    "id": job_id,
                    "title": title,
                    "location": ", ".join(pl for pl in places if pl),
                    "url": url,
                }
            # A short page, or one that only repeats earlier results, is the end.
            if len(articles) < 6 or not fresh:
                break
        return jobs

    merged: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(searches))) as pool:
        for result in pool.map(run_search, searches):
            merged.update(result)
    return list(merged.values())


BROWSER_BINARIES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")


def _render_page(url: str, ready) -> str:
    """Load a page in headless Chrome/Chromium and return its DOM after the
    page's JavaScript has run - for sites whose content only exists once
    rendered. Uses whatever browser is installed (GitHub's ubuntu runners
    ship Google Chrome; set CHROME_BIN to point somewhere else) instead of
    adding a browser-automation dependency. `ready(dom)` says whether the
    content actually rendered."""
    binary = os.environ.get("CHROME_BIN") or next(
        (path for path in map(shutil.which, BROWSER_BINARIES) if path), None)
    if not binary:
        raise RuntimeError("no Chrome/Chromium installed (or set CHROME_BIN)")
    # --virtual-time-budget lets the page's scripts and requests settle
    # before the DOM is dumped. The sandbox stays on where it works; CI
    # runners often can't start it, so the second attempt goes without.
    for sandbox_flags in ([], ["--no-sandbox"]):
        command = [binary, "--headless=new", "--disable-gpu", *sandbox_flags,
                   "--virtual-time-budget=20000", "--window-size=1400,3000",
                   "--dump-dom", url]
        try:
            result = subprocess.run(command, capture_output=True, timeout=90)
        except subprocess.TimeoutExpired:
            continue
        dom = result.stdout.decode("utf-8", errors="replace")
        if ready(dom):
            return dom
    raise RuntimeError("page did not render its content (blocked, or the layout changed)")


def fetch_meta(params: dict) -> list[dict]:
    """Meta's careers site only shows postings after its JavaScript ran, so
    this renders the job search in a headless browser and reads the result
    cards. `search` goes into the site's own search box, which also matches
    locations - "Germany" returns the postings with a German office. (The
    site's office filter wants exact city names; a country there finds
    nothing, which is why the old watched URL was always empty.)"""
    search = params.get("search", "Germany")
    max_pages = params.get("max_pages", 5)
    base = "https://www.metacareers.com"

    def rendered(dom: str) -> bool:
        # The result counter ("3 Items") appears even when nothing matches.
        return bool(re.search(r">\s*[\d,]+ Items?\s*<", dom))

    jobs: dict[str, dict] = {}
    pages = 1
    page = 1
    while page <= min(pages, max_pages):
        url = f"{base}/jobsearch/?q={quote(search)}" + (f"&page={page}" if page > 1 else "")
        dom = _render_page(url, rendered)
        total = re.search(r"Page\s+\d+\s+of\s+(\d+)", re.sub(r"<[^>]+>", " ", dom))
        pages = int(total.group(1)) if total else 1
        for job_id, card in re.findall(
                r'<a[^>]*href="/profile/job_details/(\d+)"[^>]*>(.*?)</a>', dom, re.S):
            heading = re.search(r"<h3[^>]*>(.*?)</h3>", card, re.S)
            if not heading:
                continue
            title = html_lib.unescape(re.sub(r"<[^>]+>", "", heading.group(1))).strip()
            # The first run of <span>s after the heading (and its bookmark
            # icon) lists the offices, separated by dot spans.
            rest = card[heading.end():].rsplit("</svg>", 1)[-1]
            spans = re.search(r"<div[^>]*>((?:\s*<span[^>]*>[^<]*</span>)+)\s*</div>", rest)
            places = [html_lib.unescape(s).strip()
                      for s in re.findall(r"<span[^>]*>([^<]*)</span>", spans.group(1))] if spans else []
            places = [pl for pl in places if pl and pl != "⋅"]
            location = "; ".join(places)
            # Long office lists are cut off ("+22 more"), which can hide the
            # German office the search matched on.
            if any(re.fullmatch(r"\+\d+ more", pl) for pl in places) \
                    and search.lower() not in location.lower():
                location += f" (matched search: {search})"
            jobs[job_id] = {
                "id": job_id,
                "title": title,
                "location": location,
                "url": f"{base}/profile/job_details/{job_id}",
            }
        page += 1
    return list(jobs.values())


# Mirrors the keyword list in companies.yaml. Duplicated here because the
# watcher must pre-filter page text itself - a raw page has hundreds of lines
# and only keyword lines are meaningful to diff.
WATCH_PATTERNS = re.compile(
    r"\bintern(ship)?s?\b|praktik|werkstudent|working student|(?<!syn)thesis\b|abschlussarbeit",
    re.IGNORECASE,
)


def fetch_watch(params: dict) -> list[dict]:
    """Generic page watcher for career pages with no usable API. Fetches the
    page, extracts text lines that mention internship keywords, and reports
    each as a pseudo-posting whose id is a digit-stripped hash of the line -
    so a NEW line (a new posting title appearing on the page) triggers one
    alert linking to the page. JS-rendered pages yield no lines and simply
    never alert; fetch errors soft-fail to [] because watchers are
    best-effort by design (the click-through link remains on the dashboard).
    """
    import hashlib

    url = params["url"]
    try:
        session = _session()
        session.headers["Accept"] = "text/html"
        resp = session.get(url, timeout=TIMEOUT)
        if resp.status_code != 200:
            return []
        text = resp.text
    except requests.RequestException:
        return []

    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html_lib.unescape(text)

    jobs = []
    seen_lines = set()
    UI_NOISE = ("searched for", "search result", "cookie", "privacy", "sign in",
                "subscribe", "newsletter", "no result", "filter")
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not (12 <= len(line) <= 160) or not WATCH_PATTERNS.search(line):
            continue
        if any(n in line.lower() for n in UI_NOISE):
            continue
        # Strip digits before hashing so counters ("Praktikum (23)") and
        # dates ("posted 3 days ago") don't churn out fresh ids every run.
        key = re.sub(r"\d+", "", line.lower())
        if key in seen_lines:
            continue
        seen_lines.add(key)
        jobs.append({
            "id": hashlib.sha1(key.encode()).hexdigest()[:16],
            "title": line,
            "location": "",
            "url": url,
        })
        if len(jobs) >= 40:
            break
    return jobs


ADAPTERS = {
    "amazon": fetch_amazon,
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "workday": fetch_workday,
    "apple": fetch_apple,
    "successfactors": fetch_successfactors,
    "smartrecruiters": fetch_smartrecruiters,
    "eightfold": fetch_eightfold,
    "ashby": fetch_ashby,
    "phenom": fetch_phenom,
    "jibe": fetch_jibe,
    "ibm": fetch_ibm,
    "oracle": fetch_oracle,
    "tiktok": fetch_tiktok,
    "avature": fetch_avature,
    "meta": fetch_meta,
    "watch": fetch_watch,
}
