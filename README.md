# Germany big-tech internship finder

Polls employer career sites for internship / working-student postings based in
Germany, keeps a running `overview.md` of everything currently open, and emails
you when something new shows up. Built to run on a schedule via GitHub Actions,
so it works without your own laptop being on.

LinkedIn is intentionally **not** included: scraping it violates their Terms of
Service and they actively enforce against it (rate limiting, account bans, and
historically, lawsuits against scraper operators). Everything here either uses
a documented public API (Greenhouse, Lever) or the same JSON endpoint the
employer's own career page calls in your browser.

## Adapter status (as of Sep 2026, tested live)

| Company | Platform | Status |
|---|---|---|
| Amazon | own API | ✅ confirmed working |
| Celonis, JetBrains, Helsing, N26, HelloFresh, Stripe, Datadog, Cloudflare | Greenhouse | ✅ confirmed working |
| Zalando, Salesforce, Nvidia, Intel | Workday | ✅ confirmed working |
| Palantir, Spotify | Lever | ✅ confirmed working |
| SAP | SuccessFactors (parsed HTML) | ✅ confirmed working (~100 DE postings) |
| Bosch | SmartRecruiters public API | ✅ confirmed working (~300 DE postings) |
| Apple, Google, JetBrains Internship Program, Microsoft, Siemens, Infineon, Deutsche Telekom, Cisco, Adobe, IBM, Oracle, Meta, AMD, Qualcomm, BMW, Mercedes-Benz Tech Innovation, CARIAD, Porsche Digital, Continental, DeepL, Aleph Alpha, Tesla, TikTok | page watcher | 👁 diffed each run; alerts on new internship text |

Sources with zero German internships *today* (e.g. Stripe, Datadog, Palantir,
Spotify, Cloudflare, Intel) still run every check - they exist precisely to
catch the day a posting appears. JetBrains is tracked twice on purpose: its
Greenhouse board is automated, and its seasonal internship program site
(internship.jetbrains.com) is watched since the program is announced there first.

### How page watching works

Companies with no usable API are no longer purely manual: each run fetches
their careers page, extracts text lines mentioning internship keywords, and
diffs them against previous runs (ids are digit-stripped hashes, so counters
and dates don't cause churn). A genuinely new line - typically a new posting
title - triggers the same email alert as an API source, linking to the page.
Server-rendered pages (Apple, Google, JetBrains' program site) yield real
job titles this way. JS-only or bot-blocked pages (Tesla, TikTok, Meta)
yield nothing and never alert - for those the dashboard link remains the way
in, and each link shows when you last visited it (stored in your browser).

The "manual" companies don't have a reliable public JSON API. Apple and
Microsoft actually *had* adapters written and tested against the real
services — Apple's reverse-engineered endpoint now 404s, and Microsoft's
`gcsservices.careers.microsoft.com` hostname presents a certificate for an
unrelated domain (the endpoint looks stale). Rather than ship something that
silently returns zero results forever, both were moved to plain links.
`overview.md` always lists a "Check manually" section with a direct,
pre-filtered search URL for each of these, so you still get one place to look
even where automation isn't reliable.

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
   - Anything else (a custom in-house API) → it likely needs its own adapter
     function in `adapters.py`, similar to `fetch_amazon`. Copy the request
     the browser makes (URL, method, body) and replicate it with `requests`.
4. Move the company from the `manual` list to its new platform entry, run
   `python main.py` locally, and confirm it finds real, current postings
   before committing.

## Keywords and location matching

`companies.yaml` has a `keywords` list (English + German: intern, praktikum,
werkstudent, ...) and a `germany_locations` list (city + country names) used
to filter every automated result. Add to either list if you're missing
postings that use different wording (e.g. "Trainee", or a city not listed).

## Resetting state

`data/seen_jobs.json` tracks every posting ID already seen, so re-running
never re-emails you the same posting. Delete its contents back to `{}` if you
want a fresh "everything currently open counts as new" run (useful right
after first setting this up, if you want an initial email digest of
everything live today rather than just future postings).
