# CareerBridge

**Connecting Students with the Right Career Opportunities.**

A full-stack student internship and fresher-job portal built with Flask, SQLite, HTML, CSS and JavaScript.
Three roles: Student, Employer, Admin. Palette: deep purple, white, light blue.

## Run locally (SQLite, no setup)

```bash
python -m venv venv
venv\Scripts\activate          # Windows   (macOS/Linux: source venv/bin/activate)
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000. With no `DATABASE_URL`, the app uses a local `careerbridge.db`.

## Connect Supabase (PostgreSQL)

Your project: `https://fvzqalgahjlgwkzuehbs.supabase.co`

**How the two keys are used, and why**
- `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` are public values. The app uses them only for the admin "Check connection" button. They are **never sent to the browser**.
- All data access goes through `DATABASE_URL`, a normal Postgres connection that uses your **database password**. That password is a secret: keep it in `.env` or the Render dashboard, never in code or chat.
- Every table has row-level security ON with no policies. That means anyone holding the publishable key can read **nothing**. Do not add "allow all" policies to make a tutorial work. That would expose every password hash.

**Steps**
1. Copy `.env.example` to `.env`.
2. In Supabase open **Connect**, choose **Transaction pooler**, copy the string, replace `[YOUR-PASSWORD]` with your database password (URL-encode special characters, e.g. `@` becomes `%40`) and paste it as `DATABASE_URL` in `.env`. Use the pooler string, not the direct `db.<ref>.supabase.co` one: the direct host is IPv6-only and fails on Render and many home networks.
3. Run the verification once: `python scripts/check_supabase.py`. It creates the tables and prints PASS or FAIL for each check (pages, search, login, rolled-back insert, duplicate handling, row-level security).
4. Start the app: `python app.py`. Log in as admin, open **Admin Panel**, and press **Check connection**.

If you would rather create the tables yourself, paste `supabase_schema.sql` into Supabase SQL Editor.

## Demo accounts (local only by default)

Demo data is created automatically on a local run. On a production host (`PRODUCTION=1` or Vercel) it is **off by default**, because these passwords are public. Set `SEED_DEMO_DATA=1` only for a short demo and delete the accounts afterwards.

| Role | Email | Password |
|------|-------|----------|
| Admin | admin@careerbridge.local | Admin@12345 |
| Employer | hr1@careerbridge.local ... hr5@careerbridge.local | Employer@123 |
| Student | student@careerbridge.local | Student@123 |

The 11 sample jobs belong to fictional companies and are **not real vacancies**. On a production host the admin account is only created when `ADMIN_PASSWORD` is set. The app never creates an admin with a default password in production.

## Deploy on Vercel (the fix for 500 FUNCTION_INVOCATION_FAILED)

**Why it crashed before:** Vercel's filesystem is read-only and temporary. The old version wrote a secret-key file, a SQLite database and resume files when it started. That crashed the function before it could answer. The app now never writes to disk and never crashes on startup. If something is misconfigured it answers with a clear 503 page, and `/healthz` lists what is missing.

1. Replace the contents of your GitHub repository with this project and push. Vercel redeploys automatically. No `vercel.json` is needed.
2. In Vercel open **Project > Settings > Environment Variables** and add these (apply to Production), then **redeploy**:

| Name | Value |
|------|-------|
| `DATABASE_URL` | Supabase **Transaction pooler** string with your password (secret) |
| `SECRET_KEY` | a long random string: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `ADMIN_EMAIL` | the email you will log in with as admin |
| `ADMIN_PASSWORD` | a strong password you choose (secret) |
| `SUPABASE_URL` | `https://fvzqalgahjlgwkzuehbs.supabase.co` |
| `SUPABASE_PUBLISHABLE_KEY` | your publishable key |

3. Open `https://<your-app>.vercel.app/healthz`. `ok` means the database is connected. `error` plus a list means a setting is missing or wrong, and the list names it.
4. **How to tell whether the new code is live.** Vercel's own page ("This page is unavailable", `500 FUNCTION_INVOCATION_FAILED`) means the new code is *not* what is running. The new code never shows that page: it shows its own plain message, and `/healthz` gives the reason. If you still see Vercel's page, check that (a) GitHub shows `app.py`, `webapp.py` and `public/` at the **top level** of the repository (not inside a `CareerBridge` subfolder; if they are nested, set Vercel > Settings > General > **Root Directory** to that folder) and (b) the latest deployment in Vercel has your newest commit and finished as Ready.
5. Still failing? Vercel > your project > **Logs**. The real error is printed there, never on the public page.

