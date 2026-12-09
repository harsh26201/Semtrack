# SemTrack

SemTrack is a web app for students to track their courses, marks and grade targets across semesters. You sign in with an email account. Your records live in a central database, so you see the same data on any device that opens the same SemTrack site.

## What it does

- **Accounts:** register and sign in with email and password. Registering requires agreeing to the Terms & Conditions, and the acceptance time and terms version are stored. Each student sees only their own records.
- **College and semester setup:** pick your institution, current semester and admission year. Roll number and programme are optional, stay private to your account, and are never used for sign-in or verification.
- **Course import for IIIT-Delhi:** SemTrack lists the courses offered in your semester's term (Monsoon or Winter), taken from the public [TechTree course directory](https://techtree.iiitd.edu.in/). You tick the courses you're actually taking. Nothing is added automatically.
- **Other colleges:** add courses manually. Automatic import isn't available for them yet.
- **Your own grading policy:** each course's components (quizzes, labs, assignments, exams, projects or anything else) and their weights come from you. Each component uses one of three rules: *Best K of N*, *Drop lowest K* of N, or *All items count*. Built-in templates are only optional, editable starting points. **Edit Policy / Weights** changes names, weights, rules, N and K, or adds and removes components, at any time. Recorded marks are kept and everything is recalculated. Every assessment is marked KEEP, DROP or PENDING, with an optional calculation trail.
- **Policy checks:** Best K of N needs 1 ≤ K ≤ N, and Drop lowest K needs 0 ≤ K < N, so at least one item always counts. The total weight can't exceed 100. A component with fewer items than its rule needs says so in its header (for example "Needs at least 4 items; currently 2 added"). Missing items never count as completed.
- **Target planner and what-if simulator:** see the marks you need on the remaining work to reach a target, and try hypothetical scores without saving them.
- **Semesters:** change your current semester whenever you like. Earlier semesters, courses and marks stay as they are and remain available from the semester menu.
- **Weighted trend chart:** a menu switches between an overview of all components (earned, missed on graded work, not graded yet) and the items of a single component.
- **Historical comparison and benchmark:** enter a past offering's grade cutoffs for a course to see which grade band your marks fall in. If you also enter how many students got each grade, you get a percentile range for that cohort and the cohort's median grade. Optional grade points per grade (from your institution's published scheme) give an estimated grade-point average. That average is labelled as an estimate, not an official SGPA or CGPA. The dashboard's **Historical Benchmark** section shows this for every course in the semester. SemTrack has no class data of its own: it works only from what you enter and labels each result as final or as a projection. Sample accounts show invented benchmark data, marked "Synthetic demo data — not actual student results". Real accounts never receive it.

## About the IIIT-Delhi course data

TechTree publishes its course directory as a public JSON file. SemTrack fetches that file on the server, validates it and caches it in the database for 24 hours by default. If TechTree can't be reached, SemTrack shows the saved copy with its date, or asks you to add courses manually when no saved copy exists.

The directory gives each course's name, code, acronym, credits, prerequisites, antirequisites and offering term. It does not say which programme or batch a course belongs to, or which electives a student has taken. For that reason:

- odd semesters are matched to Monsoon offerings and even semesters to Winter offerings;
- courses whose number matches your year of study (1xx for first year, 2xx for second) are marked as level matches, which is a hint and not your curriculum;
- imported courses start without any grading components. TechTree is not treated as a source of grading policies, which can be outdated and vary between offerings. You enter the weightages from your course outline.

## Tech stack

- Python and Flask
- SQLite for local development and tests, PostgreSQL for the shared hosted database (through `psycopg`)
- Plain HTML, CSS and JavaScript, with Chart.js bundled in `static/vendor`
- pytest

## Run it locally

You need Python 3.11 or newer (developed and tested with 3.13).

**Windows (PowerShell)**

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5050>. Locally, data is stored in `semtrack.db` in the project folder, and two synthetic sample accounts are available from the sign-in page.

A local copy is only for development. Its accounts exist on that one machine. Other devices see your data only when everyone uses the same hosted deployment (see below).

## Run the tests

```bash
python -m pytest
```

The tests use temporary SQLite databases and a saved sample of TechTree rows in `tests/fixtures/`. They don't need network access. To run the platform tests against PostgreSQL, set `SEMTRACK_TEST_DATABASE_URL` to an empty, disposable database. Its `public` schema is dropped and recreated for each test.

## Configuration

SemTrack reads its settings from environment variables. It does **not** load `.env` files by itself, so set them in your shell or in your hosting dashboard. `.env.example` lists them all.

| Variable | Purpose |
| --- | --- |
| `SEMTRACK_ENV` | Set to `production` on the hosted app. This turns on secure cookies and HSTS, trusts one proxy hop, disables sample accounts, and refuses to start unless the two variables below are set. |
| `SEMTRACK_SECRET_KEY` | Long random string that signs session cookies. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. |
| `DATABASE_URL` | `postgresql://USER:PASSWORD@HOST:5432/DBNAME` for the shared database, or `sqlite:///path/to/file.db`. If unset, `semtrack.db` is used. |
| `SEMTRACK_DEMO_ACCOUNTS` | `1` or `0` to force sample accounts on or off. |
| `SEMTRACK_CATALOG_TTL_HOURS` | How long a fetched course directory is reused (default `24`). |

To set a variable for one session, use `$env:DATABASE_URL="postgresql://..."` in PowerShell or `export DATABASE_URL=postgresql://...` in macOS/Linux shells.

## Deploying (shared accounts across devices)

Cross-device access works only when every device opens one deployed URL, backed by one database. To deploy:

1. Create a managed PostgreSQL database with any provider, for example Supabase. On Supabase, copy a **pooler** connection string from *Connect* (the session pooler on port 5432 or the transaction pooler on port 6543). Both work over IPv4, which most web hosts need. SemTrack turns off server-side prepared statements, so the transaction pooler is fine. Append `?sslmode=require` if the string doesn't already set it. The connection string is a secret: keep it in the host's environment variables, never in the code or the browser.
2. Deploy this repository to a Python web host. The `Procfile` start command is `gunicorn --preload --workers 2 --bind 0.0.0.0:$PORT "app:create_app()"`.
3. On the host, set `SEMTRACK_ENV=production`, `SEMTRACK_SECRET_KEY` and `DATABASE_URL`, and serve the app over HTTPS.
4. Check `GET /api/health`. It reports `"database": "postgres"` when the shared database is connected.

Tables are created and upgraded automatically on start-up, and each applied version is recorded in `schema_migrations`. Migrations only add tables and columns, so no manual SQL is needed. For reference, migration 3 (terms acceptance, synthetic-data flag) is equivalent to:

```sql
ALTER TABLE users ADD COLUMN terms_accepted_at TEXT;
ALTER TABLE users ADD COLUMN terms_version TEXT;
ALTER TABLE grade_distributions ADD COLUMN is_synthetic INTEGER NOT NULL DEFAULT 0;
```

Accounts created before the Terms & Conditions existed keep working. Their `terms_accepted_at` is empty.

To move accounts from a local `semtrack.db` into the shared database:

```bash
python migrate_data.py --source semtrack.db --target "postgresql://..."           # preview only
python migrate_data.py --source semtrack.db --target "postgresql://..." --apply   # copy
```

Accounts whose email already exists in the target are skipped, never overwritten. Sample accounts are skipped unless you pass `--include-demo`.

**Current limits:** sign-in rate limiting is kept in memory, so each app process counts attempts separately. There is no password-reset or email-verification flow yet.

## Project layout

```
app.py              Flask app and JSON API
rules_engine.py     Grading rules, target planner (no database access)
db.py               Database adapter (SQLite/PostgreSQL), schema, migrations, sample data
course_catalog.py   Institution list and the TechTree course-directory provider
comparison.py       Historical grade-slab comparison and the semester benchmark
migrate_data.py     Copy accounts from a local SQLite file into the shared database
templates/, static/ Front end
tests/              pytest suite and fixtures
```
