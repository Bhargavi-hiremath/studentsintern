"""CareerBridge - Student Internship & Job Portal (Flask + SQLite).

Tagline: Connecting Students with the Right Career Opportunities.
"""
import env_loader  # noqa: F401  (must load .env first)
import hmac
import io
import math
import os
import re
import sys
import secrets
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import database
import supabase_client

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
PRODUCTION = database.production()
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
PER_PAGE = 9
IST = timezone(timedelta(hours=5, minutes=30))

JOB_TYPES = ("Internship", "Full-time")
EMPLOYER_STATUSES = ("Applied", "Under Review", "Shortlisted", "Rejected", "Selected")
ALL_STATUSES = EMPLOYER_STATUSES + ("Withdrawn",)
ADMIN_TABS = ("overview", "students", "employers", "jobs")
CATEGORIES = [
    ("Python", "Python"), ("Web Development", "HTML"), ("Data and Analytics", "SQL"),
    ("Java", "Java"), ("Testing and QA", "Testing"), ("UI and UX Design", "Figma"),
    ("Cloud and DevOps", "AWS"), ("Customer Support", "Support"),
]

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9 \-]{7,15}$")
SKILL_RE = re.compile(r"^[A-Za-z0-9+#.\-/& ]{1,30}$")


def config_problems(env):
    """Return human-readable deployment problems (names only, never values)."""
    problems = []
    on_vercel = env.get("VERCEL", "") == "1"
    production = on_vercel or env.get("PRODUCTION", "0") == "1"
    db_url = env.get("DATABASE_URL", "").strip()
    if on_vercel and not db_url:
        problems.append("DATABASE_URL is not set. Vercel storage is read-only and temporary, "
                        "so a Supabase database is required.")
    if db_url and not db_url.startswith(("postgres://", "postgresql://")):
        problems.append("DATABASE_URL must start with postgresql://")
    if production and not env.get("SECRET_KEY", "").strip():
        problems.append("SECRET_KEY is not set.")
    return problems


def load_secret_key():
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    if PRODUCTION:
        return secrets.token_hex(32)  # throwaway: the startup guard reports the missing SECRET_KEY
    try:
        os.makedirs(INSTANCE_DIR, exist_ok=True)
        path = os.path.join(INSTANCE_DIR, "secret_key")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            key = secrets.token_hex(32)
            with os.fdopen(fd, "w") as fh:
                fh.write(key)
            return key
        except FileExistsError:
            with open(path) as fh:
                return fh.read().strip()
    except OSError:
        print("WARNING: cannot persist a secret key on this filesystem. Set SECRET_KEY.", file=sys.stderr)
        return secrets.token_hex(32)


app = Flask(__name__, static_folder="public/static", static_url_path="/static")
app.config.update(
    SECRET_KEY=load_secret_key(),
    MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=PRODUCTION,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
if PRODUCTION:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# A crash while importing is what Vercel reports as FUNCTION_INVOCATION_FAILED. Never crash here:
# record the problem, log the details privately and answer every request with a clear 503 instead.
STARTUP_PROBLEMS = config_problems(os.environ)
if not STARTUP_PROBLEMS:
    try:
        database.init_db()
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        STARTUP_PROBLEMS.append(f"Database initialisation failed ({type(exc).__name__}). "
                                "Check DATABASE_URL and the deployment logs.")


@app.before_request
def startup_guard():
    if STARTUP_PROBLEMS and request.endpoint not in ("static", "healthz"):
        return render_template("error.html", code=503, title="Site is not ready",
                               message="This site is not fully configured yet. "
                                       "The administrator has been shown what to fix in the deployment logs."), 503


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def today():
    return datetime.now(IST).date()


def today_iso():
    return today().isoformat()


def now_str():
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def get_db():
    if "db" not in g:
        g.db = database.get_connection()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def escape_like(value):
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def safe_next(target, default=None):
    if (target and target.startswith("/") and not target.startswith("//")
            and "\\" not in target and "\n" not in target and "\r" not in target):
        return target
    return default


def skill_set(raw):
    return {s.strip().lower() for s in (raw or "").split(",") if s.strip()}


def match_score(student_skills, job_skills):
    """Return (percent, missing_skill_names) or None if it cannot be computed."""
    wanted = [s.strip() for s in (job_skills or "").split(",") if s.strip()]
    if not wanted or not student_skills:
        return None
    missing = [s for s in wanted if s.lower() not in student_skills]
    pct = round(100 * (len(wanted) - len(missing)) / len(wanted))
    return pct, missing


def normalize_skills(raw, required=False):
    parts = [re.sub(r"\s+", " ", p.strip()) for p in re.split(r"[,\n]", raw or "") if p.strip()]
    seen, out = set(), []
    for p in parts:
        if not SKILL_RE.match(p):
            return None, f"Skill \"{p[:30]}\" has invalid characters or is longer than 30 characters."
        if p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    if len(out) > 15:
        return None, "Add at most 15 skills."
    if required and not out:
        return None, "Add at least one skill."
    return ", ".join(out), None


def password_problem(pw):
    if len(pw) < 8:
        return "Password must be at least 8 characters."
    if len(pw) > 128:
        return "Password must be at most 128 characters."
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"[0-9]", pw):
        return "Password must contain at least one letter and one number."
    return None


def notify(db, user_id, message, link=None):
    db.execute(
        "INSERT INTO notifications (user_id, message, link, created_at) VALUES (?, ?, ?, ?)",
        (user_id, message[:200], link, now_str()),
    )


# --------------------------------------------------------------------------
# Login throttling (per worker, in memory)
# --------------------------------------------------------------------------
_FAILS = {}
MAX_FAILS = 5
FAIL_WINDOW = 600


