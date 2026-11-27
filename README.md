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

## Demo accounts (created only when SEED_DEMO_DATA=1, the default)

| Role | Email | Password |
|------|-------|----------|
| Admin | admin@careerbridge.local | Admin@12345 |
| Employer | hr1@careerbridge.local ... hr5@careerbridge.local | Employer@123 |
| Student | student@careerbridge.local | Student@123 |

The 11 sample jobs belong to fictional companies and are **not real vacancies**. Their deadlines are set relative to the first run date.
**Before going live:** set `SEED_DEMO_DATA=0`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `SECRET_KEY`, `PRODUCTION=1`.

## Run the tests

```bash
python -m unittest discover -s tests -v
```
24 tests cover registration, login, throttling, CSRF, role access, search/filters, profile and resume upload, apply, save, withdraw, employer posting/status updates, cross-employer isolation, admin actions, XSS escaping, deadline expiry, the PostgreSQL translation layer and the Supabase diagnostic.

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
- Resume uploads: PDF only, `%PDF-` magic-byte check, 2 MB cap, random server-side filename, stored outside `static/`, served only through an authorised download route.
- Login throttle: 5 failures per email+IP per 10 minutes; constant-time-ish check for unknown emails.
- Open-redirect protection on `next`.
- Headers: CSP (no inline scripts/styles), X-Frame-Options DENY, nosniff, Referrer-Policy, HSTS in production, `no-store` on logged-in pages.
- Cookies: HttpOnly, SameSite=Lax, Secure in production, 8-hour lifetime.

## Deploy on Render

1. Push to GitHub.
2. New Web Service from the repo (or use `render.yaml`). Build: `pip install -r requirements.txt`. Start: `gunicorn app:app --workers 2 --bind 0.0.0.0:$PORT`.
3. Add the environment variables from `render.yaml`. Type `DATABASE_URL` and `ADMIN_PASSWORD` in the dashboard. Keep the **persistent disk** at `/var/data`: the database now lives in Supabase, but resumes are still files and are wiped on every deploy without it.
4. Open `/healthz`, then log in as admin and test the full flow on the live URL.

## Honest limitations

- **The Supabase path is verified in tests but not against a live server.** It was built without network access, so the PostgreSQL code is covered by unit tests with a fake driver, not by a real Supabase run. `scripts/check_supabase.py` is how you close that gap. Run it before relying on it and send me any FAIL line.
- **Each request opens a fresh database connection.** Fine for a demo; slow at scale. A connection pool is the next step.
- **Resumes are not in Supabase.** They live on the server disk. Moving them to Supabase Storage needs a server-side secret key and is on the roadmap.
- No email verification or password reset (needs an email service).
- Login throttling is per worker process, not shared across workers.
- Employer verification is manual by the admin.
- Resumes are not virus-scanned.

See `docs/ANALYSIS.md` for requirements, risks and roadmap.

## Structure

```
CareerBridge/
  app.py  database.py  config.py  supabase_client.py  supabase_schema.sql
  requirements.txt  Procfile  render.yaml  .env.example  README.md
  scripts/check_supabase.py
  static/css/style.css  static/js/script.js  static/images/
  templates/   (17 templates)
  tests/test_app.py
  docs/ANALYSIS.md
  uploads/resumes/   instance/
```
