"""Persistence layer for SemTrack.

One code path serves two database engines:

* SQLite  - local development and tests (a single file on disk).
* PostgreSQL - the shared, hosted database every device talks to in production.

The engine is chosen from ``DATABASE_URL``:

* ``postgresql://user:pass@host:5432/dbname``  -> PostgreSQL (needs ``psycopg``)
* ``sqlite:///absolute/or/relative/path.db``    -> SQLite file
* unset                                         -> ``semtrack.db`` next to this file

All SQL in the app is written with ``?`` placeholders; the adapter rewrites them
for PostgreSQL. Inserts that need the new id go through ``DBConnection.insert``,
which uses ``RETURNING id`` (supported by PostgreSQL and SQLite >= 3.35).

Schema changes are applied by numbered, additive migrations recorded in
``schema_migrations``. Migrations only create tables or add columns; they never
drop or rewrite existing rows.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from werkzeug.security import check_password_hash, generate_password_hash


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "semtrack.db"


# ── Connection adapter ───────────────────────────────────────────────────


@dataclass(frozen=True)
class DatabaseConfig:
    dialect: str  # "sqlite" | "postgres"
    target: str  # file path for sqlite, DSN for postgres

    @property
    def is_postgres(self) -> bool:
        return self.dialect == "postgres"

    def describe(self) -> str:
        if self.is_postgres:
            # Never expose credentials: show only the host/db part.
            tail = self.target.rsplit("@", 1)[-1]
            return f"postgresql://…@{tail}"
        return f"sqlite:///{self.target}"


def resolve_database(
    database_url: str | None = None, db_path: Path | str | None = None
) -> DatabaseConfig:
    """Decide which database to use. Explicit db_path wins (used by tests)."""
    if db_path:
        return DatabaseConfig("sqlite", str(db_path))
    url = (database_url or "").strip()
    if not url:
        return DatabaseConfig("sqlite", str(DEFAULT_DB_PATH))
    if url.startswith("sqlite:///"):
        return DatabaseConfig("sqlite", url[len("sqlite:///") :])
    if url.startswith("postgres://"):
        # Some hosts still hand out the legacy scheme; psycopg accepts both,
        # but normalise for consistency.
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return DatabaseConfig("postgres", url)
    raise ValueError(
        "DATABASE_URL must start with postgresql:// (or postgres://) or sqlite:///"
    )


def _sqlite_dict_factory(cursor: sqlite3.Cursor, row: tuple) -> dict[str, Any]:
    return {col[0]: row[idx] for idx, col in enumerate(cursor.description)}


class DBConnection:
    """Small wrapper giving SQLite and PostgreSQL the same calling convention.

    Rows are always plain dicts.
    """

    def __init__(self, raw: Any, dialect: str):
        self.raw = raw
        self.dialect = dialect

    @property
    def is_postgres(self) -> bool:
        return self.dialect == "postgres"

    def _sql(self, sql: str) -> str:
        if self.is_postgres:
            return sql.replace("%", "%%").replace("?", "%s")
        return sql

    def execute(self, sql: str, params: Iterable[Any] = ()) -> Any:
        params = tuple(params)
        if self.is_postgres:
            cur = self.raw.cursor()
            cur.execute(self._sql(sql), params)
            return cur
        return self.raw.execute(sql, params)

    def insert(self, sql: str, params: Iterable[Any] = ()) -> int:
        """Run an INSERT and return the new row id."""
        row = self.execute(sql.rstrip().rstrip(";") + " RETURNING id", params).fetchone()
        return int(row["id"])

    def commit(self) -> None:
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()


def get_connection(config: DatabaseConfig | Path | str = DEFAULT_DB_PATH) -> DBConnection:
    if not isinstance(config, DatabaseConfig):
        config = DatabaseConfig("sqlite", str(config))
    if config.is_postgres:
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise RuntimeError(
                "DATABASE_URL points to PostgreSQL but psycopg is not installed. "
                "Run: pip install -r requirements.txt"
            ) from exc
        # prepare_threshold=None: never create server-side prepared statements.
        # Connection poolers in transaction mode (e.g. Supabase's pooler on
        # port 6543, PgBouncer) can hand each transaction a different backend,
        # where a previously prepared statement does not exist.
        raw = psycopg.connect(
            config.target, row_factory=dict_row, connect_timeout=10, prepare_threshold=None
        )
        return DBConnection(raw, "postgres")

    raw = sqlite3.connect(config.target, timeout=10)
    raw.row_factory = _sqlite_dict_factory
    raw.execute("PRAGMA foreign_keys = ON;")
    return DBConnection(raw, "sqlite")


# ── Schema & migrations ──────────────────────────────────────────────────


def _types(conn: DBConnection) -> dict[str, str]:
    if conn.is_postgres:
        return {"pk": "BIGSERIAL PRIMARY KEY", "real": "DOUBLE PRECISION", "fk": "BIGINT"}
    return {"pk": "INTEGER PRIMARY KEY AUTOINCREMENT", "real": "REAL", "fk": "INTEGER"}


# Version 1 is the original prototype schema (unchanged so existing local
# databases are recognised as-is).
_BASE_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id {pk},
        email TEXT UNIQUE NOT NULL,
        full_name TEXT NOT NULL,
        roll_number TEXT NOT NULL,
        program TEXT NOT NULL DEFAULT 'B.Tech CSE · Year 1',
        password_hash TEXT NOT NULL,
        share_anonymous_templates INTEGER NOT NULL DEFAULT 0,
        allow_advisor_preview INTEGER NOT NULL DEFAULT 0,
        is_demo INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS course_templates (
        id {pk},
        slug TEXT UNIQUE NOT NULL,
        code TEXT NOT NULL,
        name TEXT NOT NULL,
        campus TEXT NOT NULL,
        description TEXT NOT NULL,
        target_score {real} NOT NULL DEFAULT 80.0,
        components_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS courses (
        id {pk},
        user_id {fk} NOT NULL,
        code TEXT NOT NULL,
        name TEXT NOT NULL,
        term TEXT NOT NULL DEFAULT 'Monsoon 2026',
        target_score {real} NOT NULL DEFAULT 80.0,
        total_scale {real} NOT NULL DEFAULT 100.0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS components (
        id {pk},
        course_id {fk} NOT NULL,
        name TEXT NOT NULL,
        rule_type TEXT NOT NULL,
        rule_param INTEGER NOT NULL DEFAULT 0,
        expected_count INTEGER NOT NULL DEFAULT 1,
        total_weight {real} NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS assessments (
        id {pk},
        component_id {fk} NOT NULL,
        title TEXT NOT NULL,
        score {real},
        maximum {real} NOT NULL,
        item_weight {real},
        status TEXT NOT NULL DEFAULT 'graded',
        due_label TEXT,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (component_id) REFERENCES components(id) ON DELETE CASCADE
    )
    """,
]


