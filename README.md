# SemTrack

SemTrack is a web app for tracking courses, marks and grade targets
across semesters. Students can manage their own grading policies,
monitor performance and compare results with historical grade data.

## Features

-   **Accounts:** Register and sign in using email and password. Terms &
    Conditions must be accepted during registration. Each account can
    access only its own records.
-   **College and semester setup:** Select your institution, current
    semester and admission year. Roll number and programme are optional.
-   **IIIT-Delhi course import:** Import course details from the public
    [TechTree directory](https://techtree.iiitd.edu.in/). Students
    select the courses they are taking.
-   **Manual course entry:** Students from other institutions can add
    courses manually.
-   **Grading policies:** Create and edit assessment components such as
    quizzes, labs, assignments and exams. Set their weights and choose
    between Best K of N, Drop Lowest K or All Items Count. Templates are
    optional starting points, not official grading policies.
-   **Marks and calculations:** Enter and edit assessment marks.
    SemTrack calculates completed weight, current pace and KEEP, DROP or
    PENDING status for each item.
-   **Policy validation:** Checks N and K values, component weights and
    assessment counts. Missing assessments are not treated as completed.
-   **Target planner:** Calculate the marks needed on remaining
    assessments to reach a target. The what-if simulator lets you test
    hypothetical scores without saving them.
-   **Semester history:** Switch semesters without losing previously
    entered courses or marks.
-   **Performance chart:** View an overview of all components or inspect
    individual assessment items.
-   **Historical benchmark:** Enter previous course grade cutoffs and,
    optionally, student counts to estimate grade bands and percentile
    ranges. Any grade-point average is an estimate, not an official SGPA
    or CGPA.

## Course data

SemTrack uses the public TechTree course directory for IIIT-Delhi course
information. It imports course names, codes, acronyms, credits and
available prerequisite and offering-term details.

The directory does not provide reliable programme or batch curriculum
mapping. Semester matching and course-level matches are suggestions
only; students must select their own courses.

TechTree is not used for grading weights or assessment rules. Imported
courses start without grading components, which students configure using
their course outlines.

Course data is cached for 24 hours. If TechTree is unavailable, SemTrack
uses the saved copy when available.

## Historical data

SemTrack does not have official class performance records. Historical
comparisons use grade cutoffs and student counts entered by users.
Percentile ranges are shown only when student counts are available.

Sample accounts may contain synthetic benchmark data, clearly labelled
as demo data. Real accounts do not receive synthetic results.

## Tech stack

-   Python and Flask
-   SQLite for local development and PostgreSQL for shared deployments
-   `psycopg` for PostgreSQL connectivity
-   HTML, CSS and JavaScript
-   Chart.js
-   pytest

## Run locally

Requires Python 3.11 or newer.

**Windows (PowerShell)**

``` powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

**macOS / Linux**

``` bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5050.

By default, local data is stored in `semtrack.db`. Local accounts and
records are limited to that database and are not shared across devices.

## Configuration

SemTrack reads configuration from environment variables. It does not
load `.env` files automatically.

  -----------------------------------------------------------------------
  Variable                            Purpose
  ----------------------------------- -----------------------------------
  `SEMTRACK_ENV`                      Set to `production` for a hosted
                                      deployment.

  `SEMTRACK_SECRET_KEY`               Secret used to sign session
                                      cookies.

  `DATABASE_URL`                      PostgreSQL connection URI or SQLite
                                      database path. Defaults to
                                      `semtrack.db`.

  `SEMTRACK_DEMO_ACCOUNTS`            Set to `1` or `0` to enable or
                                      disable sample accounts.

  `SEMTRACK_CATALOG_TTL_HOURS`        Course catalogue cache duration.
                                      Defaults to `24`.
  -----------------------------------------------------------------------

Generate a secret key with:

``` bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

For a local PostgreSQL connection, set `DATABASE_URL` before starting
the app.

**PowerShell:**

``` powershell
$env:DATABASE_URL="your-postgresql-connection-string"
python app.py
```

**macOS / Linux:**

``` bash
export DATABASE_URL="your-postgresql-connection-string"
python app.py
```

Keep database credentials and secret keys out of source control. Do not
commit `.env` files.

## Tests

Run the SQLite test suite with:

``` bash
python -m pytest
```

The tests use temporary databases and local fixtures. PostgreSQL tests
can be run against an empty, disposable database by setting
`SEMTRACK_TEST_DATABASE_URL`. The test setup recreates its `public`
schema.

## Deployment

Cross-device access requires a hosted SemTrack instance connected to one
shared PostgreSQL database. All devices must use the same deployed URL.

For deployment:

1.  Create a managed PostgreSQL database, such as a Supabase project.
2.  Deploy the repository to a Python web host.
3.  Set `SEMTRACK_ENV=production`, `SEMTRACK_SECRET_KEY` and
    `DATABASE_URL` in the host's environment settings.
4.  Enable HTTPS.
5.  Check `/api/health` to verify the database connection.

For Supabase, use a supported pooler connection URI. The transaction
pooler uses port `6543`; SemTrack disables server-side prepared
statements for compatibility.

Database tables and schema upgrades are handled by the application at
startup.

### Moving local data

Use `migrate_data.py` to copy accounts and records from a local SQLite
database to PostgreSQL.

Preview the migration:

``` bash
python migrate_data.py --source semtrack.db --target "postgresql://..."
```

Apply it:

``` bash
python migrate_data.py --source semtrack.db --target "postgresql://..." --apply
```

Existing accounts with matching email addresses are skipped rather than
overwritten. Sample accounts are excluded unless `--include-demo` is
supplied.

## Current limitations

-   Password reset and email verification are not available.
-   Sign-in rate limiting is stored in memory and is separate for each
    app process.
-   Historical comparisons depend on data entered by users; official
    class distributions are not currently available.

## Project structure

``` text
app.py              Flask application and API
rules_engine.py     Grading rules and target calculations
db.py               Database access and schema migrations
course_catalog.py   Institution and course catalogue data
comparison.py       Historical grade comparisons
migrate_data.py     Local-to-PostgreSQL data migration
templates/          HTML templates
static/             CSS, JavaScript and frontend assets
tests/              Automated tests and fixtures
```
