"""Flask application & API for SemTrack."""

from __future__ import annotations

import copy
import json
import os
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import generate_password_hash

from db import (
    DEFAULT_DB_PATH,
    fetch_single_course_raw,
    fetch_user_courses_raw,
    get_connection,
    init_db,
    verify_user_password,
    _seed_demo_accounts,
)
from rules_engine import (
    VALID_RULE_TYPES,
    evaluate_course,
    validate_assessment_values,
)


def create_app(db_path: Path | str | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["SECRET_KEY"] = os.environ.get(
        "SEMTRACK_SECRET_KEY", "semtrack-academic-portal-2026-key"
    )
    app.config["DB_PATH"] = Path(db_path) if db_path else DEFAULT_DB_PATH
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    init_db(app.config["DB_PATH"])

    def _conn():
        return get_connection(app.config["DB_PATH"])

    def _serialize_user(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "email": row["email"],
            "full_name": row["full_name"],
            "roll_number": row["roll_number"],
            "program": row["program"],
            "share_anonymous_templates": bool(row["share_anonymous_templates"]),
            "allow_advisor_preview": bool(row["allow_advisor_preview"]),
            "is_demo": bool(row["is_demo"]),
        }

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user_id = session.get("user_id")
            if not user_id:
                return jsonify({"error": "Authentication required."}), 401
            return fn(*args, **kwargs)

        return wrapper

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok", "engine": "deterministic-python"})

    # ── Auth & Privacy Preferences ──────────────────────────────────────

    @app.get("/api/auth/me")
    def auth_me():
        user_id = session.get("user_id")
        conn = _conn()
        try:
            demo_rows = conn.execute(
                "SELECT id, email, full_name, roll_number, program FROM users WHERE is_demo = 1 ORDER BY id ASC"
            ).fetchall()
            demo_accounts = [dict(r) for r in demo_rows]

            if not user_id:
                return jsonify({"user": None, "demo_accounts": demo_accounts})

            user_row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if not user_row:
                session.clear()
                return jsonify({"user": None, "demo_accounts": demo_accounts})

            return jsonify(
                {
                    "user": _serialize_user(user_row),
                    "demo_accounts": demo_accounts,
                }
            )
        finally:
            conn.close()

    @app.post("/api/auth/demo")
    def auth_demo():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "aarav26042@iiitd.ac.in").strip().lower()
        conn = _conn()
        try:
            user_row = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = ? AND is_demo = 1", (email,)
            ).fetchone()
            if not user_row:
                return jsonify({"error": "Demo account not found."}), 404
            session["user_id"] = user_row["id"]
            return jsonify({"user": _serialize_user(user_row)})
        finally:
            conn.close()

    @app.post("/api/auth/login")
    def auth_login():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "").strip().lower()
        password = payload.get("password") or ""
        if not email or not password:
            return jsonify({"error": "Email and password are required."}), 400
        conn = _conn()
        try:
            user_row = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = ?", (email,)
            ).fetchone()
            if not user_row or not verify_user_password(user_row, password):
                return jsonify({"error": "Invalid email or password."}), 401
            session["user_id"] = user_row["id"]
            return jsonify({"user": _serialize_user(user_row)})
        finally:
            conn.close()

    @app.post("/api/auth/register")
    def auth_register():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "").strip().lower()
        full_name = (payload.get("full_name") or "").strip()
        roll_number = (payload.get("roll_number") or "").strip() or "2026000"
        program = (payload.get("program") or "B.Tech · IIIT Delhi").strip()
        password = payload.get("password") or ""

        if not email or not full_name or len(password) < 4:
            return (
                jsonify(
                    {
                        "error": "Provide full name, email, and a password of at least 4 characters."
                    }
                ),
                400,
            )

        conn = _conn()
        try:
            existing = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = ?", (email,)
            ).fetchone()
            if existing:
                return jsonify({"error": "An account with that email already exists."}), 409

            cur = conn.execute(
                """
                INSERT INTO users (email, full_name, roll_number, program, password_hash, is_demo)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (
                    email,
                    full_name,
                    roll_number,
                    program,
                    generate_password_hash(password),
                ),
            )
            user_id = cur.lastrowid
            conn.commit()
            user_row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            session["user_id"] = user_id
            return jsonify({"user": _serialize_user(user_row)}), 201
        finally:
            conn.close()

    @app.post("/api/auth/logout")
    def auth_logout():
        session.clear()
        return jsonify({"ok": True})

    @app.patch("/api/preferences")
    @login_required
    def update_preferences():
        payload = request.get_json(silent=True) or {}
        user_id = session["user_id"]
        conn = _conn()
        try:
            user_row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            if not user_row:
                return jsonify({"error": "User not found."}), 404

            share_tpl = (
                int(bool(payload["share_anonymous_templates"]))
                if "share_anonymous_templates" in payload
                else user_row["share_anonymous_templates"]
            )
            advisor = (
                int(bool(payload["allow_advisor_preview"]))
                if "allow_advisor_preview" in payload
                else user_row["allow_advisor_preview"]
            )
            conn.execute(
                "UPDATE users SET share_anonymous_templates = ?, allow_advisor_preview = ? WHERE id = ?",
                (share_tpl, advisor, user_id),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
            return jsonify({"user": _serialize_user(updated)})
        finally:
            conn.close()

    # ── Templates & Dashboard ───────────────────────────────────────────

    @app.get("/api/templates")
    def list_templates():
        conn = _conn()
        try:
            rows = conn.execute(
                "SELECT id, slug, code, name, campus, description, target_score, components_json FROM course_templates ORDER BY id ASC"
            ).fetchall()
            templates = []
            for r in rows:
                item = dict(r)
                item["components"] = json.loads(item.pop("components_json"))
                templates.append(item)
            return jsonify({"templates": templates})
        finally:
            conn.close()

    @app.get("/api/dashboard")
    @login_required
    def get_dashboard():
        user_id = session["user_id"]
        conn = _conn()
        try:
            raw_courses = fetch_user_courses_raw(conn, user_id)
            evaluated = [
                evaluate_course(course, comps) for course, comps in raw_courses
            ]
            total_pending = sum(c["pending_count"] for c in evaluated)
            paces = [
                c["current_pace_pct"]
                for c in evaluated
                if c["current_pace_pct"] is not None
            ]
            overall_pace = round(sum(paces) / len(paces), 2) if paces else None

            return jsonify(
                {
                    "courses": evaluated,
                    "summary": {
                        "course_count": len(evaluated),
                        "pending_count": total_pending,
                        "overall_pace_pct": overall_pace,
                    },
                }
            )
        finally:
            conn.close()

    # ── Courses CRUD & Simulation ───────────────────────────────────────

    @app.post("/api/courses")
    @login_required
    def create_course():
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        template_slug = (payload.get("template_slug") or "").strip()

        conn = _conn()
        try:
            if template_slug:
                tpl_row = conn.execute(
                    "SELECT * FROM course_templates WHERE slug = ?", (template_slug,)
                ).fetchone()
                if not tpl_row:
                    return jsonify({"error": "Course template not found."}), 404
                code = (payload.get("code") or tpl_row["code"]).strip()
                name = (payload.get("name") or tpl_row["name"]).strip()
                target_score = float(payload.get("target_score") or tpl_row["target_score"])
                term = (payload.get("term") or "Monsoon 2026").strip()
                components_spec = json.loads(tpl_row["components_json"])
            else:
                code = (payload.get("code") or "").strip()
                name = (payload.get("name") or "").strip()
                term = (payload.get("term") or "Monsoon 2026").strip()
                target_score = float(payload.get("target_score") or 80.0)
                components_spec = payload.get("components") or []
                if not code or not name:
                    return jsonify({"error": "Course code and name are required."}), 400
                if not components_spec:
                    return (
                        jsonify({"error": "Include at least one grading component."}),
                        400,
                    )

            if target_score <= 0 or target_score > 100:
                return jsonify({"error": "Target score must be between 1 and 100."}), 400

            for comp in components_spec:
                rule_type = comp.get("rule_type", "all_weighted")
                if rule_type not in VALID_RULE_TYPES:
                    return jsonify({"error": f"Invalid rule_type: {rule_type}"}), 400
                if float(comp.get("total_weight", 0)) <= 0:
                    return jsonify({"error": "Component weight must be positive."}), 400

            course_id = conn.execute(
                "INSERT INTO courses (user_id, code, name, term, target_score, total_scale) VALUES (?, ?, ?, ?, ?, 100.0)",
                (user_id, code, name, term, target_score),
            ).lastrowid

            for sort_idx, comp in enumerate(components_spec, start=1):
                expected_count = max(1, int(comp.get("expected_count") or 1))
                rule_type = comp.get("rule_type", "all_weighted")
                rule_param = int(comp.get("rule_param") or 0)
                if rule_type == "best_n" and rule_param < 1:
                    rule_param = 1
                comp_id = conn.execute(
                    """
                    INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        course_id,
                        comp["name"].strip(),
                        rule_type,
                        rule_param,
                        expected_count,
                        float(comp["total_weight"]),
                        sort_idx,
                    ),
                ).lastrowid

                # Seed placeholder pending assessments if requested from template
                if template_slug or comp.get("seed_pending"):
                    singular = comp["name"].strip().rstrip("s")
                    for slot in range(1, expected_count + 1):
                        title = (
                            f"{singular} {slot}" if expected_count > 1 else comp["name"].strip()
                        )
                        conn.execute(
                            "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, NULL, 100.0, 'pending', ?)",
                            (comp_id, title, slot),
                        )

            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, course_id)
            return jsonify({"course": evaluate_course(raw[0], raw[1])}), 201
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.patch("/api/courses/<int:course_id>")
    @login_required
    def update_course(course_id: int):
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            raw = fetch_single_course_raw(conn, user_id, course_id)
            if not raw:
                return jsonify({"error": "Course not found."}), 404
            course = raw[0]

            target_score = (
                float(payload["target_score"])
                if "target_score" in payload
                else float(course["target_score"])
            )
            if target_score <= 0 or target_score > 100:
                return jsonify({"error": "Target score must be between 1 and 100."}), 400

            name = (payload.get("name") or course["name"]).strip()
            code = (payload.get("code") or course["code"]).strip()

            conn.execute(
                "UPDATE courses SET target_score = ?, name = ?, code = ? WHERE id = ? AND user_id = ?",
                (target_score, name, code, course_id, user_id),
            )
            conn.commit()
            updated_raw = fetch_single_course_raw(conn, user_id, course_id)
            return jsonify({"course": evaluate_course(updated_raw[0], updated_raw[1])})
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.delete("/api/courses/<int:course_id>")
    @login_required
    def delete_course(course_id: int):
        user_id = session["user_id"]
        conn = _conn()
        try:
            cur = conn.execute(
                "DELETE FROM courses WHERE id = ? AND user_id = ?", (course_id, user_id)
            )
            conn.commit()
            if cur.rowcount == 0:
                return jsonify({"error": "Course not found."}), 404
            return jsonify({"ok": True})
        finally:
            conn.close()

    @app.post("/api/courses/<int:course_id>/simulate")
    @login_required
    def simulate_course(course_id: int):
        """Run a deterministic What-If scenario without modifying the database."""
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            raw = fetch_single_course_raw(conn, user_id, course_id)
            if not raw:
                return jsonify({"error": "Course not found."}), 404

            course, comps_with_items = raw
            baseline = evaluate_course(course, comps_with_items)

            overrides_by_id: dict[int, dict[str, Any]] = {}
            for ov in payload.get("overrides") or []:
                if ov.get("id") is not None:
                    overrides_by_id[int(ov["id"])] = ov

            hypothetical_items = payload.get("hypothetical") or []
            target_override = (
                float(payload["target_score"])
                if payload.get("target_score") is not None
                else None
            )

            sim_comps: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
            for comp, items in comps_with_items:
                cloned_items = copy.deepcopy(items)
                for item in cloned_items:
                    if item["id"] in overrides_by_id:
                        ov = overrides_by_id[item["id"]]
                        score = float(ov["score"]) if ov.get("score") is not None else None
                        maximum = float(ov.get("maximum") or item["maximum"])
                        status = "graded" if score is not None else "pending"
                        validate_assessment_values(score, maximum, status)
                        item["score"] = score
                        item["maximum"] = maximum
                        item["status"] = status

                for h in hypothetical_items:
                    if int(h.get("component_id", -1)) == comp["id"]:
                        score = float(h["score"])
                        maximum = float(h["maximum"])
                        validate_assessment_values(score, maximum, "graded")
                        cloned_items.append(
                            {
                                "id": None,
                                "component_id": comp["id"],
                                "title": h.get("title") or "Simulated Item",
                                "score": score,
                                "maximum": maximum,
                                "status": "graded",
                                "due_label": None,
                            }
                        )
                sim_comps.append((copy.deepcopy(comp), cloned_items))

            simulated = evaluate_course(
                course, sim_comps, target_override=target_override
            )
            return jsonify({"baseline": baseline, "simulated": simulated})
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    # ── Assessments (Mark Entry & Validation) ───────────────────────────

    @app.post("/api/components/<int:component_id>/assessments")
    @login_required
    def add_assessment(component_id: int):
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            owner_row = conn.execute(
                """
                SELECT comp.id, comp.course_id
                FROM components comp
                JOIN courses c ON c.id = comp.course_id
                WHERE comp.id = ? AND c.user_id = ?
                """,
                (component_id, user_id),
            ).fetchone()
            if not owner_row:
                return jsonify({"error": "Component not found."}), 404

            title = (payload.get("title") or "").strip()
            if not title:
                return jsonify({"error": "Assessment title is required."}), 400

            status = payload.get("status", "graded")
            maximum = float(payload.get("maximum") or 0)
            score = (
                float(payload["score"])
                if payload.get("score") not in (None, "")
                else None
            )
            due_label = (payload.get("due_label") or "").strip() or None
            validate_assessment_values(score, maximum, status)

            max_sort = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) FROM assessments WHERE component_id = ?",
                (component_id,),
            ).fetchone()[0]

            conn.execute(
                """
                INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (component_id, title, score, maximum, status, due_label, max_sort + 1),
            )
            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, owner_row["course_id"])
            return jsonify({"course": evaluate_course(raw[0], raw[1])}), 201
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.patch("/api/assessments/<int:assessment_id>")
    @login_required
    def update_assessment(assessment_id: int):
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            row = conn.execute(
                """
                SELECT a.*, comp.course_id
                FROM assessments a
                JOIN components comp ON comp.id = a.component_id
                JOIN courses c ON c.id = comp.course_id
                WHERE a.id = ? AND c.user_id = ?
                """,
                (assessment_id, user_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Assessment not found."}), 404

            title = (payload.get("title") or row["title"]).strip()
            status = payload.get("status", row["status"])
            maximum = float(
                payload["maximum"] if "maximum" in payload else row["maximum"]
            )
            if "score" in payload:
                score = (
                    float(payload["score"])
                    if payload["score"] not in (None, "")
                    else None
                )
            else:
                score = row["score"]

            if status == "graded" and score is None:
                return jsonify({"error": "Graded assessment requires a score."}), 400
            if status == "pending":
                score = None

            due_label = (
                (payload.get("due_label") or "").strip() or None
                if "due_label" in payload
                else row["due_label"]
            )
            validate_assessment_values(score, maximum, status)

            conn.execute(
                """
                UPDATE assessments
                SET title = ?, score = ?, maximum = ?, status = ?, due_label = ?
                WHERE id = ?
                """,
                (title, score, maximum, status, due_label, assessment_id),
            )
            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, row["course_id"])
            return jsonify({"course": evaluate_course(raw[0], raw[1])})
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.delete("/api/assessments/<int:assessment_id>")
    @login_required
    def delete_assessment(assessment_id: int):
        user_id = session["user_id"]
        conn = _conn()
        try:
            row = conn.execute(
                """
                SELECT a.id, comp.course_id
                FROM assessments a
                JOIN components comp ON comp.id = a.component_id
                JOIN courses c ON c.id = comp.course_id
                WHERE a.id = ? AND c.user_id = ?
                """,
                (assessment_id, user_id),
            ).fetchone()
            if not row:
                return jsonify({"error": "Assessment not found."}), 404

            conn.execute("DELETE FROM assessments WHERE id = ?", (assessment_id,))
            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, row["course_id"])
            return jsonify({"course": evaluate_course(raw[0], raw[1])})
        finally:
            conn.close()

    @app.post("/api/demo/reset")
    @login_required
    def reset_demo():
        """Restore synthetic demo accounts and switch to Aarav Sharma."""
        conn = _conn()
        try:
            conn.execute("DELETE FROM users WHERE is_demo = 1")
            conn.commit()
            _seed_demo_accounts(conn)
            aarav = conn.execute(
                "SELECT * FROM users WHERE email = 'aarav26042@iiitd.ac.in'"
            ).fetchone()
            session["user_id"] = aarav["id"]
            return jsonify({"user": _serialize_user(aarav)})
        finally:
            conn.close()

    return app


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", 5050))
    app.run(host="127.0.0.1", port=port, debug=False)
