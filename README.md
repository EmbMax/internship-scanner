# Germany big-tech internship finder

Polls employer career sites for internship / working-student postings anywhere
in Germany, keeps a running `overview.md` of everything currently open, and emails
you when something new shows up. Built to run on a schedule via GitHub Actions,
so it works without your own laptop being on.

LinkedIn is intentionally **not** included: scraping it violates their Terms of
Service and they actively enforce against it (rate limiting, account bans, and
historically, lawsuits against scraper operators). Everything here either uses
a documented public API (Greenhouse, Lever, Ashby) or the same endpoint the
employer's own career page calls in your browser.

## Adapter status (as of Nov 2026, tested live)

| Company | Platform | Status |
|---|---|---|
| Amazon | own API | ✅ working, all Germany postings paged through |
| JetBrains, N26, Stripe, Datadog, Cloudflare | Greenhouse | ✅ working |
| Salesforce, Nvidia, Intel, Adobe | Workday | ✅ working |
| Palantir, Spotify | Lever | ✅ working |
| Microsoft, Infineon, Qualcomm | Eightfold | ✅ working (rate-limited, so fetched slowly) |
| Cisco | Phenom | ✅ working |
| DeepL, Aleph Alpha | Ashby | ✅ working |
| IBM, Oracle, TikTok / ByteDance | own API | ✅ working |
| AMD | Jibe / iCIMS | ✅ working |
| Meta | own site, rendered in headless Chrome | ✅ working locally (needs a Chrome/Chromium on the machine) |
| Apple, Google, JetBrains Internship Program | page watcher | 👁 server-rendered, real titles extracted |
| Deutsche Telekom, Mercedes-Benz Tech Innovation, Porsche Digital, Continental, Tesla | page watcher | 🔗 JS-only or bot-blocked: effectively a dashboard link |

Sources with zero German internships *today* (e.g. Stripe, Datadog, Palantir,
Spotify, Cloudflare, Cisco, Oracle, AMD) still run every check - they exist
precisely to catch the day a posting appears. JetBrains is tracked twice on
purpose: its Greenhouse board is automated, and its seasonal internship program
site (internship.jetbrains.com) is watched since the program is announced there
first.

Adapters for Avature (was Siemens), SuccessFactors (was SAP, CARIAD) and
SmartRecruiters (was Bosch) remain in `adapters.py` but no company currently
uses them - add an entry in `companies.yaml` to bring one back.

### Location scope: all of Germany

Wherever a source can filter by country, the adapter asks it to (Amazon,
Eightfold, Phenom, Jibe, IBM, Oracle, Workday tenants with a country filter)
or reads the country off each posting (Lever, Ashby, TikTok). Only for the
remaining sources (Greenhouse, Workday tenants without a country filter)
does the `germany_locations` list in `companies.yaml` decide: country names, federal states, and ~110 cities and towns.

### How page watching works

