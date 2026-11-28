"""CareerBridge database layer (SQLite).

Creates the schema on first run, guarantees one admin account exists and,
unless SEED_DEMO_DATA=0, loads clearly-labelled demo records once.
"""
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import env_loader  # noqa: F401  (loads .env before anything reads the environment)

from werkzeug.security import generate_password_hash

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
IST = timezone(timedelta(hours=5, minutes=30))


def db_path():
    return os.environ.get("DATABASE_PATH", os.path.join(BASE_DIR, "careerbridge.db"))


def now_dt():
    return datetime.now(IST)


def production():
    return os.environ.get("PRODUCTION", "0") == "1" or os.environ.get("VERCEL", "") == "1"


def seed_enabled():
    """Demo data has publicly known passwords, so it is OFF by default in production."""
    value = os.environ.get("SEED_DEMO_DATA")
    if value is None:
        return not production()
    return value == "1"


def use_pg():
    return os.environ.get("DATABASE_URL", "").strip().startswith(("postgres://", "postgresql://"))


def backend_name():
    return "PostgreSQL (Supabase)" if use_pg() else "SQLite"


def _integrity_errors():
    errors = [sqlite3.IntegrityError]
    if use_pg():
        try:
            import psycopg
            errors.append(psycopg.IntegrityError)
        except ImportError:
            pass
    return tuple(errors)


INTEGRITY_ERRORS = _integrity_errors()

TABLES = ("users", "student_profiles", "companies", "jobs", "applications",
          "saved_jobs", "notifications", "meta")
_RETURNING_TABLES = {"users", "companies", "jobs", "applications", "notifications"}
_INSERT_RE = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.I)


def translate_sql(sql):
    """Convert the app's SQLite-style SQL into PostgreSQL. Returns (sql, wants_returning_id)."""
    out = sql.replace("%", "%%").replace("?", "%s")
    out = re.sub(r"\bLIKE\b", "ILIKE", out)  # SQLite LIKE is case-insensitive, PostgreSQL's is not
    match = _INSERT_RE.match(out)
    returning = bool(match and match.group(1).lower() in _RETURNING_TABLES)
    if returning and "RETURNING" not in out.upper():
        out = out.rstrip().rstrip(";") + " RETURNING id"
    return out, returning


class PgRow:
    """Row that supports row["col"], row[0], keys() and dict(row), like sqlite3.Row."""
    __slots__ = ("_names", "_values")

    def __init__(self, names, values):
        self._names = names
        self._values = tuple(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        try:
            return self._values[self._names.index(key)]
        except ValueError:
            raise KeyError(key) from None

    def keys(self):
        return list(self._names)

    def __iter__(self):
        return iter(self._values)

    def __len__(self):
        return len(self._values)


def _pg_row_factory(cursor):
    names = [col.name for col in cursor.description] if cursor.description else []
    return lambda values: PgRow(names, values)


class PgCursor:
    def __init__(self, cursor, lastrowid=None):
        self._cursor = cursor
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self):
        return self._cursor.rowcount