def _recent_fails(key):
    now = time.time()
    recent = [t for t in _FAILS.get(key, []) if now - t < FAIL_WINDOW]
    if recent:
        _FAILS[key] = recent
    else:
        _FAILS.pop(key, None)
    return recent


def too_many_attempts(key):
    return len(_recent_fails(key)) >= MAX_FAILS


def record_fail(key):
    if len(_FAILS) > 5000:
        _FAILS.clear()
    _FAILS.setdefault(key, []).append(time.time())


# --------------------------------------------------------------------------
# CSRF, request hooks, headers
# --------------------------------------------------------------------------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def csrf_field():
    return Markup('<input type="hidden" name="csrf_token" value="%s">') % escape(csrf_token())


app.jinja_env.globals["csrf_token"] = csrf_token
app.jinja_env.globals["csrf_field"] = csrf_field


@app.before_request
def load_user():
    g.user = None
    if request.endpoint == "static":
        return
    uid = session.get("uid")
    if uid:
        row = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if row and row["is_active"]:
            g.user = row
        else:
            session.clear()


@app.before_request
def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        expected = session.get("_csrf", "")
        sent = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(expected, sent):
            abort(400, "Your session security token is missing or expired. Reload the page and try again.")


@app.after_request
def security_headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data:; script-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    if PRODUCTION:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if getattr(g, "user", None) is not None:
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.context_processor
def inject_globals():
    user = getattr(g, "user", None)
    unread = 0
    if user is not None:
        unread = get_db().execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (user["id"],)
        ).fetchone()[0]
    return {
        "current_user": user, "unread_count": unread, "today_iso": today_iso(),
        "job_types": JOB_TYPES, "employer_statuses": EMPLOYER_STATUSES,
        "show_demo_notice": database.seed_enabled(),
    }


@app.template_filter("pretty_date")
def pretty_date(value):
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d %b %Y").lstrip("0")
    except (ValueError, TypeError):
        return value or ""


@app.template_filter("days_left")
def days_left(value):
    try:
        return (date.fromisoformat(str(value)[:10]) - today()).days
    except (ValueError, TypeError):
        return None


@app.template_filter("slug")
def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")


# --------------------------------------------------------------------------
# Access control
# --------------------------------------------------------------------------
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            flash("Please log in to continue.", "info")
            nxt = request.full_path.rstrip("?") if request.method == "GET" else None
            return redirect(url_for("login", next=nxt) if nxt else url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def home_for(user):
    return {"student": "jobs", "employer": "employer_dashboard", "admin": "admin_dashboard"}[user["role"]]


# --------------------------------------------------------------------------
# Data access helpers
# --------------------------------------------------------------------------
JOB_COLUMNS = (
    "SELECT j.*, c.name AS company_name, c.is_verified AS company_verified, "
    "c.user_id AS company_user_id, c.location AS company_location, c.website AS company_website, "
    "c.description AS company_description, u.is_active AS owner_active "
    "FROM jobs j JOIN companies c ON c.id = j.company_id JOIN users u ON u.id = c.user_id "
)


def fetch_job(job_id):
    return get_db().execute(JOB_COLUMNS + "WHERE j.id = ?", (job_id,)).fetchone()


def job_is_open(job):
    return bool(job["is_active"]) and bool(job["owner_active"]) and job["deadline"] >= today_iso()


def get_company():
    row = get_db().execute("SELECT * FROM companies WHERE user_id = ?", (g.user["id"],)).fetchone()
    if row is None:
        abort(403)
    return row


def get_owned_job(job_id):
    company = get_company()
    job = get_db().execute(
        "SELECT * FROM jobs WHERE id = ? AND company_id = ?", (job_id, company["id"])
    ).fetchone()
    if job is None:
        abort(404)
    return job


def get_student_profile(user_id):
    # Never SELECT the resume blob here: this runs on many pages.
    return get_db().execute(
        "SELECT user_id, phone, college, degree, graduation_year, skills, bio, resume_original, "
        "(CASE WHEN resume_data IS NULL THEN 0 ELSE 1 END) AS has_resume "
        "FROM student_profiles WHERE user_id = ?", (user_id,)).fetchone()


def current_student_skills():
    if g.user and g.user["role"] == "student":
        prof = get_student_profile(g.user["id"])
        if prof:
            return skill_set(prof["skills"])
    return set()


def profile_missing_fields(profile):
    missing = []
    if not profile or not profile["college"]:
        missing.append("college")
    if not profile or not profile["degree"]:
        missing.append("degree")
    if not profile or not profile["graduation_year"]:
        missing.append("graduation year")
    if not profile or not profile["skills"]:
        missing.append("skills")
    return missing


def decorate_jobs(rows, student_skills):
    out = []
    for row in rows:
        job = dict(row)
        m = match_score(student_skills, job["skills"])
        job["match"] = m[0] if m else None
        job["match_tier"] = None if not m else ("high" if m[0] >= 70 else "mid" if m[0] >= 40 else "low")
        out.append(job)
    return out


def student_job_ids(table):
    if g.user and g.user["role"] == "student":
        rows = get_db().execute(f"SELECT job_id FROM {table} WHERE student_id = ?", (g.user["id"],)).fetchall()
        return {r["job_id"] for r in rows}
    return set()


def read_resume(file_storage):
    """Validate a PDF upload. Returns (bytes, display_name), or (None, None). Raises ValueError."""
    if file_storage is None or not file_storage.filename:
        return None, None
    original = file_storage.filename
    if not original.lower().endswith(".pdf"):
        raise ValueError("Resume must be a PDF file.")
    data = file_storage.stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Resume must be 2 MB or smaller.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("That file is not a valid PDF.")
    return data, (secure_filename(original) or "resume.pdf")[:100]


# --------------------------------------------------------------------------
# Public pages
# --------------------------------------------------------------------------
@app.route("/healthz")
def healthz():
    if STARTUP_PROBLEMS:
        return "\n".join(["error"] + STARTUP_PROBLEMS) + "\n", 503, {"Content-Type": "text/plain"}
    get_db().execute("SELECT 1").fetchone()
    return "ok", 200, {"Content-Type": "text/plain"}


@app.route("/")
def index():
    db = get_db()
    skills = current_student_skills()
    rows = db.execute(
        JOB_COLUMNS + "WHERE j.is_active = 1 AND u.is_active = 1 AND j.deadline >= ? "
        "ORDER BY j.created_at DESC, j.id DESC LIMIT 6", (today_iso(),)
    ).fetchall()
    stats = {
        "jobs": db.execute(
            "SELECT COUNT(*) FROM jobs j JOIN companies c ON c.id = j.company_id JOIN users u ON u.id = c.user_id "
            "WHERE j.is_active = 1 AND u.is_active = 1 AND j.deadline >= ?", (today_iso(),)).fetchone()[0],
        "companies": db.execute(
            "SELECT COUNT(DISTINCT c.id) FROM companies c JOIN jobs j ON j.company_id = c.id "
            "JOIN users u ON u.id = c.user_id WHERE j.is_active = 1 AND u.is_active = 1 AND j.deadline >= ?",
            (today_iso(),)).fetchone()[0],
    }
    return render_template("index.html", jobs=decorate_jobs(rows, skills), categories=CATEGORIES, stats=stats,
                           saved_ids=student_job_ids("saved_jobs"))


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="images/favicon.ico"), code=301)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/internships")
def internships():
    return redirect(url_for("jobs", type="Internship"))


