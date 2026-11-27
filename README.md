# CareerBridge — Student Internship & Job Portal

**Slogan:** Connect. Learn. Grow. Your career journey starts here.

CareerBridge is a responsive full-stack Flask application for students, employers and administrators. It includes job discovery, student profiles, resume uploads, applications, employer tools and platform moderation.

## What was fixed / completed in this package

- Added the missing 15 Jinja templates required by `app.py`.
- Added responsive purple, white and light-blue frontend styling and mobile navigation.
- Added the supplied CareerBridge logo to the header and homepage, plus a matching PNG favicon.
- Configured Vercel Flask auto-detection from the root `app.py` entry point and explicitly included dynamic Jinja templates in the function bundle.
- Added production startup checks so a serverless deployment does not silently fall back to a temporary SQLite database or an unstable secret key.
- Kept Render deployment configuration for a persistent disk, which is the recommended host if you need uploaded resumes to persist.
- Kept database-backed role permissions, CSRF protection, password hashing, validation and private resume download routes from the supplied backend.

## Features

### Student
- Register and log in; create a student profile.
- Add college, degree, graduation year, skills, bio and PDF resume (maximum 2 MB).
- Search opportunities by keyword, location and skill; filter by internship/full-time; sort by newest, deadline or skill match.
- View opportunity details, save jobs, apply with a cover note, withdraw pending applications and track status.
- Receive in-app notifications.

### Employer
- Register with company details and maintain company profile.
- Create, edit, close, reopen and delete opportunities.
- Review applicants, filter by application status, download authorized resumes and update application status.

### Administrator
- View platform statistics.
- Search, suspend/reactivate and delete student/employer accounts.
- Verify companies and hide, reopen or delete listings.
- Check database and Supabase API connectivity.

### Additional functionality
- Skill-match percentage and missing skills.
- Deadline-aware opportunity visibility.
- Password change, login throttling and security response headers.
- `/healthz` health-check endpoint.

## Technology stack

- Frontend: HTML5, CSS3, JavaScript, Jinja templates
- Backend: Python 3.11+ and Flask
- Local database: SQLite
- Production database: PostgreSQL (Supabase)
- Deployment: Render (recommended for resume persistence) or Vercel (with limitations below)

## Run locally on Windows

1. Extract the ZIP file.
2. Open the extracted `CareerBridge` folder in VS Code.
3. Open Terminal → New Terminal.
4. Run:

```powershell
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
python app.py
```

5. Open `http://127.0.0.1:5000`.

The default local setup uses SQLite and seeds fictional sample data. A local `careerbridge.db` file is created automatically. The demo banner explicitly warns that sample listings are not real vacancies.

### Local demo accounts

| Role | Email | Password |
|---|---|---|
| Admin | admin@careerbridge.local | Admin@12345 |
| Employer | hr1@careerbridge.local | Employer@123 |
| Student | student@careerbridge.local | Student@123 |

Change these credentials and disable demo seeding before any public deployment. Do not use demo accounts for real data.

## Production configuration

Copy `.env.example` to `.env` for local environment configuration. Never commit `.env`, database passwords, or secret keys. Production hosting variables must be set in the hosting dashboard.

Required production variables:
- `PRODUCTION=1`
- `SECRET_KEY` — long random secret (at least 32 random bytes)
- `DATABASE_URL` — Supabase PostgreSQL **Transaction Pooler** connection string
- `ADMIN_EMAIL` — your real admin email
- `ADMIN_PASSWORD` — a unique strong password
- `SEED_DEMO_DATA=0`
- `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` — used only by the admin connectivity check

The app intentionally refuses to start in production if `SECRET_KEY`, `DATABASE_URL` or `ADMIN_PASSWORD` is missing. This avoids unsafe default credentials and accidental use of ephemeral SQLite.

### Supabase setup

1. Open the Supabase project and choose **Connect → Transaction pooler**.
2. Copy the PostgreSQL connection string. Replace the password placeholder and URL-encode special characters in the password (for example, `@` becomes `%40`).
3. Set it as `DATABASE_URL` in your hosting environment.
4. Run `supabase_schema.sql` in Supabase SQL Editor if you prefer manual schema creation. Otherwise the app creates the schema at startup.
5. Confirm the `DATABASE_URL` points to your own project and never share the database password.

The public publishable key is not a database password. The backend connects to PostgreSQL using `DATABASE_URL`. Row-level security is enabled on the tables with no public access policies; do not add permissive public policies.

## Deploy to Vercel

Vercel currently auto-detects Flask from the root `app.py` entry point. The included `vercel.json` ensures the dynamically rendered Jinja templates are included in the Python Function bundle. Static assets are in `public/static/` so Vercel can serve them from its CDN.

1. Push the extracted project to GitHub.
2. In Vercel, import that repository.
3. In Project → Settings → Environment Variables, add the production variables listed above. Generate a strong `SECRET_KEY`. Set `PRODUCTION=1` and `SEED_DEMO_DATA=0`.
4. Vercel automatically defaults resume uploads to `/tmp/careerbridge-resumes`; this is temporary storage. You may set `UPLOAD_DIR` explicitly if needed.
5. Set `DATABASE_URL` to the Supabase Transaction Pooler connection string.
6. Redeploy after saving environment variables.
7. Test `/healthz`, homepage, registration/login, student profile, employer posting and admin diagnostics.

**Important Vercel limitation:** Vercel serverless filesystems are not persistent. Resume files stored under `/tmp` can disappear between invocations or deployments. Do not rely on Vercel for real resume storage with this implementation. For a student project demonstration with durable resume uploads, use Render with the included persistent disk configuration, or implement Supabase Storage before using Vercel in production.

If Vercel still returns `FUNCTION_INVOCATION_FAILED`, open the failed deployment → **Functions** → `api/index.py` → **Logs**. The browser screenshot alone does not reveal the underlying exception. Check that all required environment variables exist and that `DATABASE_URL` is valid.

## Deploy to Render (recommended)

1. Push this folder to GitHub.
2. In Render, create a new **Web Service** from the repository. Render can use the included `render.yaml`.
3. Add `ADMIN_PASSWORD` and `DATABASE_URL` in the Render dashboard. Confirm `ADMIN_EMAIL` is yours.
4. Keep the persistent disk mounted at `/var/data`; the config stores uploaded resumes at `/var/data/resumes`.
5. Deploy and test `/healthz`, then test all three roles.

## Security checklist

- Passwords are stored as Werkzeug password hashes, never plaintext.
- Mutating forms use CSRF tokens.
- SQL statements use parameterized values.
- Jinja auto-escaping is enabled.
- Student, employer and admin routes have role checks.
- Employers can only manage their own company listings and applicants.
- Resume uploads are restricted to PDF files, checked for a PDF signature and capped at 2 MB; downloads require authorization.
- Production cookies use Secure, HttpOnly and SameSite settings.
- Do not expose `.env`, `DATABASE_URL`, `SECRET_KEY`, or database backups.

## Verification

From the project folder:

```powershell
python -m compileall -q .
python -m unittest discover -s tests -v
```

The included tests exercise core app routes and authorization when dependencies are installed. A successful local test does not prove that your Supabase project or hosting environment is configured correctly; run the live deployment checklist too.

## Project structure

```text
CareerBridge/
├── app.py
├── database.py
├── config.py
├── supabase_client.py
├── supabase_schema.sql
├── requirements.txt
├── Procfile
├── render.yaml
├── vercel.json
├── api/
│   └── index.py
├── templates/              # all Flask/Jinja pages
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   └── images/              # supplied logo + favicon
├── tests/
├── scripts/
└── docs/
```