The `.env` file is git-ignored on purpose, so Vercel does not see it. The values must be entered in the Vercel dashboard.

## Run the tests

```bash
python -m unittest discover -s tests -v
```
36 tests cover registration, login, throttling, CSRF, role access, search/filters, profile and resume upload, apply, save, withdraw, employer posting/status updates, cross-employer isolation, admin actions, XSS escaping, deadline expiry, the PostgreSQL translation layer, the Supabase diagnostic, serverless-safe startup and the logo/favicon assets.

## Features

Student: register, login, profile (college, degree, year, skills, PDF resume), search by title/company/skill, filters (location, skill, type), sort (newest, closing soon, best skill match), skill match percentage and missing skills, job details, apply with cover note, save/unsave, My Applications with status, withdraw, alerts.
Employer: company profile, post/edit/close/reopen/delete jobs, applicant list with status filter and skill match, resume download, update status (student is notified), dashboard stats.
Admin: overview stats, search/suspend/reactivate/delete students and employers, verify companies (Verified badge), hide or remove listings.

Added beyond the assignment brief: skill match score, deadline auto-expiry, in-app alerts, company verification, withdraw, change password, login throttling, health check.

## Security controls

- Passwords hashed (Werkzeug scrypt); policy: 8+ chars with a letter and a number.
- CSRF token on every POST; logout is POST-only.
- Parameterised SQL everywhere; LIKE wildcards escaped; Jinja auto-escaping (XSS tested).
- Role-based access on every protected route; ownership checks return 404 for other employers' data.
- Suspended users are logged out on their next request.
- Resume uploads: PDF only, `%PDF-` magic-byte check, 2 MB cap, sanitised display name, stored in the database (never on a public path), served only through an authorised download route.
- Login throttle: 5 failures per email+IP per 10 minutes; constant-time-ish check for unknown emails.
- Open-redirect protection on `next`.
- Headers: CSP (no inline scripts/styles), X-Frame-Options DENY, nosniff, Referrer-Policy, HSTS in production, `no-store` on logged-in pages.
- Cookies: HttpOnly, SameSite=Lax, Secure in production, 8-hour lifetime.

## Deploy on Render

1. Push to GitHub.
2. New Web Service from the repo (or use `render.yaml`). Build: `pip install -r requirements.txt`. Start: `gunicorn app:app --workers 2 --bind 0.0.0.0:$PORT`.
3. Add the environment variables from `render.yaml`. Type `DATABASE_URL` and `ADMIN_PASSWORD` in the dashboard. No disk is needed: the database and resumes both live in Supabase.
4. Open `/healthz`, then log in as admin and test the full flow on the live URL.

## Honest limitations

- **The Supabase path is verified in tests but not against a live server.** It was built without network access, so the PostgreSQL code is covered by unit tests with a fake driver, not by a real Supabase run. `scripts/check_supabase.py` is how you close that gap. Run it before relying on it and send me any FAIL line.
- **Each request opens a fresh database connection.** Fine for a demo; slow at scale. A connection pool is the next step.
- **Resumes are stored inside the database** (PDF, max 2 MB each). That works on any host with no disk, but on Supabase's free 500 MB tier it fits only a few hundred resumes. Supabase Storage is the next step.
- No email verification or password reset (needs an email service).
- Login throttling is per worker process, not shared across workers.
- Employer verification is manual by the admin.
- Resumes are not virus-scanned.

See `docs/ANALYSIS.md` for requirements, risks and roadmap.

## Structure

```
CareerBridge/
  app.py (entry, never crashes)  webapp.py (the application)  database.py  env_loader.py
  supabase_client.py  supabase_schema.sql
  requirements.txt  Procfile  render.yaml  .env.example  README.md
  scripts/check_supabase.py
  public/static/  (css, js, logo, favicon)
  templates/   (17 templates)
  tests/test_app.py
  docs/ANALYSIS.md
```