@app.route("/jobs")
def jobs():
    db = get_db()
    q = request.args.get("q", "").strip()[:80]
    location = request.args.get("location", "").strip()[:60]
    skill = request.args.get("skill", "").strip()[:40]
    jtype = request.args.get("type", "")
    sort = request.args.get("sort", "newest")
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        page = 1
    if jtype not in JOB_TYPES:
        jtype = ""
    if sort not in ("newest", "deadline", "match"):
        sort = "newest"

    where = ["j.is_active = 1", "u.is_active = 1", "j.deadline >= ?"]
    params = [today_iso()]
    if q:
        like = f"%{escape_like(q)}%"
        where.append("(j.title LIKE ? ESCAPE '\\' OR c.name LIKE ? ESCAPE '\\' OR j.skills LIKE ? ESCAPE '\\')")
        params += [like, like, like]
    if location:
        where.append("j.location LIKE ? ESCAPE '\\'")
        params.append(f"%{escape_like(location)}%")
    if skill:
        where.append("j.skills LIKE ? ESCAPE '\\'")
        params.append(f"%{escape_like(skill)}%")
    if jtype:
        where.append("j.job_type = ?")
        params.append(jtype)

    from_sql = ("FROM jobs j JOIN companies c ON c.id = j.company_id JOIN users u ON u.id = c.user_id WHERE "
                + " AND ".join(where))
    select_sql = ("SELECT j.*, c.name AS company_name, c.is_verified AS company_verified " + from_sql)
    total = db.execute("SELECT COUNT(*) " + from_sql, params).fetchone()[0]
    pages = max(1, math.ceil(total / PER_PAGE))
    page = min(page, pages)
    skills = current_student_skills()

    if sort == "match" and skills:
        rows = db.execute(select_sql + " LIMIT 500", params).fetchall()
        listing = decorate_jobs(rows, skills)
        listing.sort(key=lambda j: (-(j["match"] if j["match"] is not None else -1), j["deadline"]))
        listing = listing[(page - 1) * PER_PAGE: page * PER_PAGE]
    else:
        order = "j.deadline ASC, j.id DESC" if sort == "deadline" else "j.created_at DESC, j.id DESC"
        rows = db.execute(select_sql + f" ORDER BY {order} LIMIT ? OFFSET ?",
                          params + [PER_PAGE, (page - 1) * PER_PAGE]).fetchall()
        listing = decorate_jobs(rows, skills)

    locations = [r[0] for r in db.execute(
        "SELECT DISTINCT j.location FROM jobs j JOIN companies c ON c.id = j.company_id "
        "JOIN users u ON u.id = c.user_id WHERE j.is_active = 1 AND u.is_active = 1 AND j.deadline >= ? "
        "ORDER BY j.location", (today_iso(),)).fetchall()]
    args = {k: v for k, v in (("q", q), ("location", location), ("skill", skill), ("type", jtype),
                              ("sort", sort if sort != "newest" else "")) if v}
    return render_template("jobs.html", jobs=listing, total=total, page=page, pages=pages, args=args,
                           q=q, location=location, skill=skill, jtype=jtype, sort=sort, locations=locations,
                           saved_ids=student_job_ids("saved_jobs"), has_skills=bool(skills))


