"""Copy student accounts and records from a local SemTrack SQLite file into the
shared database named by DATABASE_URL (or --target).

* Nothing is deleted from either database.
* Accounts whose email already exists in the target are skipped, never merged
  or overwritten.
* Sample (demo) accounts are skipped unless --include-demo is given.
* Without --apply the script only reports what it would copy.

Usage:
    python migrate_data.py --source semtrack.db                # dry run
    python migrate_data.py --source semtrack.db --apply        # copy
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from db import DatabaseConfig, get_connection, migrate, resolve_database

USER_COLUMNS = [
    "email", "full_name", "roll_number", "program", "password_hash",
    "share_anonymous_templates", "allow_advisor_preview", "is_demo",
    "institution_id", "institution_name", "batch_year", "current_semester", "onboarded",
    "terms_accepted_at", "terms_version",
]
COURSE_COLUMNS = [
    "code", "name", "term", "target_score", "total_scale", "semester_no",
    "acronym", "credits", "catalog_source", "catalog_synced_at",
]
COMPONENT_COLUMNS = ["name", "rule_type", "rule_param", "expected_count", "total_weight", "sort_order"]
ASSESSMENT_COLUMNS = ["title", "score", "maximum", "item_weight", "status", "due_label", "sort_order"]
DISTRIBUTION_COLUMNS = ["cohort_label", "source_note", "bands_json", "updated_at", "is_synthetic"]


def _insert(conn, table: str, columns: list[str], row: dict[str, Any], extra: dict[str, Any]) -> int:
    values = {**{c: row.get(c) for c in columns}, **extra}
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    return conn.insert(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values()))


def copy_accounts(source: DatabaseConfig, target: DatabaseConfig, apply: bool, include_demo: bool) -> dict[str, Any]:
    src = get_connection(source)
    dst = get_connection(target)
    report: dict[str, Any] = {"copied": [], "skipped_existing": [], "skipped_demo": [], "courses": 0, "assessments": 0}
    try:
        migrate(src)  # bring an old local file up to the current schema (additive only)
        migrate(dst)
        for user in src.execute("SELECT * FROM users ORDER BY id").fetchall():
            email = user["email"].lower()
            if user["is_demo"] and not include_demo:
                report["skipped_demo"].append(email)
                continue
            if dst.execute("SELECT id FROM users WHERE LOWER(email) = ?", (email,)).fetchone():
                report["skipped_existing"].append(email)
                continue
            report["copied"].append(email)
            new_user = _insert(dst, "users", USER_COLUMNS, user, {})
            for course in src.execute("SELECT * FROM courses WHERE user_id = ? ORDER BY id", (user["id"],)).fetchall():
                report["courses"] += 1
                new_course = _insert(dst, "courses", COURSE_COLUMNS, course, {"user_id": new_user})
                for comp in src.execute("SELECT * FROM components WHERE course_id = ? ORDER BY id", (course["id"],)).fetchall():
                    new_comp = _insert(dst, "components", COMPONENT_COLUMNS, comp, {"course_id": new_course})
                    for item in src.execute("SELECT * FROM assessments WHERE component_id = ? ORDER BY id", (comp["id"],)).fetchall():
                        report["assessments"] += 1
                        _insert(dst, "assessments", ASSESSMENT_COLUMNS, item, {"component_id": new_comp})
                dist = src.execute("SELECT * FROM grade_distributions WHERE course_id = ?", (course["id"],)).fetchone()
                if dist:
                    _insert(dst, "grade_distributions", DISTRIBUTION_COLUMNS, dist, {"course_id": new_course})
        if apply:
            dst.commit()
        else:
            dst.rollback()
    except Exception:
        dst.rollback()
        raise
    finally:
        src.close()
        dst.close()
    report["applied"] = apply
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="Path to the local SemTrack SQLite file")
    parser.add_argument("--target", default=os.environ.get("DATABASE_URL"), help="Target DATABASE_URL (default: env)")
    parser.add_argument("--apply", action="store_true", help="Write changes (default is a dry run)")
    parser.add_argument("--include-demo", action="store_true", help="Also copy sample accounts")
    args = parser.parse_args(argv)
    if not args.target:
        parser.error("Set DATABASE_URL or pass --target.")
    target = resolve_database(args.target)
    source = DatabaseConfig("sqlite", args.source)
    if not os.path.exists(args.source):
        parser.error(f"Source file not found: {args.source}")
    report = copy_accounts(source, target, apply=args.apply, include_demo=args.include_demo)
    mode = "Copied" if report["applied"] else "Dry run - would copy"
    print(f"{mode} {len(report['copied'])} account(s), {report['courses']} course(s), "
          f"{report['assessments']} assessment(s) into {target.describe()}")
    for email in report["skipped_existing"]:
        print(f"  skipped (already exists in target): {email}")
    if report["skipped_demo"]:
        print(f"  skipped {len(report['skipped_demo'])} sample account(s)")
    if not report["applied"]:
        print("Re-run with --apply to write these changes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