def _column_names(conn: DBConnection, table: str) -> set[str]:
    if conn.is_postgres:
        rows = conn.execute(
            "SELECT column_name AS name FROM information_schema.columns WHERE table_name = ?",
            (table,),
        ).fetchall()
    else:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def _add_columns(conn: DBConnection, table: str, columns: list[tuple[str, str]]) -> None:
    existing = _column_names(conn, table)
    for name, ddl in columns:
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _migration_2_profiles_semesters_catalog(conn: DBConnection) -> None:
    """Student profile, semester scoping, catalogue cache, grade distributions."""
    t = _types(conn)
    _add_columns(
        conn,
        "users",
        [
            ("institution_id", "TEXT"),
            ("institution_name", "TEXT"),
            ("batch_year", "INTEGER"),
            ("current_semester", "INTEGER"),
            ("onboarded", "INTEGER NOT NULL DEFAULT 0"),
        ],
    )
    _add_columns(
        conn,
        "courses",
        [
            ("semester_no", "INTEGER"),
            ("acronym", "TEXT"),
            ("credits", "INTEGER"),
            ("catalog_source", "TEXT"),
            ("catalog_synced_at", "TEXT"),
        ],
    )
    # Existing accounts already have courses: mark them onboarded so they are
    # not forced through onboarding; their courses keep semester_no NULL and
    # appear under "Unassigned" until the student moves them.
    conn.execute("UPDATE users SET onboarded = 1 WHERE id IN (SELECT DISTINCT user_id FROM courses)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_courses_user_semester ON courses (user_id, semester_no)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS catalog_cache (
            institution_id TEXT PRIMARY KEY,
            source_url TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            record_count INTEGER NOT NULL,
            skipped_count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL,
            source_last_modified TEXT,
            source_etag TEXT
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS grade_distributions (
            id {t['pk']},
            course_id {t['fk']} NOT NULL UNIQUE,
            cohort_label TEXT NOT NULL,
            source_note TEXT,
            bands_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
        )
        """
    )


def _migration_3_terms_and_benchmark_provenance(conn: DBConnection) -> None:
    """Terms & Conditions acceptance; mark synthetic (demo-only) benchmark data.

    Equivalent SQL (PostgreSQL / Supabase and SQLite):
        ALTER TABLE users ADD COLUMN terms_accepted_at TEXT;
        ALTER TABLE users ADD COLUMN terms_version TEXT;
        ALTER TABLE grade_distributions ADD COLUMN is_synthetic INTEGER NOT NULL DEFAULT 0;
    """
    _add_columns(conn, "users", [("terms_accepted_at", "TEXT"), ("terms_version", "TEXT")])
    _add_columns(conn, "grade_distributions", [("is_synthetic", "INTEGER NOT NULL DEFAULT 0")])


MIGRATIONS: list[tuple[int, str, Callable[[DBConnection], None]]] = [
    (2, "profiles, semesters, catalogue cache, grade distributions", _migration_2_profiles_semesters_catalog),
    (3, "terms acceptance, synthetic benchmark flag", _migration_3_terms_and_benchmark_provenance),
]


def _applied_versions(conn: DBConnection) -> set[int]:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    return {r["version"] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()}


def migrate(conn: DBConnection) -> list[int]:
    """Create the base schema and apply pending migrations. Returns versions applied."""
    t = _types(conn)
    for stmt in _BASE_SCHEMA:
        conn.execute(stmt.format(**t))
    applied = _applied_versions(conn)
    if 1 not in applied:
        conn.execute(
            "INSERT INTO schema_migrations (version, description) VALUES (1, 'base schema')"
        )
    newly: list[int] = []
    for version, description, fn in MIGRATIONS:
        if version in applied:
            continue
        fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
            (version, description),
        )
        newly.append(version)
    conn.commit()
    return newly


def init_db(
    config: DatabaseConfig | Path | str = DEFAULT_DB_PATH, seed_demo: bool = True
) -> None:
    """Create/upgrade tables, sync built-in templates, optionally seed demo data."""
    conn = get_connection(config)
    try:
        migrate(conn)
        for tpl in COURSE_TEMPLATES:
            conn.execute(
                """
                INSERT INTO course_templates (slug, code, name, campus, description, target_score, components_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    code=excluded.code,
                    name=excluded.name,
                    campus=excluded.campus,
                    description=excluded.description,
                    target_score=excluded.target_score,
                    components_json=excluded.components_json
                """,
                (
                    tpl["slug"],
                    tpl["code"],
                    tpl["name"],
                    tpl["campus"],
                    tpl["description"],
                    tpl["target_score"],
                    json.dumps(tpl["components"]),
                ),
            )
        conn.commit()

        if seed_demo:
            demo_count = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE is_demo = 1"
            ).fetchone()["n"]
            user_count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
            if user_count == 0 and demo_count == 0:
                _seed_demo_accounts(conn)
    finally:
        conn.close()


# ── Built-in course templates ────────────────────────────────────────────

COURSE_TEMPLATES: list[dict[str, Any]] = [
    {
        "slug": "iiitd-hci",
        "code": "DES102",
        "name": "HCI (Human-Computer Interaction)",
        "campus": "IIIT Delhi",
        "description": "Best 3 of 4 quizzes (15 pts), Midsem (15 pts), Design Project (30 pts), Endsem (40 pts).",
        "target_score": 80.0,
        "components": [
            {"name": "Quizzes", "rule_type": "best_n", "rule_param": 3, "expected_count": 4, "total_weight": 15.0},
            {"name": "Midsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 15.0},
            {"name": "Lab & Design Project", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 30.0},
            {"name": "Endsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 40.0},
        ],
    },
    {
        "slug": "iiitd-ip",
        "code": "CSE101",
        "name": "Programming (Intro to Programming)",
        "campus": "IIIT Delhi",
        "description": "Best 6 of 8 Labs (15 pts), Best 2 of 3 Quizzes (10 pts), Assignments (25 pts), Midsem (20 pts), Endsem (30 pts).",
        "target_score": 85.0,
        "components": [
            {"name": "Weekly Labs", "rule_type": "best_n", "rule_param": 6, "expected_count": 8, "total_weight": 15.0},
            {"name": "Quizzes", "rule_type": "best_n", "rule_param": 2, "expected_count": 3, "total_weight": 10.0},
            {"name": "Programming Assignments", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 2, "total_weight": 25.0},
            {"name": "Midsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 20.0},
            {"name": "Endsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 30.0},
        ],
    },
    {
        "slug": "iiitd-dc",
        "code": "ECE111",
        "name": "Digital Circuits",
        "campus": "IIIT Delhi",
        "description": "Drop lowest 1 of 5 Hardware Labs (20 pts), Best 2 of 3 Quizzes (15 pts), Midsem (25 pts), Endsem (40 pts).",
        "target_score": 80.0,
        "components": [
            {"name": "Hardware Labs", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 5, "total_weight": 20.0},
            {"name": "Quizzes", "rule_type": "best_n", "rule_param": 2, "expected_count": 3, "total_weight": 15.0},
            {"name": "Midsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 25.0},
            {"name": "Endsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 40.0},
        ],
    },
    {
        "slug": "iiitd-la",
        "code": "MTH100",
        "name": "Linear Algebra",
        "campus": "IIIT Delhi",
        "description": "Best 4 of 5 Quizzes (20 pts), Midsem (35 pts), Endsem (45 pts).",
        "target_score": 80.0,
        "components": [
            {"name": "Quizzes", "rule_type": "best_n", "rule_param": 4, "expected_count": 5, "total_weight": 20.0},
            {"name": "Midsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 35.0},
            {"name": "Endsem Exam", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 45.0},
        ],
    },
]


def _seed_demo_accounts(conn: "DBConnection") -> None:
    """Seed synthetic IIIT Delhi student accounts with deterministic demo marks."""
    # Demo student 1: Aarav Sharma (matches the exact pitch-deck worked example)
    aarav_id = conn.insert(
        """
        INSERT INTO users (email, full_name, roll_number, program, password_hash, share_anonymous_templates, allow_advisor_preview, is_demo,
                           institution_id, institution_name, batch_year, current_semester, onboarded)
        VALUES (?, ?, ?, ?, ?, 1, 0, 1, 'iiitd', 'IIIT-Delhi', 2026, 1, 1)
        """,
        (
            "aarav26042@iiitd.ac.in",
            "Aarav Sharma",
            "2026042",
            "B.Tech CSAI · Sem 1 (IIIT Delhi)",
            generate_password_hash("demo1234"),
        ),
    )

    # 1. HCI (Exact pitch deck numbers: 12.70/15 best 3 quizzes + 13.425 midsem = 26.12/30, target 80 -> 53.88/70)
    hci_id = conn.insert(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no) VALUES (?, ?, ?, ?, ?, ?, 1)",
        (aarav_id, "DES102", "HCI", "Monsoon 2026", 80.0, 100.0),
    )

    hci_quizzes = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Quizzes", "best_n", 3, 4, 15.0, 1),
    )
    for idx, (title, score, maximum) in enumerate(
        [
            ("Quiz 1", 27.5, 31.0),
            ("Quiz 2", 25.0, 31.0),
            ("Quiz 3", 20.0, 34.0),
            ("Quiz 4", 22.0, 26.0),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
            (hci_quizzes, title, score, maximum, idx),
        )

    hci_midsem = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Midsem Exam", "all_weighted", 0, 1, 15.0, 2),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (hci_midsem, "Midsem Paper", 44.75, 50.0, 1),
    )

    hci_proj = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Design Project & Labs", "all_weighted", 0, 1, 30.0, 3),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (hci_proj, "Final Prototype & Usability Study", 100.0, "Due Dec 18", 1),
    )

    hci_endsem = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (hci_endsem, "Endsem Written Exam", 100.0, "Final Week", 1),
    )

    # 2. Programming (2 pending)
    ip_id = conn.insert(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no) VALUES (?, ?, ?, ?, ?, ?, 1)",
        (aarav_id, "CSE101", "Programming", "Monsoon 2026", 85.0, 100.0),
    )

    ip_labs = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Weekly Labs", "best_n", 4, 5, 20.0, 1),
    )
    for idx, (title, score, maximum, status, due) in enumerate(
        [
            ("Lab 1: Loops & Functions", 18.0, 20.0, "graded", None),
            ("Lab 2: Recursion", 19.0, 20.0, "graded", None),
            ("Lab 3: Dictionaries", 14.0, 20.0, "graded", None),
            ("Lab 4: File I/O", 18.5, 20.0, "graded", None),
            ("Lab 5: OOP Simulation", None, 20.0, "pending", "Due Mon"),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ip_labs, title, score, maximum, status, due, idx),
        )

    ip_quizzes = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Quizzes", "best_n", 2, 3, 15.0, 2),
    )
    for idx, (title, score, maximum, status, due) in enumerate(
        [
            ("Quiz 1", 13.0, 15.0, "graded", None),
            ("Quiz 2", 14.0, 15.0, "graded", None),
            ("Quiz 3", None, 15.0, "pending", "Next Thu"),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (ip_quizzes, title, score, maximum, status, due, idx),
        )

    ip_mid = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Midsem Exam", "all_weighted", 0, 1, 25.0, 3),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (ip_mid, "Midsem Coding + Theory", 41.0, 50.0, 1),
    )

    ip_end = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (ip_end, "Endsem Comprehensive", 100.0, "Final Week", 1),
    )

    # 3. Digital Circuits (Lab due Friday)
    dc_id = conn.insert(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no) VALUES (?, ?, ?, ?, ?, ?, 1)",
        (aarav_id, "ECE111", "Digital Circuits", "Monsoon 2026", 80.0, 100.0),
    )

    dc_labs = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Hardware Labs", "drop_lowest", 1, 5, 20.0, 1),
    )
    for idx, (title, score, maximum, status, due) in enumerate(
        [
            ("Lab 1: Logic Gates", 19.0, 20.0, "graded", None),
            ("Lab 2: K-Maps & Mux", 17.0, 20.0, "graded", None),
            ("Lab 3: Flip-Flops", 15.0, 20.0, "graded", None),
            ("Lab 4: Counters", 18.5, 20.0, "graded", None),
            ("Lab 5: FSM Breadboard", None, 20.0, "pending", "Lab due Friday"),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (dc_labs, title, score, maximum, status, due, idx),
        )

    dc_quizzes = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Quizzes", "best_n", 2, 3, 15.0, 2),
    )
    for idx, (title, score, maximum) in enumerate(
        [
            ("Quiz 1", 18.0, 25.0),
            ("Quiz 2", 21.0, 25.0),
            ("Quiz 3", 22.5, 25.0),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
            (dc_quizzes, title, score, maximum, idx),
        )

    dc_mid = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Midsem Exam", "all_weighted", 0, 1, 25.0, 3),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (dc_mid, "Midsem Exam", 39.0, 50.0, 1),
    )

    dc_end = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (dc_end, "Endsem Exam", 100.0, "Final Week", 1),
    )

    # Demo student 2: Meera Nair (for testing multi-user isolation & switcher)
    meera_id = conn.insert(
        """
        INSERT INTO users (email, full_name, roll_number, program, password_hash, share_anonymous_templates, allow_advisor_preview, is_demo,
                           institution_id, institution_name, batch_year, current_semester, onboarded)
        VALUES (?, ?, ?, ?, ?, 0, 1, 1, 'iiitd', 'IIIT-Delhi', 2026, 1, 1)
        """,
        (
            "meera26118@iiitd.ac.in",
            "Meera Nair",
            "2026118",
            "B.Tech CSD · Sem 1 (IIIT Delhi)",
            generate_password_hash("demo1234"),
        ),
    )
    m_la = conn.insert(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no) VALUES (?, ?, ?, ?, ?, ?, 1)",
        (meera_id, "MTH100", "Linear Algebra", "Monsoon 2026", 85.0, 100.0),
    )
    m_q = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Quizzes", "best_n", 4, 5, 20.0, 1),
    )
    for idx, (title, score, maximum) in enumerate(
        [
            ("Quiz 1", 9.0, 10.0),
            ("Quiz 2", 7.5, 10.0),
            ("Quiz 3", 6.0, 10.0),
            ("Quiz 4", 9.5, 10.0),
            ("Quiz 5", 8.5, 10.0),
        ],
        start=1,
    ):
        conn.execute(
            "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
            (m_q, title, score, maximum, idx),
        )
    m_mid = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Midsem Exam", "all_weighted", 0, 1, 35.0, 2),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (m_mid, "Midsem", 54.0, 60.0, 1),
    )
    m_end = conn.insert(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Endsem Exam", "all_weighted", 0, 1, 45.0, 3),
    )
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (m_end, "Endsem", 100.0, "Final Week", 1),
    )

    _seed_synthetic_benchmarks(conn, aarav_id)
    conn.commit()


# Invented numbers, used only on sample accounts so the Historical Benchmark
# panel can be demonstrated. Always stored with is_synthetic = 1 and shown
# with a "Synthetic demo data" label. Never attached to real accounts.
SYNTHETIC_DEMO_BANDS: list[dict[str, Any]] = [
    {"grade": "A", "min_score": 85.0, "count": 14, "points": 10},
    {"grade": "A-", "min_score": 75.0, "count": 22, "points": 9},
    {"grade": "B", "min_score": 65.0, "count": 31, "points": 8},
    {"grade": "B-", "min_score": 55.0, "count": 18, "points": 7},
    {"grade": "C", "min_score": 45.0, "count": 10, "points": 6},
    {"grade": "D", "min_score": 35.0, "count": 5, "points": 4},
]
SYNTHETIC_SOURCE_NOTE = "Synthetic demo data — not actual student results"


def _seed_synthetic_benchmarks(conn: "DBConnection", user_id: int) -> None:
    rows = conn.execute(
        "SELECT c.id, c.code FROM courses c JOIN users u ON u.id = c.user_id WHERE c.user_id = ? AND u.is_demo = 1",
        (user_id,),
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            INSERT INTO grade_distributions (course_id, cohort_label, source_note, bands_json, updated_at, is_synthetic)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (
                row["id"],
                f"{row['code']} · example cohort (synthetic)",
                SYNTHETIC_SOURCE_NOTE,
                json.dumps(SYNTHETIC_DEMO_BANDS),
                "2026-01-01T00:00:00+00:00",
            ),
        )


def verify_user_password(user_row: dict[str, Any], password: str) -> bool:
    return check_password_hash(user_row["password_hash"], password)


CourseTree = tuple[dict[str, Any], list[tuple[dict[str, Any], list[dict[str, Any]]]]]


def _load_components(conn: DBConnection, course: dict[str, Any]) -> CourseTree:
    comp_rows = conn.execute(
        "SELECT * FROM components WHERE course_id = ? ORDER BY sort_order ASC, id ASC",
        (course["id"],),
    ).fetchall()
    comps_with_items: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for comp in comp_rows:
        item_rows = conn.execute(
            "SELECT * FROM assessments WHERE component_id = ? ORDER BY sort_order ASC, id ASC",
            (comp["id"],),
        ).fetchall()
        comps_with_items.append((dict(comp), [dict(r) for r in item_rows]))
    return course, comps_with_items


def fetch_user_courses_raw(
    conn: DBConnection, user_id: int, semester: int | str | None = None
) -> list[CourseTree]:
    """Return nested (course, [(component, [assessment])]) structures owned by user_id.

    semester: None -> all courses; "none" -> courses without a semester;
    an int -> courses in that semester.
    """
    if semester is None:
        course_rows = conn.execute(
            "SELECT * FROM courses WHERE user_id = ? ORDER BY id ASC", (user_id,)
        ).fetchall()
    elif semester == "none":
        course_rows = conn.execute(
            "SELECT * FROM courses WHERE user_id = ? AND semester_no IS NULL ORDER BY id ASC",
            (user_id,),
        ).fetchall()
    else:
        course_rows = conn.execute(
            "SELECT * FROM courses WHERE user_id = ? AND semester_no = ? ORDER BY id ASC",
            (user_id, int(semester)),
        ).fetchall()
    return [_load_components(conn, dict(c)) for c in course_rows]


def fetch_single_course_raw(
    conn: DBConnection, user_id: int, course_id: int
) -> CourseTree | None:
    """Return a single course owned by user_id, or None if not found / unauthorized."""
    c_row = conn.execute(
        "SELECT * FROM courses WHERE id = ? AND user_id = ?", (course_id, user_id)
    ).fetchone()
    if not c_row:
        return None
    return _load_components(conn, dict(c_row))