class PgConnection:
    """Gives a psycopg connection the small sqlite3-style API the app uses."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        translated, returning = translate_sql(sql)
        cursor = self._raw.execute(translated, tuple(params))
        last = None
        if returning:
            row = cursor.fetchone()
            last = row[0] if row is not None else None
        return PgCursor(cursor, last)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()


def _connect_pg():
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("DATABASE_URL is set but psycopg is not installed. "
                           "Run: pip install -r requirements.txt") from exc
    url = os.environ["DATABASE_URL"].strip()
    kwargs = {"row_factory": _pg_row_factory, "connect_timeout": 10,
              "prepare_threshold": None}  # required for Supabase's transaction pooler
    if "sslmode=" not in url:
        kwargs["sslmode"] = "require"
    return PgConnection(psycopg.connect(url, **kwargs))


def get_connection():
    if use_pg():
        return _connect_pg()
    conn = sqlite3.connect(db_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('student', 'employer', 'admin')),
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS student_profiles (
    user_id          INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    phone            TEXT NOT NULL DEFAULT '',
    college          TEXT NOT NULL DEFAULT '',
    degree           TEXT NOT NULL DEFAULT '',
    graduation_year  INTEGER,
    skills           TEXT NOT NULL DEFAULT '',
    bio              TEXT NOT NULL DEFAULT '',
    resume_original  TEXT,
    resume_data      BLOB
);

CREATE TABLE IF NOT EXISTS companies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    location    TEXT NOT NULL DEFAULT '',
    website     TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    is_verified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id    INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    job_type      TEXT NOT NULL CHECK (job_type IN ('Internship', 'Full-time')),
    location      TEXT NOT NULL,
    skills        TEXT NOT NULL,
    qualification TEXT NOT NULL,
    salary        TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL,
    deadline      TEXT NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id      INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    cover_note  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'Applied'
                CHECK (status IN ('Applied', 'Under Review', 'Shortlisted',
                                  'Rejected', 'Selected', 'Withdrawn')),
    applied_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (student_id, job_id)
);

CREATE TABLE IF NOT EXISTS saved_jobs (
    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    job_id     INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    saved_at   TEXT NOT NULL,
    PRIMARY KEY (student_id, job_id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    message    TEXT NOT NULL,
    link       TEXT,
    is_read    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_company     ON jobs(company_id);
CREATE INDEX IF NOT EXISTS idx_jobs_deadline    ON jobs(deadline);
CREATE INDEX IF NOT EXISTS idx_apps_job         ON applications(job_id);
CREATE INDEX IF NOT EXISTS idx_apps_student     ON applications(student_id);
CREATE INDEX IF NOT EXISTS idx_notif_user       ON notifications(user_id, is_read);
"""

DEMO_COMPANIES = [
    ("Nimbus Labs", "Bengaluru", "https://example.com/nimbus", "Cloud-native product studio building developer tools.", 1),
    ("Kaveri Tech Solutions", "Mysuru", "https://example.com/kaveri", "Mid-size IT services company with a fresher-friendly training programme.", 1),
    ("BlueOrbit Systems", "Hyderabad", "https://example.com/blueorbit", "Enterprise software and data engineering.", 0),
    ("Pixelforge Studio", "Pune", "https://example.com/pixelforge", "Design and front-end studio for consumer apps.", 1),
    ("Sahyadri Analytics", "Chennai", "https://example.com/sahyadri", "Analytics and security consulting.", 0),
]