Companies with no usable API are not purely manual: each run fetches
their careers page, extracts text lines mentioning internship keywords, and
diffs them against previous runs (ids are digit-stripped hashes, so counters
and dates don't cause churn). A genuinely new line - typically a new posting
title - triggers the same email alert as an API source, linking to the page.
Server-rendered pages (Apple, Google, JetBrains' program site) yield real
job titles this way. JS-only or bot-blocked pages (Tesla, Telekom, Porsche)
yield nothing and never alert - for those the dashboard link remains the way
in, and each link shows when you last visited it (stored in your browser).

Meta is the one JS-only site that is rendered properly: its adapter loads the
job search in a headless Chrome/Chromium (`--dump-dom`, no extra Python
dependency) and reads the result cards. GitHub's `ubuntu-latest` runners ship
Google Chrome; locally any installed Chrome or Chromium is used, or point
`CHROME_BIN` at one. If the page ever fails to render (no browser, or Meta
blocks the runner), Meta shows up under "Sources that failed this run" rather
than silently reporting zero. The same helper (`_render_page` in
`adapters.py`) could drive other JS-only sites; bot-protected ones (Tesla,
Telekom) refuse a headless browser too.

Microsoft used to be one of these: its old API hostname went stale, but the
careers site has since moved to Eightfold, whose search endpoint works. An
old Apple adapter (`fetch_apple`) is still in `adapters.py`, unwired - its
reverse-engineered endpoint 404s, and the watcher covers Apple instead.

## Quick start (run locally once, to see it work)

```bash
pip install -r requirements.txt
python main.py
```

This writes `overview.md` (the full current picture) and updates
`data/seen_jobs.json` (what's already been seen, so you're not renotified).
Without email env vars set, it just skips sending mail and prints what it
would have sent.

## Setting up email notifications

The script sends mail via Gmail's SMTP with an **app password** (works even
if you don't use Gmail as your main inbox — you're just using it to send, not
receive; any existing address works fine as the *recipient*).

1. Enable 2-Step Verification on the Google account you'll send from, if it
   isn't already: https://myaccount.google.com/security
2. Create an app password: https://myaccount.google.com/apppasswords →
   choose "Mail" → copy the 16-character password.
3. You'll set this as a secret in the next step, not in any file — never
   commit real credentials to the repo.

## Deploying to GitHub Actions (so it runs without your device on)

1. Create a new **private** GitHub repository and push this folder to it:
   ```bash
   git init
   git add .
   git commit -m "Initial commit: Germany internship finder"
   git branch -M main
   git remote add origin <your-repo-url>
   git push -u origin main
   ```
2. In the repo on GitHub: **Settings → Secrets and variables → Actions → New
   repository secret**, add three secrets:
   - `EMAIL_ADDRESS` — the Gmail address you made the app password for
   - `EMAIL_APP_PASSWORD` — the 16-character app password from above
   - `EMAIL_TO` — where you want alerts sent (e.g. your Proton address)
3. Go to the **Actions** tab and enable workflows if prompted. The workflow
   in `.github/workflows/check_internships.yml` runs hourly, 06:00–22:00 UTC,
   and can also be triggered manually from the Actions tab
   ("Run workflow") to test it immediately without waiting for the schedule.
4. Each run commits the updated `overview.md` and `data/seen_jobs.json` back
   to the repo, so `overview.md` on GitHub is always your current, at-a-glance
   view — bookmark `https://github.com/<you>/<repo>/blob/main/overview.md`.

Adjust the cron schedule in the workflow file if you want checks more or less
often — just be reasonable about request volume against the sites you're
polling. Since GitHub free-tier Actions minutes are limited on private repos
(2,000 min/month), hourly runs of a script that finishes in a few seconds
won't come close to that limit.

## Keeping everything private

- **Repository**: must be created as *private*. Everything lives in it — the
  code, the seen-jobs state, and both generated views (`overview.md`,
  `dashboard.html`) — and is then visible only to your GitHub account.
- **Do NOT enable GitHub Pages.** On the free plan, Pages sites are publicly
  reachable even when the repo is private. You don't need it: GitHub renders
  `overview.md` privately in the repo (also in the GitHub mobile app), and
  `dashboard.html` can be opened locally after a `git pull`.
- **Email credentials** exist only as encrypted Actions secrets — never in any
  file. The Gmail app password is revocable at any time at
  https://myaccount.google.com/apppasswords without affecting your account.
- **Actions logs** on a private repo are visible only to you.

## Adding or fixing a company

Most big employers run their careers site on one of a handful of platforms
that expose a stable public JSON API. To check which one a company uses and
find the exact token to plug into `companies.yaml`:

1. Open the company's careers/search page in Chrome, open DevTools
   (`F12`) → **Network** tab → filter to **Fetch/XHR**.
2. Type a search term (e.g. "intern") into their job search box.
3. Look at the request URLs that appear:
   - `boards-api.greenhouse.io/v1/boards/<TOKEN>/jobs` → it's Greenhouse.
     Add `{platform: greenhouse, params: {board_token: <TOKEN>}}`.
   - `api.lever.co/v0/postings/<COMPANY>` → it's Lever. Add
     `{platform: lever, params: {company: <COMPANY>}}`.
   - `<tenant>.<wdN>.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` → it's
     Workday. Add `{platform: workday, params: {tenant, wd_host: wdN, site}}`.
   - `api.ashbyhq.com/...` or a `jobs.ashbyhq.com/<BOARD>` link → it's Ashby.
     Add `{platform: ashby, params: {board: <BOARD>}}`.
   - `<host>/api/pcsx/search?domain=<DOMAIN>` → it's Eightfold. Add
     `{platform: eightfold, params: {host: <host>, domain: <DOMAIN>}}`.
   - `<host>/widgets` (POST) → it's Phenom. Add
     `{platform: phenom, params: {base_url: https://<host>}}`.
   - `api.smartrecruiters.com/v1/companies/<COMPANY>/postings` → it's
     SmartRecruiters. Add `{platform: smartrecruiters, params: {company: <COMPANY>}}`.
   - Anything else (a custom in-house API) → it likely needs its own adapter
     function in `adapters.py`, similar to `fetch_amazon`. Copy the request
     the browser makes (URL, method, body) and replicate it with `requests`.
4. Move the company from the `manual` list to its new platform entry, run
   `python main.py` locally, and confirm it finds real, current postings
   before committing.

## Keywords and location matching

`companies.yaml` has a `keywords` list (English + German: intern, praktikum,
werkstudent, ...) matched against every posting title, and a
`germany_locations` list (country, federal states, cities) matched as whole
words against the location of postings from sources that can't filter by
country themselves (see "Location scope" above). Add to either list if you're
missing postings that use different wording (e.g. "Trainee", or a town not
listed).

## Resetting state

`data/seen_jobs.json` tracks every posting ID already seen, so re-running
never re-emails you the same posting. Delete its contents back to `{}` if you
want a fresh "everything currently open counts as new" run (useful right
after first setting this up, if you want an initial email digest of
everything live today rather than just future postings).
