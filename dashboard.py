"""
Generates dashboard.html - a self-contained visual overview of the current
internship picture. Called from main.py on every run, so the dashboard is
always as fresh as the last check. No external assets: works opened locally,
committed to GitHub, or served via GitHub Pages.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone

STYLE = """
:root {
  --bg: #F5F7FA;
  --surface: #FFFFFF;
  --ink: #17223B;
  --muted: #5A6B85;
  --border: #DCE3EE;
  --accent: #2B59C3;
  --accent-soft: #E6EDFB;
  --good: #1F7A4D;
  --good-soft: #E2F2E9;
  --warn: #96690F;
  --warn-soft: #F7EED8;
  --bad: #A83232;
  --bad-soft: #F9E6E6;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0E1420;
    --surface: #161F2E;
    --ink: #E8EDF5;
    --muted: #93A2B8;
    --border: #253145;
    --accent: #7DA2F5;
    --accent-soft: #1D2C4D;
    --good: #4CC38A;
    --good-soft: #143327;
    --warn: #E0A94E;
    --warn-soft: #382B12;
    --bad: #E27C7C;
    --bad-soft: #3C1D1D;
  }
}
:root[data-theme="light"] {
  --bg: #F5F7FA; --surface: #FFFFFF; --ink: #17223B; --muted: #5A6B85;
  --border: #DCE3EE; --accent: #2B59C3; --accent-soft: #E6EDFB;
  --good: #1F7A4D; --good-soft: #E2F2E9; --warn: #96690F; --warn-soft: #F7EED8;
  --bad: #A83232; --bad-soft: #F9E6E6;
}
:root[data-theme="dark"] {
  --bg: #0E1420; --surface: #161F2E; --ink: #E8EDF5; --muted: #93A2B8;
  --border: #253145; --accent: #7DA2F5; --accent-soft: #1D2C4D;
  --good: #4CC38A; --good-soft: #143327; --warn: #E0A94E; --warn-soft: #382B12;
  --bad: #E27C7C; --bad-soft: #3C1D1D;
}

* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
.wrap { max-width: 1060px; margin: 0 auto; padding: 40px 24px 64px; }

a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  border-radius: 3px;
}

.mono {
  font-family: ui-monospace, "SF Mono", "Cascadia Mono", Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

header { margin-bottom: 28px; }
.eyebrow {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
  margin: 0 0 6px;
}
h1 {
  margin: 0 0 6px;
  font-size: clamp(24px, 4vw, 34px);
  font-weight: 700;
  letter-spacing: -0.02em;
  text-wrap: balance;
}
.updated { color: var(--muted); font-size: 13px; margin: 0; }

.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 14px;
  margin: 28px 0 36px;
}
.tile {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px 18px;
}
.tile .label {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--muted);
  margin: 0 0 8px;
}
.tile .value {
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.02em;
  line-height: 1.1;
  margin: 0;
}
.tile .value small {
  font-size: 15px;
  font-weight: 500;
  color: var(--muted);
  letter-spacing: 0;
}
.tile.alert .value { color: var(--bad); }

.cols {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 32px;
  align-items: start;
}
@media (max-width: 760px) { .cols { grid-template-columns: minmax(0, 1fr); } }

h2 {
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--muted);
  margin: 0 0 14px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border);
}

.company { margin-bottom: 26px; }
.company-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}
.company-head h3 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.01em;
}
.count {
  font-size: 12px;
  color: var(--muted);
}
.job {
  display: block;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 16px;
  margin-bottom: 8px;
  color: inherit;
}
.job:hover {
  text-decoration: none;
  border-color: var(--accent);
}
.job .title {
  font-weight: 600;
  font-size: 15px;
  color: var(--ink);
  margin: 0;
}
.job:hover .title { color: var(--accent); }
.job .meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  font-size: 13px;
  color: var(--muted);
}
.chip {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  padding: 1px 8px;
  border-radius: 999px;
}
.chip.new { background: var(--accent-soft); color: var(--accent); }

.empty {
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: 8px;
  padding: 20px;
  color: var(--muted);
  font-size: 14px;
}