# (company index, title, type, location, skills, qualification, salary, description, days until deadline)
DEMO_JOBS = [
    (0, "Python Developer Intern", "Internship", "Bengaluru", "Python, SQL, Git", "BCA / MCA / BTech",
     "Rs 10,000 per month",
     "Work with the platform team on internal APIs. You will write Python services, query SQL databases and "
     "learn code review habits. Mentorship from a senior engineer is part of the programme.", 45),
    (1, "Flask Backend Intern", "Internship", "Mysuru", "Python, Flask, SQL", "BCA / MCA",
     "Rs 8,000 per month",
     "Build and test REST endpoints for a client project using Flask and SQLite/PostgreSQL. "
     "Good fit for students who have finished a Flask mini project.", 30),
    (3, "Frontend Developer Intern", "Internship", "Pune", "HTML, CSS, JavaScript", "BCA / BSc / BTech",
     "Rs 12,000 per month",
     "Turn designs into responsive pages. You will work in a small team, fix UI bugs and learn accessibility "
     "basics. A public portfolio or GitHub link helps your application.", 25),
    (3, "UI/UX Design Intern", "Internship", "Remote", "Figma, Wireframing, User Research", "Any graduate",
     "Rs 9,000 per month",
     "Support the design team with wireframes, prototypes and usability tests. Share a few design samples "
     "in your application.", 40),
    (1, "Junior Java Developer", "Full-time", "Mysuru", "Java, Spring Boot, SQL", "BE / BTech / MCA",
     "Rs 3.6 LPA",
     "Fresher role on a banking-domain project. Training for the first eight weeks, then you join a delivery "
     "squad. Strong Java fundamentals are required.", 55),
    (2, "Data Analyst Trainee", "Full-time", "Hyderabad", "SQL, Excel, Power BI", "BSc / BCA / MCA",
     "Rs 4.0 LPA",
     "Clean data, build dashboards and present weekly insights to business teams. "
     "Comfort with SQL joins and spreadsheets is expected.", 35),
    (0, "Cloud Support Associate", "Full-time", "Bengaluru", "AWS, Linux, Networking", "BE / BTech / MCA",
     "Rs 4.5 LPA",
     "Handle customer tickets about cloud deployments. You will troubleshoot Linux servers and learn AWS "
     "services on the job. Rotational shifts apply.", 50),
    (4, "Cyber Security Intern", "Internship", "Chennai", "Networking, Linux, Security", "BCA / MCA / BTech",
     "Rs 10,000 per month",
     "Assist consultants with vulnerability assessments on test environments and prepare clear reports. "
     "Knowledge of networking basics and Linux commands is required.", 28),
    (2, "QA Test Engineer Trainee", "Full-time", "Hyderabad", "Testing, Selenium, SQL", "BCA / MCA / BTech",
     "Rs 3.4 LPA",
     "Write test cases, run manual and automated tests and report defects. "
     "Training in Selenium is provided for candidates who know testing fundamentals.", 20),
    (4, "Customer Support Associate", "Full-time", "Chennai", "Support, Communication, Excel", "Any graduate",
     "Rs 2.8 LPA",
     "First-line support for analytics software users. Clear written English and patience are the main "
     "requirements; product training is provided.", 15),
    (1, "React Developer Intern", "Internship", "Remote", "JavaScript, React, HTML, CSS", "BCA / MCA / BTech",
     "Rs 11,000 per month",
     "Build reusable components for an internal dashboard and write basic tests. "
     "You should be comfortable with ES6 JavaScript.", 38),
]


def pg_schema_statements():
    ddl = (SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT",
                          "INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
                 .replace("BLOB", "BYTEA"))
    stmts = [stmt.strip() for stmt in ddl.split(";") if stmt.strip()]
    # Upgrade path for databases created before resumes moved into the database.
    stmts.append("ALTER TABLE student_profiles ADD COLUMN IF NOT EXISTS resume_data BYTEA")
    return stmts