@app.route("/jobs/<int:job_id>")
def job_details(job_id):
    job = fetch_job(job_id)
    if job is None:
        abort(404)
    is_owner = bool(g.user) and g.user["id"] == job["company_user_id"]
    is_admin = bool(g.user) and g.user["role"] == "admin"
    open_now = job_is_open(job)
    if not open_now and not (is_owner or is_admin):
        abort(404)
    application = saved = None
    match = None
    student_skills = set()
    if g.user and g.user["role"] == "student":
        db = get_db()
        application = db.execute("SELECT * FROM applications WHERE student_id = ? AND job_id = ?",
                                 (g.user["id"], job_id)).fetchone()
        saved = db.execute("SELECT 1 FROM saved_jobs WHERE student_id = ? AND job_id = ?",
                           (g.user["id"], job_id)).fetchone()
        student_skills = current_student_skills()
        match = match_score(student_skills, job["skills"])
    return render_template("job_details.html", job=job, open_now=open_now, is_owner=is_owner,
                           application=application, saved=bool(saved), match=match,
                           student_skills=student_skills)


@app.post("/jobs/<int:job_id>/apply")
@role_required("student")
def apply(job_id):
    db = get_db()
    job = fetch_job(job_id)
    if job is None or not job_is_open(job):
        flash("This opportunity is closed or no longer available.", "error")
        return redirect(url_for("jobs"))
    missing = profile_missing_fields(get_student_profile(g.user["id"]))
    if missing:
        flash("Complete your profile before applying. Missing: " + ", ".join(missing) + ".", "error")
        return redirect(url_for("profile"))
    note = request.form.get("cover_note", "").strip()
    if len(note) > 1000:
        flash("Cover note must be 1000 characters or fewer.", "error")
        return redirect(url_for("job_details", job_id=job_id))
    stamp = now_str()
    try:
        db.execute("INSERT INTO applications (student_id, job_id, cover_note, status, applied_at, updated_at) "
                   "VALUES (?, ?, ?, 'Applied', ?, ?)", (g.user["id"], job_id, note, stamp, stamp))
        notify(db, job["company_user_id"], f"New application from {g.user['name']} for {job['title']}.",
               url_for("job_applicants", job_id=job_id))
        db.commit()
    except database.INTEGRITY_ERRORS:
        db.rollback()
        flash("You have already applied for this opportunity.", "info")
        return redirect(url_for("job_details", job_id=job_id))
    flash("Application submitted. Track it under My Applications.", "success")
    return redirect(url_for("job_details", job_id=job_id))


@app.post("/jobs/<int:job_id>/save")
@role_required("student")
def toggle_save(job_id):
    db = get_db()
    job = fetch_job(job_id)
    if job is None:
        abort(404)
    exists = db.execute("SELECT 1 FROM saved_jobs WHERE student_id = ? AND job_id = ?",
                        (g.user["id"], job_id)).fetchone()
    if exists:
        db.execute("DELETE FROM saved_jobs WHERE student_id = ? AND job_id = ?", (g.user["id"], job_id))
        flash("Removed from your saved jobs.", "info")
    else:
        db.execute("INSERT INTO saved_jobs (student_id, job_id, saved_at) VALUES (?, ?, ?)",
                   (g.user["id"], job_id, now_str()))
        flash("Job saved.", "success")
    db.commit()
    return redirect(safe_next(request.form.get("next"), url_for("job_details", job_id=job_id)))


# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for(home_for(g.user)))
    if request.method == "GET":
        return render_template("register.html", form={}, errors=[])
    f = request.form
    errors = []
    role = f.get("role", "student")
    if role not in ("student", "employer"):
        role = "student"
        errors.append("Choose whether you are a student or an employer.")
    name = f.get("name", "").strip()
    email = f.get("email", "").strip().lower()
    pw = f.get("password", "")
    company_name = f.get("company_name", "").strip()
    company_location = f.get("company_location", "").strip()
    if not 2 <= len(name) <= 80:
        errors.append("Enter your full name (2 to 80 characters).")
    if len(email) > 120 or not EMAIL_RE.match(email):
        errors.append("Enter a valid email address.")
    problem = password_problem(pw)
    if problem:
        errors.append(problem)
    elif pw != f.get("confirm_password", ""):
        errors.append("Passwords do not match.")
    if role == "employer":
        if not 2 <= len(company_name) <= 100:
            errors.append("Enter your company name (2 to 100 characters).")
        if not 2 <= len(company_location) <= 80:
            errors.append("Enter your company location (2 to 80 characters).")
    db = get_db()
    if not errors and db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        errors.append("An account with this email already exists. Log in instead.")
    if errors:
        return render_template("register.html", form=f, errors=errors), 400
    try:
        cur = db.execute("INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
                         (name, email, generate_password_hash(pw), role, now_str()))
        uid = cur.lastrowid
        if role == "student":
            db.execute("INSERT INTO student_profiles (user_id) VALUES (?)", (uid,))
        else:
            db.execute("INSERT INTO companies (user_id, name, location) VALUES (?, ?, ?)",
                       (uid, company_name, company_location))
        db.commit()
    except database.INTEGRITY_ERRORS:
        db.rollback()
        return render_template("register.html", form=f,
                               errors=["An account with this email already exists. Log in instead."]), 400
    session.clear()
    session["uid"] = uid
    session.permanent = True
    if role == "student":
        flash("Account created. Add your education and skills so we can match you with openings.", "success")
        return redirect(url_for("profile"))
    flash("Account created. Post your first opening.", "success")
    return redirect(url_for("employer_dashboard"))


_DUMMY_HASH = None


