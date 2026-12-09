"""SQLite persistence, schema initialization, and synthetic demo seed for SemTrack."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from werkzeug.security import generate_password_hash, check_password_hash


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "semtrack.db"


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


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    """Create tables and seed synthetic demo records if database is empty."""
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                roll_number TEXT NOT NULL,
                program TEXT NOT NULL DEFAULT 'B.Tech CSE · Year 1',
                password_hash TEXT NOT NULL,
                share_anonymous_templates INTEGER NOT NULL DEFAULT 0,
                allow_advisor_preview INTEGER NOT NULL DEFAULT 0,
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS course_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT UNIQUE NOT NULL,
                code TEXT NOT NULL,
                name TEXT NOT NULL,
                campus TEXT NOT NULL,
                description TEXT NOT NULL,
                target_score REAL NOT NULL DEFAULT 80.0,
                components_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS courses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                name TEXT NOT NULL,
                term TEXT NOT NULL DEFAULT 'Monsoon 2026',
                target_score REAL NOT NULL DEFAULT 80.0,
                total_scale REAL NOT NULL DEFAULT 100.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS components (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                course_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                rule_type TEXT NOT NULL,
                rule_param INTEGER NOT NULL DEFAULT 0,
                expected_count INTEGER NOT NULL DEFAULT 1,
                total_weight REAL NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS assessments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                component_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                score REAL,
                maximum REAL NOT NULL,
                item_weight REAL,
                status TEXT NOT NULL DEFAULT 'graded',
                due_label TEXT,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (component_id) REFERENCES components(id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()

        # Sync built-in course templates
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

        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            _seed_demo_accounts(conn)
    finally:
        conn.close()


def _seed_demo_accounts(conn: sqlite3.Connection) -> None:
    """Seed synthetic IIIT Delhi student accounts with deterministic demo marks."""
    # Demo student 1: Aarav Sharma (matches the exact pitch-deck worked example)
    cur = conn.execute(
        """
        INSERT INTO users (email, full_name, roll_number, program, password_hash, share_anonymous_templates, allow_advisor_preview, is_demo)
        VALUES (?, ?, ?, ?, ?, 1, 0, 1)
        """,
        (
            "aarav26042@iiitd.ac.in",
            "Aarav Sharma",
            "2026042",
            "B.Tech CSAI · Sem 1 (IIIT Delhi)",
            generate_password_hash("demo1234"),
        ),
    )
    aarav_id = cur.lastrowid

    # 1. HCI (Exact pitch deck numbers: 12.70/15 best 3 quizzes + 13.425 midsem = 26.12/30, target 80 -> 53.88/70)
    hci_id = conn.execute(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale) VALUES (?, ?, ?, ?, ?, ?)",
        (aarav_id, "DES102", "HCI", "Monsoon 2026", 80.0, 100.0),
    ).lastrowid

    hci_quizzes = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Quizzes", "best_n", 3, 4, 15.0, 1),
    ).lastrowid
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

    hci_midsem = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Midsem Exam", "all_weighted", 0, 1, 15.0, 2),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (hci_midsem, "Midsem Paper", 44.75, 50.0, 1),
    )

    hci_proj = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Design Project & Labs", "all_weighted", 0, 1, 30.0, 3),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (hci_proj, "Final Prototype & Usability Study", 100.0, "Due Dec 18", 1),
    )

    hci_endsem = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (hci_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (hci_endsem, "Endsem Written Exam", 100.0, "Final Week", 1),
    )

    # 2. Programming (2 pending)
    ip_id = conn.execute(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale) VALUES (?, ?, ?, ?, ?, ?)",
        (aarav_id, "CSE101", "Programming", "Monsoon 2026", 85.0, 100.0),
    ).lastrowid

    ip_labs = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Weekly Labs", "best_n", 4, 5, 20.0, 1),
    ).lastrowid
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

    ip_quizzes = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Quizzes", "best_n", 2, 3, 15.0, 2),
    ).lastrowid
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

    ip_mid = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Midsem Exam", "all_weighted", 0, 1, 25.0, 3),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (ip_mid, "Midsem Coding + Theory", 41.0, 50.0, 1),
    )

    ip_end = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ip_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (ip_end, "Endsem Comprehensive", 100.0, "Final Week", 1),
    )

    # 3. Digital Circuits (Lab due Friday)
    dc_id = conn.execute(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale) VALUES (?, ?, ?, ?, ?, ?)",
        (aarav_id, "ECE111", "Digital Circuits", "Monsoon 2026", 80.0, 100.0),
    ).lastrowid

    dc_labs = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Hardware Labs", "drop_lowest", 1, 5, 20.0, 1),
    ).lastrowid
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

    dc_quizzes = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Quizzes", "best_n", 2, 3, 15.0, 2),
    ).lastrowid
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

    dc_mid = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Midsem Exam", "all_weighted", 0, 1, 25.0, 3),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (dc_mid, "Midsem Exam", 39.0, 50.0, 1),
    )

    dc_end = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (dc_id, "Endsem Exam", "all_weighted", 0, 1, 40.0, 4),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (dc_end, "Endsem Exam", 100.0, "Final Week", 1),
    )

    # Demo student 2: Meera Nair (for testing multi-user isolation & switcher)
    cur2 = conn.execute(
        """
        INSERT INTO users (email, full_name, roll_number, program, password_hash, share_anonymous_templates, allow_advisor_preview, is_demo)
        VALUES (?, ?, ?, ?, ?, 0, 1, 1)
        """,
        (
            "meera26118@iiitd.ac.in",
            "Meera Nair",
            "2026118",
            "B.Tech CSD · Sem 1 (IIIT Delhi)",
            generate_password_hash("demo1234"),
        ),
    )
    meera_id = cur2.lastrowid
    m_la = conn.execute(
        "INSERT INTO courses (user_id, code, name, term, target_score, total_scale) VALUES (?, ?, ?, ?, ?, ?)",
        (meera_id, "MTH100", "Linear Algebra", "Monsoon 2026", 85.0, 100.0),
    ).lastrowid
    m_q = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Quizzes", "best_n", 4, 5, 20.0, 1),
    ).lastrowid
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
    m_mid = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Midsem Exam", "all_weighted", 0, 1, 35.0, 2),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, ?, ?, 'graded', ?)",
        (m_mid, "Midsem", 54.0, 60.0, 1),
    )
    m_end = conn.execute(
        "INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m_la, "Endsem Exam", "all_weighted", 0, 1, 45.0, 3),
    ).lastrowid
    conn.execute(
        "INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order) VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
        (m_end, "Endsem", 100.0, "Final Week", 1),
    )

    conn.commit()


def verify_user_password(user_row: sqlite3.Row, password: str) -> bool:
    return check_password_hash(user_row["password_hash"], password)


def fetch_user_courses_raw(
    conn: sqlite3.Connection, user_id: int
) -> list[tuple[dict[str, Any], list[tuple[dict[str, Any], list[dict[str, Any]]]]]]:
    """Return nested (course, [(component, [assessment])]) structures owned by user_id."""
    course_rows = conn.execute(
        "SELECT * FROM courses WHERE user_id = ? ORDER BY id ASC", (user_id,)
    ).fetchall()

    results: list[tuple[dict[str, Any], list[tuple[dict[str, Any], list[dict[str, Any]]]]]] = []
    for c_row in course_rows:
        course = dict(c_row)
        comp_rows = conn.execute(
            "SELECT * FROM components WHERE course_id = ? ORDER BY sort_order ASC, id ASC",
            (course["id"],),
        ).fetchall()
        comps_with_items: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
        for comp_row in comp_rows:
            comp = dict(comp_row)
            item_rows = conn.execute(
                "SELECT * FROM assessments WHERE component_id = ? ORDER BY sort_order ASC, id ASC",
                (comp["id"],),
            ).fetchall()
            comps_with_items.append((comp, [dict(r) for r in item_rows]))
        results.append((course, comps_with_items))
    return results


def fetch_single_course_raw(
    conn: sqlite3.Connection, user_id: int, course_id: int
) -> tuple[dict[str, Any], list[tuple[dict[str, Any], list[dict[str, Any]]]]] | None:
    """Return a single course owned by user_id, or None if not found / unauthorized."""
    c_row = conn.execute(
        "SELECT * FROM courses WHERE id = ? AND user_id = ?", (course_id, user_id)
    ).fetchone()
    if not c_row:
        return None
    course = dict(c_row)
    comp_rows = conn.execute(
        "SELECT * FROM components WHERE course_id = ? ORDER BY sort_order ASC, id ASC",
        (course["id"],),
    ).fetchall()
    comps_with_items: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for comp_row in comp_rows:
        comp = dict(comp_row)
        item_rows = conn.execute(
            "SELECT * FROM assessments WHERE component_id = ? ORDER BY sort_order ASC, id ASC",
            (comp["id"],),
        ).fetchall()
        comps_with_items.append((comp, [dict(r) for r in item_rows]))
    return course, comps_with_items