HARDENING_SQL = (
    [f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY" for t in TABLES]
    + ["DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN "
       "EXECUTE 'REVOKE ALL ON TABLE " + ", ".join(TABLES) + " FROM anon, authenticated'; "
       "END IF; END $$"]
)


def _pg_ready(conn):
    """True when a previous start already created and hardened the schema (fast cold starts)."""
    if not conn.execute("SELECT to_regclass('public.meta') IS NOT NULL").fetchone()[0]:
        return False
    return conn.execute("SELECT 1 FROM meta WHERE key = 'schema_v2'").fetchone() is not None


def _init_pg():
    conn = get_connection()
    try:
        if _pg_ready(conn):
            return
    finally:
        conn.close()
    conn = get_connection()
    try:
        # Transaction-level lock: safe with pooling, serialises multiple workers starting together.
        conn.execute("SELECT pg_advisory_xact_lock(727274)")
        for stmt in pg_schema_statements():
            conn.execute(stmt)
        _ensure_admin(conn)
        if seed_enabled():
            _seed_demo(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    # Hardening runs separately so a permissions quirk can never stop the app from starting.
    conn = get_connection()
    try:
        for stmt in HARDENING_SQL:
            conn.execute(stmt)
        conn.execute("INSERT INTO meta (key, value) VALUES ('schema_v2', '1') ON CONFLICT (key) DO NOTHING")
        conn.commit()
    except Exception as exc:
        conn.rollback()
        print("WARNING: could not enable row-level security automatically (" + type(exc).__name__ + "). "
              "Run supabase_schema.sql in the Supabase SQL editor.", file=sys.stderr)
    finally:
        conn.close()


def init_db():
    if use_pg():
        _init_pg()
        return
    folder = os.path.dirname(db_path())
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(student_profiles)").fetchall()}
        if "resume_data" not in columns:  # database created by an older version
            conn.execute("ALTER TABLE student_profiles ADD COLUMN resume_data BLOB")
        conn.commit()
        try:
            _ensure_admin(conn)
            if seed_enabled():
                _seed_demo(conn)
            conn.commit()
        except sqlite3.IntegrityError:
            # Another worker seeded at the same moment; nothing to do.
            conn.rollback()
    finally:
        conn.close()


def _ensure_admin(conn):
    if conn.execute("SELECT 1 FROM users WHERE role = 'admin'").fetchone():
        return
    email = os.environ.get("ADMIN_EMAIL", "admin@careerbridge.local").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD")
    if not password and production():
        print("WARNING: ADMIN_PASSWORD is not set, so no admin account was created. "
              "Set ADMIN_PASSWORD and redeploy.", file=sys.stderr)
        return
    if not password:
        password = "Admin@12345"
        print("WARNING: ADMIN_PASSWORD not set. Using the default admin password. "
              "Change it before going live.", file=sys.stderr)
    conn.execute(
        "INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'admin', ?)",
        ("Site Admin", email, generate_password_hash(password), now_dt().strftime("%Y-%m-%d %H:%M:%S")),
    )


def _seed_demo(conn):
    if conn.execute("SELECT 1 FROM meta WHERE key = 'demo_seeded'").fetchone():
        return
    now = now_dt()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    employer_hash = generate_password_hash("Employer@123")
    company_ids = []
    for i, (name, location, website, description, verified) in enumerate(DEMO_COMPANIES):
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'employer', ?)",
            (f"{name} HR", f"hr{i + 1}@careerbridge.local", employer_hash, stamp),
        )
        cur2 = conn.execute(
            "INSERT INTO companies (user_id, name, location, website, description, is_verified) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (cur.lastrowid, name, location, website, description, verified),
        )
        company_ids.append(cur2.lastrowid)

    job_ids = []
    for n, (ci, title, jtype, loc, skills, qual, salary, desc, days) in enumerate(DEMO_JOBS):
        created = (now - timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")
        deadline = (now.date() + timedelta(days=days)).isoformat()
        cur = conn.execute(
            "INSERT INTO jobs (company_id, title, job_type, location, skills, qualification, salary, "
            "description, deadline, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (company_ids[ci], title, jtype, loc, skills, qual, salary, desc, deadline, created),
        )
        job_ids.append(cur.lastrowid)

    cur = conn.execute(
        "INSERT INTO users (name, email, password_hash, role, created_at) VALUES (?, ?, ?, 'student', ?)",
        ("Demo Student", "student@careerbridge.local", generate_password_hash("Student@123"), stamp),
    )
    sid = cur.lastrowid
    conn.execute(
        "INSERT INTO student_profiles (user_id, phone, college, degree, graduation_year, skills, bio) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (sid, "+91 9000000000", "Demo College of Computer Applications", "MCA", 2026,
         "Python, Flask, SQL, HTML, CSS, JavaScript, Git",
         "Final-year MCA student who has built a Flask mini project and is looking for a backend internship."),
    )
    conn.execute(
        "INSERT INTO applications (student_id, job_id, cover_note, status, applied_at, updated_at) "
        "VALUES (?, ?, ?, 'Under Review', ?, ?)",
        (sid, job_ids[1], "I built a Flask and SQLite project during my MCA and would like to learn on a real team.", stamp, stamp),
    )
    conn.execute("INSERT INTO saved_jobs (student_id, job_id, saved_at) VALUES (?, ?, ?)", (sid, job_ids[0], stamp))
    conn.execute("INSERT INTO meta (key, value) VALUES ('demo_seeded', '1')")