def dummy_hash():
    """Hash used to equalise timing for unknown emails. Built lazily, never at import time."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = generate_password_hash("not-a-real-password-1")
    return _DUMMY_HASH


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for(home_for(g.user)))
    nxt = request.args.get("next") or request.form.get("next") or ""
    if request.method == "GET":
        return render_template("login.html", form={}, errors=[], next=nxt)
    email = request.form.get("email", "").strip().lower()
    pw = request.form.get("password", "")
    key = f"{request.remote_addr}|{email}"
    if too_many_attempts(key):
        return render_template("login.html", form=request.form, next=nxt,
                               errors=["Too many failed attempts. Wait 10 minutes and try again."]), 429
    user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    ok = check_password_hash(user["password_hash"] if user else dummy_hash(), pw)
    if not user or not ok:
        record_fail(key)
        return render_template("login.html", form=request.form, next=nxt,
                               errors=["Email or password is incorrect."]), 401
    if not user["is_active"]:
        return render_template("login.html", form=request.form, next=nxt,
                               errors=["This account is suspended. Contact the site admin."]), 403
    _FAILS.pop(key, None)
    session.clear()
    session["uid"] = user["id"]
    session.permanent = True
    flash(f"Welcome back, {user['name']}.", "success")
    return redirect(safe_next(nxt, url_for(home_for(user))))


@app.post("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.post("/account/password")
@login_required
def change_password():
    f = request.form
    user = g.user
    if not check_password_hash(user["password_hash"], f.get("current_password", "")):
        flash("Current password is incorrect.", "error")
    else:
        problem = password_problem(f.get("new_password", ""))
        if problem:
            flash(problem, "error")
        elif f.get("new_password") != f.get("confirm_password"):
            flash("New passwords do not match.", "error")
        else:
            db = get_db()
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                       (generate_password_hash(f["new_password"]), user["id"]))
            db.commit()
            session["_csrf"] = secrets.token_hex(16)
            flash("Password changed.", "success")
    return redirect(url_for("profile"))


# --------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------
@app.route("/profile", methods=["GET", "POST"])
@role_required("student", "employer")
def profile():
    db = get_db()
    is_student = g.user["role"] == "student"
    if request.method == "GET":
        data = get_student_profile(g.user["id"]) if is_student else get_company()
        return render_template("profile.html", data=data, form=dict(data), errors=[], is_student=is_student)

    f = request.form
    errors = []
    if is_student:
        current = get_student_profile(g.user["id"])
        phone = f.get("phone", "").strip()
        college = f.get("college", "").strip()
        degree = f.get("degree", "").strip()
        bio = f.get("bio", "").strip()
        year_raw = f.get("graduation_year", "").strip()
        skills, skill_err = normalize_skills(f.get("skills", ""))
        if phone and not PHONE_RE.match(phone):
            errors.append("Phone number may contain digits, spaces, dashes and a leading +.")
        if not 2 <= len(college) <= 100:
            errors.append("Enter your college name (2 to 100 characters).")
        if not 2 <= len(degree) <= 80:
            errors.append("Enter your degree (2 to 80 characters).")
        year = None
        if not year_raw.isdigit() or not 2000 <= int(year_raw) <= 2040:
            errors.append("Graduation year must be between 2000 and 2040.")
        else:
            year = int(year_raw)
        if skill_err:
            errors.append(skill_err)
        elif not skills:
            errors.append("Add at least one skill.")
        if len(bio) > 500:
            errors.append("Bio must be 500 characters or fewer.")
        resume_bytes = original = None
        file = request.files.get("resume")
        if not errors and file and file.filename:
            try:
                resume_bytes, original = read_resume(file)
            except ValueError as exc:
                errors.append(str(exc))
        if errors:
            return render_template("profile.html", data=current, form=f, errors=errors, is_student=True), 400
        uid = g.user["id"]
        db.execute("UPDATE student_profiles SET phone=?, college=?, degree=?, graduation_year=?, skills=?, bio=? "
                   "WHERE user_id=?", (phone, college, degree, year, skills, bio, uid))
        if resume_bytes:
            db.execute("UPDATE student_profiles SET resume_data=?, resume_original=? WHERE user_id=?",
                       (resume_bytes, original, uid))
        elif f.get("remove_resume") == "1":
            db.execute("UPDATE student_profiles SET resume_data=NULL, resume_original=NULL WHERE user_id=?", (uid,))
        db.commit()
        flash("Profile saved.", "success")
        return redirect(url_for("profile"))

    company = get_company()
    name = f.get("company_name", "").strip()
    location = f.get("location", "").strip()
    website = f.get("website", "").strip()
    description = f.get("description", "").strip()
    if not 2 <= len(name) <= 100:
        errors.append("Enter your company name (2 to 100 characters).")
    if not 2 <= len(location) <= 80:
        errors.append("Enter your company location (2 to 80 characters).")
    if website and (len(website) > 150 or not re.match(r"^https?://[^\s]+$", website)):
        errors.append("Website must start with http:// or https:// and be 150 characters or fewer.")
    if len(description) > 1000:
        errors.append("Description must be 1000 characters or fewer.")
    if errors:
        return render_template("profile.html", data=company, form=f, errors=errors, is_student=False), 400
    db.execute("UPDATE companies SET name=?, location=?, website=?, description=? WHERE id=?",
               (name, location, website, description, company["id"]))
    db.commit()
    flash("Company profile saved.", "success")
    return redirect(url_for("profile"))


@app.route("/resume/<int:student_id>")
@login_required
def resume(student_id):
    db = get_db()
    exists = db.execute("SELECT 1 FROM student_profiles WHERE user_id = ? AND resume_data IS NOT NULL",
                        (student_id,)).fetchone()
    if exists is None:
        abort(404)
    allowed = g.user["id"] == student_id or g.user["role"] == "admin"
    if not allowed and g.user["role"] == "employer":
        allowed = db.execute(
            "SELECT 1 FROM applications a JOIN jobs j ON j.id = a.job_id JOIN companies c ON c.id = j.company_id "
            "WHERE a.student_id = ? AND c.user_id = ? LIMIT 1", (student_id, g.user["id"])).fetchone() is not None
    if not allowed:
        abort(403)
    row = db.execute("SELECT resume_original, resume_data FROM student_profiles WHERE user_id = ?",
                     (student_id,)).fetchone()
    return send_file(io.BytesIO(bytes(row["resume_data"])), mimetype="application/pdf", as_attachment=True,
                     download_name=row["resume_original"] or "resume.pdf")


# --------------------------------------------------------------------------
# Student: applications, saved jobs, notifications
# --------------------------------------------------------------------------
@app.route("/applications")
@role_required("student")
def applications():
    rows = get_db().execute(
        "SELECT a.*, j.title, j.job_type, j.location, j.deadline, c.name AS company_name, c.location AS company_location "
        "FROM applications a JOIN jobs j ON j.id = a.job_id JOIN companies c ON c.id = j.company_id "
        "WHERE a.student_id = ? ORDER BY a.applied_at DESC", (g.user["id"],)).fetchall()
    return render_template("applications.html", apps=rows)


@app.post("/applications/<int:app_id>/withdraw")
@role_required("student")
def withdraw_application(app_id):
    db = get_db()
    row = db.execute("SELECT a.*, j.title, c.user_id AS employer_id FROM applications a "
                     "JOIN jobs j ON j.id = a.job_id JOIN companies c ON c.id = j.company_id "
                     "WHERE a.id = ? AND a.student_id = ?", (app_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    if row["status"] not in ("Applied", "Under Review"):
        flash("Only applications that are still pending can be withdrawn.", "error")
    else:
        db.execute("UPDATE applications SET status = 'Withdrawn', updated_at = ? WHERE id = ?", (now_str(), app_id))
        notify(db, row["employer_id"], f"{g.user['name']} withdrew their application for {row['title']}.",
               url_for("job_applicants", job_id=row["job_id"]))
        db.commit()
        flash("Application withdrawn.", "info")
    return redirect(url_for("applications"))


@app.route("/saved")
@role_required("student")
def saved_jobs():
    rows = get_db().execute(
        JOB_COLUMNS + "JOIN saved_jobs s ON s.job_id = j.id WHERE s.student_id = ? ORDER BY s.saved_at DESC",
        (g.user["id"],)).fetchall()
    listing = [j for j in decorate_jobs(rows, current_student_skills())]
    for j in listing:
        j["is_open"] = bool(j["is_active"]) and bool(j["owner_active"]) and j["deadline"] >= today_iso()
    return render_template("saved_jobs.html", jobs=listing, saved_ids={j["id"] for j in listing})


@app.route("/notifications")
@login_required
def notifications():
    db = get_db()
    rows = db.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 50",
                      (g.user["id"],)).fetchall()
    db.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0", (g.user["id"],))
    db.commit()
    return render_template("notifications.html", items=rows)


# --------------------------------------------------------------------------
# Employer
# --------------------------------------------------------------------------
@app.route("/employer")
@role_required("employer")
def employer_dashboard():
    company = get_company()
    rows = get_db().execute(
        "SELECT j.*, (SELECT COUNT(*) FROM applications a WHERE a.job_id = j.id AND a.status != 'Withdrawn') AS applicants, "
        "(SELECT COUNT(*) FROM applications a WHERE a.job_id = j.id AND a.status = 'Applied') AS new_applicants "
        "FROM jobs j WHERE j.company_id = ? ORDER BY j.created_at DESC, j.id DESC", (company["id"],)).fetchall()
    t = today_iso()
    stats = {
        "open": sum(1 for r in rows if r["is_active"] and r["deadline"] >= t),
        "applicants": sum(r["applicants"] for r in rows),
        "new": sum(r["new_applicants"] for r in rows),
    }
    return render_template("employer_dashboard.html", company=company, jobs=rows, stats=stats)


def validate_job_form(existing_deadline=None):
    f = request.form
    errors = []
    title = f.get("title", "").strip()
    jtype = f.get("job_type", "")
    location = f.get("location", "").strip()
    qualification = f.get("qualification", "").strip()
    salary = f.get("salary", "").strip()
    description = f.get("description", "").strip()
    deadline_raw = f.get("deadline", "").strip()
    skills, skill_err = normalize_skills(f.get("skills", ""), required=True)
    if not 3 <= len(title) <= 100:
        errors.append("Job title must be 3 to 100 characters.")
    if jtype not in JOB_TYPES:
        errors.append("Choose Internship or Full-time.")
    if not 2 <= len(location) <= 80:
        errors.append("Location must be 2 to 80 characters.")
    if skill_err:
        errors.append(skill_err)
    if not 2 <= len(qualification) <= 100:
        errors.append("Qualification must be 2 to 100 characters.")
    if len(salary) > 60:
        errors.append("Salary or stipend must be 60 characters or fewer.")
    if not 30 <= len(description) <= 4000:
        errors.append("Description must be 30 to 4000 characters.")
    try:
        d = date.fromisoformat(deadline_raw)
    except ValueError:
        errors.append("Enter a valid last date to apply.")
    else:
        if d < today() and deadline_raw != existing_deadline:
            errors.append("Last date to apply cannot be in the past.")
        elif d > today() + timedelta(days=366):
            errors.append("Last date to apply must be within the next year.")
    data = {"title": title, "job_type": jtype, "location": location, "skills": skills,
            "qualification": qualification, "salary": salary, "description": description,
            "deadline": deadline_raw}
    return data, errors


@app.route("/employer/jobs/new", methods=["GET", "POST"])
@role_required("employer")
def job_new():
    company = get_company()
    if request.method == "GET":
        return render_template("job_form.html", mode="new", form={}, errors=[], job=None)
    data, errors = validate_job_form()
    if errors:
        return render_template("job_form.html", mode="new", form=request.form, errors=errors, job=None), 400
    db = get_db()
    cur = db.execute(
        "INSERT INTO jobs (company_id, title, job_type, location, skills, qualification, salary, description, "
        "deadline, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (company["id"], data["title"], data["job_type"], data["location"], data["skills"], data["qualification"],
         data["salary"], data["description"], data["deadline"], now_str()))
    db.commit()
    flash("Job posted. It is now visible to students.", "success")
    return redirect(url_for("job_details", job_id=cur.lastrowid))


@app.route("/employer/jobs/<int:job_id>/edit", methods=["GET", "POST"])
@role_required("employer")
def job_edit(job_id):
    job = get_owned_job(job_id)
    if request.method == "GET":
        return render_template("job_form.html", mode="edit", form=dict(job), errors=[], job=job)
    data, errors = validate_job_form(existing_deadline=job["deadline"])
    if errors:
        return render_template("job_form.html", mode="edit", form=request.form, errors=errors, job=job), 400
    db = get_db()
    db.execute("UPDATE jobs SET title=?, job_type=?, location=?, skills=?, qualification=?, salary=?, "
               "description=?, deadline=? WHERE id=?",
               (data["title"], data["job_type"], data["location"], data["skills"], data["qualification"],
                data["salary"], data["description"], data["deadline"], job_id))
    db.commit()
    flash("Job updated.", "success")
    return redirect(url_for("employer_dashboard"))


@app.post("/employer/jobs/<int:job_id>/toggle")
@role_required("employer")
def job_toggle(job_id):
    job = get_owned_job(job_id)
    db = get_db()
    db.execute("UPDATE jobs SET is_active = ? WHERE id = ?", (0 if job["is_active"] else 1, job_id))
    db.commit()
    flash("Listing closed to new applications." if job["is_active"] else "Listing reopened.", "info")
    return redirect(url_for("employer_dashboard"))


@app.post("/employer/jobs/<int:job_id>/delete")
@role_required("employer")
def job_delete(job_id):
    get_owned_job(job_id)
    db = get_db()
    db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    db.commit()
    flash("Job and its applications were deleted.", "info")
    return redirect(url_for("employer_dashboard"))


@app.route("/employer/jobs/<int:job_id>/applicants")
@role_required("employer")
def job_applicants(job_id):
    job = get_owned_job(job_id)
    status = request.args.get("status", "")
    if status not in ALL_STATUSES:
        status = ""
    sql = ("SELECT a.*, u.name, u.email, sp.phone, sp.college, sp.degree, sp.graduation_year, "
           "sp.skills AS student_skills, sp.resume_original FROM applications a "
           "JOIN users u ON u.id = a.student_id LEFT JOIN student_profiles sp ON sp.user_id = a.student_id "
           "WHERE a.job_id = ?")
    params = [job_id]
    if status:
        sql += " AND a.status = ?"
        params.append(status)
    rows = get_db().execute(sql + " ORDER BY a.applied_at DESC", params).fetchall()
    people = []
    for r in rows:
        p = dict(r)
        m = match_score(skill_set(p["student_skills"]), job["skills"])
        p["match"] = m[0] if m else None
        people.append(p)
    return render_template("applicants.html", job=job, people=people, status=status, all_statuses=ALL_STATUSES)


@app.post("/employer/applications/<int:app_id>/status")
@role_required("employer")
def update_status(app_id):
    db = get_db()
    row = db.execute(
        "SELECT a.*, j.title, j.id AS jid FROM applications a JOIN jobs j ON j.id = a.job_id "
        "JOIN companies c ON c.id = j.company_id WHERE a.id = ? AND c.user_id = ?",
        (app_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    new_status = request.form.get("status", "")
    if new_status not in EMPLOYER_STATUSES:
        flash("Choose a valid status.", "error")
    elif row["status"] == "Withdrawn":
        flash("The student withdrew this application. Its status cannot be changed.", "error")
    elif new_status == row["status"]:
        flash("Status is already " + new_status + ".", "info")
    else:
        db.execute("UPDATE applications SET status = ?, updated_at = ? WHERE id = ?", (new_status, now_str(), app_id))
        notify(db, row["student_id"], f"Your application for {row['title']} is now: {new_status}.",
               url_for("applications"))
        db.commit()
        flash(f"Status updated to {new_status}. The student has been notified.", "success")
    return redirect(url_for("job_applicants", job_id=row["jid"], status=request.form.get("filter", "") or None))


# --------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------
@app.route("/admin")
@role_required("admin")
def admin_dashboard():
    db = get_db()
    tab = request.args.get("tab", "overview")
    if tab not in ADMIN_TABS:
        tab = "overview"
    q = request.args.get("q", "").strip()[:80]
    like = f"%{escape_like(q)}%"
    ctx = {"tab": tab, "q": q, "rows": [], "stats": None, "backend": database.backend_name(),
           "supabase_url": os.environ.get("SUPABASE_URL", "")}
    if tab == "overview":
        one = lambda sql, *p: db.execute(sql, p).fetchone()[0]
        ctx["stats"] = {
            "students": one("SELECT COUNT(*) FROM users WHERE role = 'student'"),
            "employers": one("SELECT COUNT(*) FROM users WHERE role = 'employer'"),
            "unverified": one("SELECT COUNT(*) FROM companies WHERE is_verified = 0"),
            "jobs": one("SELECT COUNT(*) FROM jobs"),
            "open_jobs": one("SELECT COUNT(*) FROM jobs j JOIN companies c ON c.id = j.company_id "
                             "JOIN users u ON u.id = c.user_id WHERE j.is_active = 1 AND u.is_active = 1 AND j.deadline >= ?",
                             today_iso()),
            "applications": one("SELECT COUNT(*) FROM applications"),
        }
    elif tab == "students":
        sql = "SELECT u.*, sp.college, sp.degree FROM users u LEFT JOIN student_profiles sp ON sp.user_id = u.id WHERE u.role = 'student'"
        params = []
        if q:
            sql += " AND (u.name LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')"
            params += [like, like]
        ctx["rows"] = db.execute(sql + " ORDER BY u.id DESC LIMIT 200", params).fetchall()
    elif tab == "employers":
        sql = ("SELECT u.id AS user_id, u.name, u.email, u.is_active, c.id AS company_id, c.name AS company_name, "
               "c.is_verified, (SELECT COUNT(*) FROM jobs j WHERE j.company_id = c.id) AS job_count "
               "FROM users u JOIN companies c ON c.user_id = u.id WHERE u.role = 'employer'")
        params = []
        if q:
            sql += " AND (c.name LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')"
            params += [like, like]
        ctx["rows"] = db.execute(sql + " ORDER BY u.id DESC LIMIT 200", params).fetchall()
    else:
        sql = ("SELECT j.*, c.name AS company_name, (SELECT COUNT(*) FROM applications a WHERE a.job_id = j.id) AS applicants "
               "FROM jobs j JOIN companies c ON c.id = j.company_id")
        params = []
        if q:
            sql += " WHERE (j.title LIKE ? ESCAPE '\\' OR c.name LIKE ? ESCAPE '\\')"
            params += [like, like]
        ctx["rows"] = db.execute(sql + " ORDER BY j.id DESC LIMIT 200", params).fetchall()
    return render_template("admin_dashboard.html", **ctx)


def admin_back():
    tab = request.form.get("tab", "overview")
    if tab not in ADMIN_TABS:
        tab = "overview"
    return redirect(url_for("admin_dashboard", tab=tab, q=request.form.get("q", "")[:80] or None))


@app.post("/admin/supabase-check")
@role_required("admin")
def admin_supabase_check():
    ok, message = supabase_client.ping(os.environ.get("SUPABASE_URL", ""),
                                       os.environ.get("SUPABASE_PUBLISHABLE_KEY", ""))
    flash("Supabase API: " + message, "success" if ok else "error")
    try:
        get_db().execute("SELECT 1").fetchone()
        flash(f"Database ({database.backend_name()}): connected.", "success")
    except Exception as exc:
        flash("Database check failed (" + type(exc).__name__ + ").", "error")
    return redirect(url_for("admin_dashboard"))


@app.post("/admin/users/<int:user_id>/toggle")
@role_required("admin")
def admin_user_toggle(user_id):
    db = get_db()
    target = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        abort(404)
    if target["role"] == "admin":
        flash("Admin accounts cannot be suspended here.", "error")
    else:
        new_state = 0 if target["is_active"] else 1
        db.execute("UPDATE users SET is_active = ? WHERE id = ?", (new_state, user_id))
        db.commit()
        flash(f"{target['name']} was {'reactivated' if new_state else 'suspended'}.", "success")
    return admin_back()


@app.post("/admin/users/<int:user_id>/delete")
@role_required("admin")
def admin_user_delete(user_id):
    db = get_db()
    target = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        abort(404)
    if target["role"] == "admin":
        flash("Admin accounts cannot be deleted here.", "error")
    else:
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))
        db.commit()
        flash(f"{target['name']} and all related data were deleted.", "info")
    return admin_back()


@app.post("/admin/companies/<int:company_id>/verify")
@role_required("admin")
def admin_company_verify(company_id):
    db = get_db()
    company = db.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    if company is None:
        abort(404)
    new_state = 0 if company["is_verified"] else 1
    db.execute("UPDATE companies SET is_verified = ? WHERE id = ?", (new_state, company_id))
    if new_state:
        notify(db, company["user_id"], "Your company is now verified on CareerBridge.", url_for("employer_dashboard"))
    db.commit()
    flash(f"{company['name']} is now {'verified' if new_state else 'unverified'}.", "success")
    return admin_back()


@app.post("/admin/jobs/<int:job_id>/toggle")
@role_required("admin")
def admin_job_toggle(job_id):
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if job is None:
        abort(404)
    db.execute("UPDATE jobs SET is_active = ? WHERE id = ?", (0 if job["is_active"] else 1, job_id))
    db.commit()
    flash("Listing hidden from students." if job["is_active"] else "Listing is visible again.", "success")
    return admin_back()


@app.post("/admin/jobs/<int:job_id>/delete")
@role_required("admin")
def admin_job_delete(job_id):
    db = get_db()
    if db.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
        abort(404)
    db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    db.commit()
    flash("Listing removed.", "info")
    return admin_back()


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------
ERROR_TEXT = {
    403: "Your account does not have access to this page.",
    404: "We could not find that page. It may have been removed or closed.",
    405: "That action is not allowed on this page.",
    413: "The uploaded file is too large. Resumes must be PDF files of 2 MB or less.",
    429: "Too many requests. Wait a moment and try again.",
}


@app.errorhandler(HTTPException)
def http_error(exc):
    code = exc.code or 500
    message = ERROR_TEXT.get(code) or exc.description
    return render_template("error.html", code=code, title=exc.name, message=message), code


@app.errorhandler(500)
def server_error(_exc):
    return render_template("error.html", code=500, title="Something went wrong",
                           message="An unexpected error occurred. Try again, and contact support if it continues."), 500
