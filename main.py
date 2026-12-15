"""
Internship scanner: watches employer career sites for internships in Germany
and emails you when a new one appears.

Run manually:      python main.py
Run on a schedule:  see .github/workflows/scan.yml

What each run does:
  1. Loads companies.yaml.
  2. For every company with a working adapter, fetches current listings and
     keeps the ones that look like an internship based in Germany.
  3. Compares against data/seen_jobs.json (everything seen on a previous run).
  4. Emails you only the NEW postings since last run (if email env vars are set).
  5. Rewrites overview.md and report.html with the full current picture,
     including links to the pages that can only be watched, not queried.
  6. Saves the updated seen list back to data/seen_jobs.json.
"""

from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import yaml

import report
from adapters import ADAPTERS

ROOT = Path(__file__).parent
SEEN_PATH = ROOT / "data" / "seen_jobs.json"
OVERVIEW_PATH = ROOT / "overview.md"
REPORT_PATH = ROOT / "report.html"


def load_config() -> dict:
    with open(ROOT / "companies.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_seen() -> dict:
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    return {}


def save_seen(seen: dict) -> None:
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    SEEN_PATH.write_text(
        json.dumps(seen, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )


def matches_internship(title: str, keywords: list[str]) -> bool:
    # Keywords are regexes (case-insensitive). Plain words act as substring
    # matches; anchored patterns like \bintern(ship)?s?\b avoid false positives
    # such as "Internal Controls" or "International Procurement".
    return any(re.search(k, title, re.IGNORECASE) for k in keywords)


def germany_pattern(germany_locations: list[str]) -> re.Pattern:
    # Entries match as whole words, so a short city name can't fire inside a
    # longer one ("Hof" in "Hoffman Estates", "Ulm" in "Culmore"). The word
    # boundary is only added next to a letter/digit, which keeps entries like
    # ", de," working as plain text.
    parts = []
    for entry in germany_locations:
        entry = entry.lower()
        left = r"(?<!\w)" if entry[0].isalnum() else ""
        right = r"(?!\w)" if entry[-1].isalnum() else ""
        parts.append(left + re.escape(entry) + right)
    return re.compile("|".join(parts))


def matches_germany(location: str, pattern: re.Pattern) -> bool:
    return bool(pattern.search((location or "").lower()))


def collect_jobs(config: dict) -> tuple[list[dict], list[dict], list[tuple[str, str]], list[tuple[str, int, str]]]:
    keywords = config["keywords"]
    germany = germany_pattern(config["germany_locations"])

    found: list[dict] = []
    manual: list[dict] = []
    failures: list[tuple[str, str]] = []
    checked: list[tuple[str, int, str]] = []

    def fetch(company: dict) -> tuple[list[dict] | None, str | None]:
        adapter = ADAPTERS.get(company["platform"])
        if adapter is None:
            return None, f"unknown platform '{company['platform']}'"
        try:
            return adapter(company.get("params", {})), None
        except Exception as exc:  # noqa: BLE001 - one bad company must not kill the run
            return None, f"{type(exc).__name__}: {exc}"

    # Each company talks to a different site, so fetch them side by side -
    # the run then takes as long as the slowest source, not the sum of all.
    # Results are still processed in companies.yaml order below.
    to_fetch = [c for c in config["companies"] if c["platform"] != "manual"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = dict(zip((c["name"] for c in to_fetch), pool.map(fetch, to_fetch)))

    for company in config["companies"]:
        name = company["name"]
        platform = company["platform"]
        params = company.get("params", {})

        if platform == "manual":
            manual.append({"company": name, "url": params.get("url", "")})
            continue

        # Watched pages keep their click-through link in the report in
        # addition to being diffed for changes.
        if platform == "watch":
            manual.append({"company": name, "url": params.get("url", "")})

        raw_jobs, error = fetched[name]
        if raw_jobs is None:
            failures.append((name, error))
            continue

        skip_location = company.get("skip_location_filter", False)
        kind = "watch" if platform == "watch" else "api"
        n_matches = 0
        seen_ids: set[str] = set()
        for job in raw_jobs:
            if not matches_internship(job.get("title", ""), keywords):
                continue
            if not skip_location and not matches_germany(job.get("location", ""), germany):
                continue
            if job.get("id") in seen_ids:
                continue
            seen_ids.add(job.get("id"))
            n_matches += 1
            found.append({
                "company": name,
                "title": job.get("title", ""),
                "location": job.get("location", ""),
                "url": job.get("url", ""),
                "id": f"{name}:{job.get('id')}",
                "kind": kind,
            })
        checked.append((name, n_matches, kind))

    return found, manual, failures, checked


def write_overview(found: list[dict], manual: list[dict], failures: list[tuple[str, str]]) -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    api_jobs = [j for j in found if j.get("kind") != "watch"]
    watch_hits = [j for j in found if j.get("kind") == "watch"]
    lines = ["# Germany internship overview", "", f"_Last updated: {now}_", ""]

    lines.append(f"## Automated matches ({len(api_jobs)})")
    lines.append("")
    if api_jobs:
        by_company: dict[str, list[dict]] = {}
        for job in sorted(api_jobs, key=lambda j: j["company"]):
            by_company.setdefault(job["company"], []).append(job)
        for company, jobs in by_company.items():
            lines.append(f"### {company}")
            for job in jobs:
                lines.append(f"- [{job['title']}]({job['url']}) — {job['location']}")
            lines.append("")
    else:
        lines.append("_No matching internships found in the automated sources right now._")
        lines.append("")

    lines.append(f"## Watched pages ({len(manual)})")
    lines.append("")
    lines.append(
        "These employers have no usable job API, so their career pages are "
        "monitored for changes instead: internship-related text spotted on the "
        "page is diffed between runs, and anything new triggers an alert. "
        "JS-only pages can't be watched this way - use the links directly."
    )
    lines.append("")
    watch_by_company: dict[str, list[dict]] = {}
    for hit in watch_hits:
        watch_by_company.setdefault(hit["company"], []).append(hit)
    for entry in sorted(manual, key=lambda m: m["company"]):
        hits = watch_by_company.get(entry["company"], [])
        suffix = f" — {len(hits)} internship mention(s) on page" if hits else ""
        lines.append(f"- [{entry['company']}]({entry['url']}){suffix}")
    lines.append("")

    if failures:
        lines.append(f"## Sources that failed this run ({len(failures)})")
        lines.append("")
        lines.append(
            "These likely need their adapter updated - the employer probably changed "
            "their career site. See README.md for how to fix."
        )
        lines.append("")
        for name, err in failures:
            lines.append(f"- **{name}**: {err}")
        lines.append("")

    OVERVIEW_PATH.write_text("\n".join(lines), encoding="utf-8")


def send_email(new_jobs: list[dict]) -> None:
    email_address = os.environ.get("EMAIL_ADDRESS")
    email_password = os.environ.get("EMAIL_APP_PASSWORD")
    email_to = os.environ.get("EMAIL_TO")

    if not (email_address and email_password and email_to):
        print(
            "Email not configured (EMAIL_ADDRESS / EMAIL_APP_PASSWORD / EMAIL_TO "
            "env vars) - skipping notification."
        )
        return

    import smtplib
    from email.mime.text import MIMEText

    lines = [f"{len(new_jobs)} new internship posting(s) / page change(s) found:", ""]
    for job in new_jobs:
        if job.get("kind") == "watch":
            lines.append(f"[page change] {job['company']} - new on page: \"{job['title']}\"")
        else:
            lines.append(f"{job['company']} - {job['title']} ({job['location']})")
        lines.append(job["url"])
        lines.append("")

    msg = MIMEText("\n".join(lines))
    msg["Subject"] = f"New Germany internship postings ({len(new_jobs)})"
    msg["From"] = email_address
    msg["To"] = email_to

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(email_address, email_password)
        server.sendmail(email_address, [email_to], msg.as_string())

    print(f"Sent email with {len(new_jobs)} new posting(s).")


def main() -> None:
    config = load_config()
    seen = load_seen()

    found, manual, failures, checked = collect_jobs(config)

    new_jobs = [job for job in found if job["id"] not in seen]
    new_ids = {job["id"] for job in new_jobs}

    write_overview(found, manual, failures)
    REPORT_PATH.write_text(
        report.render(found, manual, failures, checked, new_ids), encoding="utf-8"
    )

    if new_jobs:
        send_email(new_jobs)
    else:
        print("No new postings since last run.")

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for job in found:
        seen.setdefault(job["id"], today)
    save_seen(seen)

    print(f"Automated matches: {len(found)} | new this run: {len(new_jobs)} | "
          f"manual-check sources: {len(manual)} | failed sources: {len(failures)}")

    if failures:
        print(f"{len(failures)} source(s) failed this run:", file=sys.stderr)
        for name, err in failures:
            print(f"  - {name}: {err}", file=sys.stderr)


if __name__ == "__main__":
    main()