.sources { list-style: none; margin: 0 0 32px; padding: 0; }
.sources li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 2px;
  font-size: 14px;
  border-bottom: 1px solid var(--border);
}
.sources li:last-child { border-bottom: none; }
.dot {
  width: 8px; height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.dot.ok { background: var(--good); }
.dot.fail { background: var(--bad); }
.sources .n { margin-left: auto; font-size: 13px; color: var(--muted); }
.sources .err {
  margin-left: auto;
  font-size: 12px;
  color: var(--bad);
  max-width: 55%;
  text-align: right;
}

.manual-list { display: flex; flex-direction: column; gap: 6px; margin-bottom: 8px; }
.manual-link {
  display: flex;
  align-items: center;
  gap: 10px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 14px;
  font-size: 14px;
  font-weight: 500;
  color: var(--ink);
}
.manual-link:hover { text-decoration: none; border-color: var(--warn); }
.manual-link .arrow { color: var(--muted); font-size: 13px; }
.manual-link .visited { margin-left: auto; font-size: 11px; color: var(--muted); }
.signal-count { font-size: 11px; color: var(--warn); }
.manual-link .chip.new { flex-shrink: 0; }
.side-note { font-size: 12.5px; color: var(--muted); margin: 10px 0 0; }

footer {
  margin-top: 48px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  font-size: 12.5px;
  color: var(--muted);
}
"""


def _job_card(job: dict, is_new: bool) -> str:
    title = html.escape(job["title"].strip())
    location = html.escape(job["location"])
    url = html.escape(job["url"], quote=True)
    new_chip = '<span class="chip new">New</span>' if is_new else ""
    return (
        f'<a class="job" href="{url}" target="_blank" rel="noopener">'
        f'<p class="title">{title}</p>'
        f'<div class="meta"><span>{location}</span>{new_chip}</div>'
        f"</a>"
    )


def render(found: list[dict], manual: list[dict], failures: list[tuple[str, str]],
           checked: list[tuple[str, int, str]], new_ids: set[str]) -> str:
    """Returns the full standalone HTML document for dashboard.html."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    api_jobs = [j for j in found if j.get("kind") != "watch"]
    watch_hits = [j for j in found if j.get("kind") == "watch"]
    n_new = sum(1 for j in found if j["id"] in new_ids)
    n_sources = len(checked) + len(failures)

    by_company: dict[str, list[dict]] = {}
    for job in sorted(api_jobs, key=lambda j: j["company"]):
        by_company.setdefault(job["company"], []).append(job)

    if by_company:
        companies_html = []
        for company, jobs in by_company.items():
            cards = "\n".join(_job_card(j, j["id"] in new_ids) for j in jobs)
            n = len(jobs)
            companies_html.append(
                f'<div class="company"><div class="company-head">'
                f"<h3>{html.escape(company)}</h3>"
                f'<span class="count mono">{n} open</span></div>\n{cards}</div>'
            )
        listings = "\n".join(companies_html)
    else:
        listings = ('<div class="empty">No matching internships in the automated '
                    "sources right now. The manual-check companies on the right "
                    "may still have openings.</div>")

    source_items = []
    api_sources = sorted(c for c in checked if c[2] != "watch")
    watch_sources = sorted(c for c in checked if c[2] == "watch")
    for name, count, _ in api_sources:
        source_items.append(
            f'<li><span class="dot ok"></span>{html.escape(name)}'
            f'<span class="n mono">{count} match{"es" if count != 1 else ""}</span></li>'
        )
    for name, err in sorted(failures):
        source_items.append(
            f'<li><span class="dot fail"></span>{html.escape(name)}'
            f'<span class="err">{html.escape(err[:80])}</span></li>'
        )
    sources_html = "\n".join(source_items)

    watch_by_company: dict[str, list[dict]] = {}
    for hit in watch_hits:
        watch_by_company.setdefault(hit["company"], []).append(hit)

    manual_items = []
    for m in sorted(manual, key=lambda m: m["company"]):
        name = m["company"]
        hits = watch_by_company.get(name, [])
        n_new_here = sum(1 for h in hits if h["id"] in new_ids)
        badge = ""
        if n_new_here:
            badge = f'<span class="chip new">{n_new_here} new</span>'
        elif hits:
            badge = f'<span class="signal-count mono">{len(hits)} mentions</span>'
        manual_items.append(
            f'<a class="manual-link" data-key="{html.escape(name, quote=True)}" '
            f'href="{html.escape(m["url"], quote=True)}" target="_blank" rel="noopener">'
            f'{html.escape(name)}{badge}'
            f'<span class="visited mono"></span>'
            f'<span class="arrow">check &#8599;</span></a>'
        )
    manual_html = "\n".join(manual_items)

    tiles_alert = " alert" if failures else ""
    body = f"""
<div class="wrap">
  <header>
    <p class="eyebrow">Germany &middot; Big Tech &middot; Internships</p>
    <h1>Internship radar</h1>
    <p class="updated">Last checked <span class="mono">{now}</span> &middot; refreshes automatically on schedule</p>
  </header>

  <div class="tiles">
    <div class="tile">
      <p class="label">Open postings</p>
      <p class="value mono">{len(api_jobs)}</p>
    </div>
    <div class="tile">
      <p class="label">Companies hiring</p>
      <p class="value mono">{len(by_company)}</p>
    </div>
    <div class="tile">
      <p class="label">New this run</p>
      <p class="value mono">{n_new}</p>
    </div>
    <div class="tile{tiles_alert}">
      <p class="label">Sources healthy</p>
      <p class="value mono">{len(checked)}<small> / {n_sources}</small></p>
    </div>
  </div>

  <div class="cols">
    <section>
      <h2>Open internships &mdash; automated sources</h2>
      {listings}
    </section>

    <aside>
      <h2>Source health</h2>
      <ul class="sources">
        {sources_html}
      </ul>

      <h2>Watched pages</h2>
      <div class="manual-list">
        {manual_html}
      </div>
      <p class="side-note">No usable job API here, so each page is monitored for
      changes: new internship-related text triggers an email alert. Pages that
      render only via JavaScript can't be watched &mdash; click through
      occasionally. Links remember when you last visited them (on this device).</p>
    </aside>
  </div>

  <script>
  (function () {{
    var links = document.querySelectorAll(".manual-link[data-key]");
    var DAY = 86400000;
    links.forEach(function (a) {{
      var key = "visited:" + a.dataset.key;
      var el = a.querySelector(".visited");
      var ts = localStorage.getItem(key);
      if (ts && el) {{
        var days = Math.floor((Date.now() - Number(ts)) / DAY);
        el.textContent = days === 0 ? "seen today" : "seen " + days + "d ago";
      }}
      a.addEventListener("click", function () {{
        localStorage.setItem(key, String(Date.now()));
        if (el) el.textContent = "seen today";
      }});
    }});
  }})();
  </script>

  <footer>
    Generated by the internship finder &middot; postings filtered for
    internship / working-student keywords (EN + DE) and German locations &middot;
    LinkedIn intentionally excluded (ToS).
  </footer>
</div>
"""
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "<title>Internship radar &mdash; Germany</title>\n"
        f"<style>{STYLE}</style>\n</head>\n<body>\n{body}\n</body>\n</html>\n"
    )
