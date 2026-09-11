"""
Adapters for pulling job listings from each employer's career site.

Each adapter takes the `params` dict for that company from companies.yaml and
returns a list of normalized job dicts:

    {"id": str, "title": str, "location": str, "url": str}

Adapters should return everything they find without keyword/location filtering
(that happens once, centrally, in main.py) - except where the API itself takes
a location/country filter, which is a free performance win.

main.py wraps every adapter call in a try/except, so one company's API
changing shape doesn't take the rest of the run down with it.
"""

from __future__ import annotations

import html as html_lib
import re

import requests

USER_AGENT = "germany-internship-finder/1.0 (personal project, low-frequency polling)"
TIMEOUT = 20


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def fetch_amazon(params: dict) -> list[dict]:
    country = params.get("country_code", "DEU")
    url = "https://www.amazon.jobs/en/search.json"
    query = {
        "normalized_country_code[]": country,
        "offset": 0,
        "result_limit": 100,
        "sort": "recent",
    }
    resp = _session().get(url, params=query, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    jobs = []
    for job in data.get("jobs", []):
        jobs.append({
            "id": str(job.get("id_icims") or job.get("id")),
            "title": job.get("title", ""),
            "location": job.get("normalized_location", ""),
            "url": "https://www.amazon.jobs" + job.get("job_path", ""),
        })
    return jobs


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
        jobs.append({
            "id": str(job.get("id")),
            "title": job.get("text", ""),
            "location": (job.get("categories") or {}).get("location", ""),
            "url": job.get("hostedUrl", ""),
        })
    return jobs


def fetch_workday(params: dict) -> list[dict]:
    tenant = params["tenant"]
    wd_host = params["wd_host"]
    site = params["site"]
    base = f"https://{tenant}.{wd_host}.myworkdayjobs.com"
    api_url = f"{base}/wday/cxs/{tenant}/{site}/jobs"

    jobs: dict[str, dict] = {}
    # Workday's search is full-text, not a Germany filter, so we run a couple of
    # keyword passes and rely on main.py's location filter on locationsText.
    for search_text in ("intern", "werkstudent"):
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": search_text}
        resp = _session().post(api_url, json=body, timeout=TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        for posting in data.get("jobPostings", []):
            path = posting.get("externalPath", "")
            jobs[path] = {
                "id": path or posting.get("title"),
                "title": posting.get("title", ""),
                "location": posting.get("locationsText", ""),
                "url": base + "/" + site + path,
            }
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


def fetch_microsoft(params: dict) -> list[dict]:
    url = "https://gcsservices.careers.microsoft.com/search/api/v1/search"
    query = {"lc": "Germany", "q": "intern", "l": "en_us", "pgSz": 100}
    resp = _session().get(url, params=query, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    result = data.get("operationResult", {}).get("result", {})
    jobs = []
    for job in result.get("jobs", []):
        job_id = job.get("jobId")
        jobs.append({
            "id": str(job_id),
            "title": job.get("title", ""),
            "location": job.get("properties", {}).get("primaryLocation", ""),
            "url": f"https://jobs.careers.microsoft.com/global/en/job/{job_id}",
        })
    return jobs


def fetch_successfactors(params: dict) -> list[dict]:
    """SuccessFactors career sites (e.g. jobs.sap.com) render results as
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
                "url": base + href,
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


# Mirrors the keyword list in companies.yaml. Duplicated here because the
# watcher must pre-filter page text itself - a raw page has hundreds of lines
# and only keyword lines are meaningful to diff.
WATCH_PATTERNS = re.compile(
    r"\bintern(ship)?s?\b|praktik|werkstudent|working student|\bthesis\b|abschlussarbeit",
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
    "microsoft": fetch_microsoft,
    "successfactors": fetch_successfactors,
    "smartrecruiters": fetch_smartrecruiters,
    "watch": fetch_watch,
}
