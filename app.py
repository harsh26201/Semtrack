"""Flask application & API for SemTrack."""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash

from comparison import build_benchmark, course_comparison, validate_bands
from course_catalog import (
    INSTITUTIONS,
    INSTITUTIONS_BY_ID,
    CatalogService,
    CatalogUnavailable,
    build_suggestions,
    institution_payload,
    semester_term_label,
)
from db import (
    _seed_demo_accounts,
    fetch_single_course_raw,
    fetch_user_courses_raw,
    get_connection,
    init_db,
    resolve_database,
    verify_user_password,
)
from rules_engine import (
    evaluate_course,
    validate_assessment_values,
    validate_component_config,
)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LENGTH = 8
MAX_SEMESTER = 12
MAX_COMPONENTS = 20
COURSE_WEIGHT_LIMIT = 100.0
# Bump when the Terms & Conditions text in templates/index.html changes.
TERMS_VERSION = "2026-12-09"
TEMPLATE_DISCLAIMER = (
    "Suggested starting configuration only, not an official grading policy. "
    "Check your course outline and edit the weights and rules to match it."
)
DEV_SECRET_KEY = "semtrack-local-development-only"


def _env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


class RateLimiter:
    """In-memory sliding-window limiter (per process).

    Adequate for a single app instance; with several instances each keeps its
    own counters, so limits become per-instance.
    """

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Record an attempt; return False if the limit is exceeded."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


def _singular(name: str) -> str:
    """'Quizzes' -> 'Quiz', 'Labs' -> 'Lab', 'Midsem Exam' unchanged."""
    if name.lower().endswith("zzes"):
        return name[:-3]
    if name.lower().endswith("s") and not name.lower().endswith("ss"):
        return name[:-1]
    return name


def create_app(
    db_path: Path | str | None = None,
    database_url: str | None = None,
    config: dict[str, Any] | None = None,
) -> Flask:
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    is_production = os.environ.get("SEMTRACK_ENV", "development").lower() == "production"

    secret = os.environ.get("SEMTRACK_SECRET_KEY")
    if not secret:
        if is_production:
            raise RuntimeError("SEMTRACK_SECRET_KEY must be set in production.")
        secret = DEV_SECRET_KEY
    if is_production and not (database_url or os.environ.get("DATABASE_URL")) and not db_path:
        raise RuntimeError(
            "DATABASE_URL must be set in production so every device uses the same shared database."
        )

    db_config = resolve_database(database_url or os.environ.get("DATABASE_URL"), db_path)
    app.config.update(
        SECRET_KEY=secret,
        DB_CONFIG=db_config,
        DB_PATH=Path(db_config.target) if not db_config.is_postgres else None,
        SESSION_COOKIE_NAME="semtrack_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=_env_flag("SESSION_COOKIE_SECURE", is_production),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        DEMO_ACCOUNTS_ENABLED=_env_flag("SEMTRACK_DEMO_ACCOUNTS", not is_production),
        CSRF_ENABLED=True,
        CATALOG_TTL_HOURS=float(os.environ.get("SEMTRACK_CATALOG_TTL_HOURS", "24")),
        IS_PRODUCTION=is_production,
    )
    if config:
        app.config.update(config)

    if _env_flag("SEMTRACK_TRUST_PROXY", is_production):
        # Behind a hosting proxy: trust one hop for client IP and https scheme.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)  # type: ignore[method-assign]

    init_db(db_config, seed_demo=app.config["DEMO_ACCOUNTS_ENABLED"])

    def _conn():
        return get_connection(app.config["DB_CONFIG"])

    catalog = CatalogService(
        _conn,
        ttl=timedelta(hours=app.config["CATALOG_TTL_HOURS"]),
        **({"fetcher": app.config["CATALOG_FETCHER"]} if app.config.get("CATALOG_FETCHER") else {}),
    )
    app.extensions["semtrack_catalog"] = catalog
    limiter = RateLimiter()
    app.extensions["semtrack_limiter"] = limiter

    # ── Helpers ─────────────────────────────────────────────────────────

    def _serialize_user(row: Any) -> dict[str, Any]:
        """Account owner's own view. Roll number is only ever returned here."""
        return {
            "id": row["id"],
            "email": row["email"],
            "full_name": row["full_name"],
            "roll_number": row["roll_number"] or "",
            "program": row["program"] or "",
            "institution_id": row.get("institution_id"),
            "institution_name": row.get("institution_name"),
            "batch_year": row.get("batch_year"),
            "current_semester": row.get("current_semester"),
            "onboarded": bool(row.get("onboarded")),
            "share_anonymous_templates": bool(row["share_anonymous_templates"]),
            "allow_advisor_preview": bool(row["allow_advisor_preview"]),
            "is_demo": bool(row["is_demo"]),
            "terms_accepted_at": row.get("terms_accepted_at"),
            "terms_version": row.get("terms_version"),
        }

    def _csrf_token() -> str:
        token = session.get("csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["csrf_token"] = token
        return token

    def _start_session(user_id: int) -> None:
        csrf = session.get("csrf_token")
        session.clear()
        session.permanent = True
        session["user_id"] = user_id
        session["csrf_token"] = csrf or secrets.token_urlsafe(32)

    def _client_ip() -> str:
        return request.remote_addr or "unknown"

    def _rate_limited(scope: str, email: str = "") -> bool:
        ip = _client_ip()
        ok_ip = limiter.hit(f"{scope}:ip:{ip}", limit=30, window_seconds=600)
        ok_pair = limiter.hit(f"{scope}:pair:{ip}:{email}", limit=8, window_seconds=600) if email else True
        return not (ok_ip and ok_pair)

    def _parse_int(value: Any, field: str, lo: int, hi: int, allow_none: bool = True) -> int | None:
        if value in (None, ""):
            if allow_none:
                return None
            raise ValueError(f"{field} is required.")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{field} must be a whole number.") from None
        if not lo <= number <= hi:
            raise ValueError(f"{field} must be between {lo} and {hi}.")
        return number

    def _load_user(conn, user_id: int):
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    def _load_distribution(conn, course_id: int) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT * FROM grade_distributions WHERE course_id = ?", (course_id,)
        ).fetchone()
        if not row:
            return None
        return {
            "cohort_label": row["cohort_label"],
            "source_note": row["source_note"],
            "bands": json.loads(row["bands_json"]),
            "updated_at": row["updated_at"],
            "is_synthetic": bool(row.get("is_synthetic")),
        }

    def _policy_rows(comps) -> list[dict[str, Any]]:
        """The stored grading policy, as the policy editor needs it."""
        return [
            {
                "id": comp["id"],
                "name": comp["name"],
                "rule_type": comp["rule_type"],
                "rule_param": comp["rule_param"],
                "expected_count": comp["expected_count"],
                "total_weight": comp["total_weight"],
                "item_count": len(items),
                "graded_count": sum(1 for i in items if i.get("status") == "graded"),
            }
            for comp, items in comps
        ]

    def _evaluate(conn, raw) -> dict[str, Any]:
        course, comps = raw
        try:
            result = evaluate_course(course, comps)
            result["policy_error"] = None
        except ValueError as exc:
            # A stored policy the engine rejects (e.g. saved before validation
            # was strict). Show it as needing repair instead of failing the
            # whole dashboard; marks stay untouched.
            result = {
                "id": course["id"],
                "code": course["code"],
                "name": course["name"],
                "term": course.get("term"),
                "target_score": course.get("target_score"),
                "total_scale": course.get("total_scale") or 100.0,
                "configured_weight": 0.0,
                "earned_exact": 0.0,
                "earned_display": 0.0,
                "completed_weight": 0.0,
                "remaining_weight": 0.0,
                "current_pace_pct": None,
                "pending_count": 0,
                "next_due_label": None,
                "components": [],
                "target_plan": None,
                "policy_error": str(exc),
            }
        result["policy"] = _policy_rows(comps)
        result["semester_no"] = course.get("semester_no")
        result["acronym"] = course.get("acronym")
        result["credits"] = course.get("credits")
        result["catalog_source"] = course.get("catalog_source")
        result["comparison"] = course_comparison(result, _load_distribution(conn, course["id"]))
        return result

    def _semester_overview(conn, user_id: int) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT semester_no, COUNT(*) AS course_count, MIN(term) AS term
            FROM courses WHERE user_id = ? GROUP BY semester_no
            """,
            (user_id,),
        ).fetchall()
        return sorted(
            (dict(r) for r in rows),
            key=lambda r: (r["semester_no"] is None, -(r["semester_no"] or 0)),
        )

    def _code_exists(conn, user_id: int, code: str, semester_no: int | None, exclude_id: int | None = None) -> bool:
        if semester_no is None:
            return False
        row = conn.execute(
            "SELECT id FROM courses WHERE user_id = ? AND UPPER(code) = ? AND semester_no = ? AND id != ?",
            (user_id, code.upper(), semester_no, exclude_id or -1),
        ).fetchone()
        return row is not None

    def _validate_policy(components_spec: Any, existing_weight: float = 0.0) -> list[dict[str, Any]]:
        """Validate submitted components with the engine's own rules.

        Returns normalised specs; raises ValueError with a readable message.
        """
        if not isinstance(components_spec, list) or not components_spec:
            raise ValueError("Include at least one grading component.")
        if len(components_spec) > MAX_COMPONENTS:
            raise ValueError(f"A course can have at most {MAX_COMPONENTS} components.")
        normalised: list[dict[str, Any]] = []
        seen: set[str] = set()
        for comp in components_spec:
            if not isinstance(comp, dict):
                raise ValueError("Each component needs a name, rule, items and weight.")
            name = str(comp.get("name") or "").strip()
            if not name:
                raise ValueError("Each component needs a name.")
            if len(name) > 80:
                raise ValueError(f"Component name '{name[:20]}...' is too long (80 characters max).")
            if name.lower() in seen:
                raise ValueError(f"Two components are both called '{name}'. Give each a different name.")
            seen.add(name.lower())
            config = validate_component_config(
                comp.get("rule_type", "all_weighted"),
                comp.get("rule_param"),
                comp.get("expected_count") if comp.get("expected_count") not in (None, "") else 1,
                comp.get("total_weight"),
                name,
            )
            normalised.append({**comp, **config, "name": name})
        total = existing_weight + sum(c["total_weight"] for c in normalised)
        if total > COURSE_WEIGHT_LIMIT + 1e-6:
            raise ValueError(
                f"Component weights add up to {total:g} points; a course's total can't exceed {COURSE_WEIGHT_LIMIT:g}."
            )
        return normalised

    def _insert_components(conn, course_id: int, components_spec: list[dict[str, Any]], seed_pending: bool, start_sort: int = 0, existing_weight: float = 0.0) -> None:
        components_spec = _validate_policy(components_spec, existing_weight)
        for sort_idx, comp in enumerate(components_spec, start=start_sort + 1):
            expected_count = comp["expected_count"]
            rule_type = comp["rule_type"]
            rule_param = comp["rule_param"]
            comp_id = conn.insert(
                """
                INSERT INTO components (course_id, name, rule_type, rule_param, expected_count, total_weight, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    course_id,
                    comp["name"],
                    rule_type,
                    rule_param,
                    expected_count,
                    comp["total_weight"],
                    sort_idx,
                ),
            )
            # Seed placeholder pending assessments if requested from template
            if seed_pending or comp.get("seed_pending"):
                singular = _singular(comp["name"])
                for slot in range(1, expected_count + 1):
                    title = (
                        f"{singular} {slot}" if expected_count > 1 else comp["name"]
                    )
                    conn.execute(
                        "INSERT INTO assessments (component_id, title, score, maximum, status, sort_order) VALUES (?, ?, NULL, 100.0, 'pending', ?)",
                        (comp_id, title, slot),
                    )

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user_id = session.get("user_id")
            if not user_id:
                return jsonify({"error": "Authentication required."}), 401
            return fn(*args, **kwargs)

        return wrapper

    # ── Security hooks ──────────────────────────────────────────────────

    @app.before_request
    def csrf_protect():
        if not app.config["CSRF_ENABLED"]:
            return None
        if request.method in ("GET", "HEAD", "OPTIONS") or not request.path.startswith("/api/"):
            return None
        sent = request.headers.get("X-CSRF-Token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            return jsonify({"error": "Your session expired. Reload the page and try again."}), 403
        return None

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        if app.config["IS_PRODUCTION"]:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    @app.errorhandler(CatalogUnavailable)
    def catalog_unavailable(exc):
        return jsonify({"error": str(exc), "manual_entry_required": True}), 503

    # ── Pages & health ──────────────────────────────────────────────────

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        conn = _conn()
        try:
            conn.execute("SELECT 1 AS ok").fetchone()
            db_ok = True
        except Exception:  # pragma: no cover - depends on infrastructure
            db_ok = False
        finally:
            conn.close()
        return jsonify(
            {
                "status": "ok" if db_ok else "degraded",
                "engine": "deterministic-python",
                "database": app.config["DB_CONFIG"].dialect,
            }
        ), (200 if db_ok else 503)

    # ── Auth & Privacy Preferences ──────────────────────────────────────

    def _demo_accounts(conn) -> list[dict[str, Any]]:
        if not app.config["DEMO_ACCOUNTS_ENABLED"]:
            return []
        rows = conn.execute(
            "SELECT email, full_name, program FROM users WHERE is_demo = 1 ORDER BY id ASC"
        ).fetchall()
        return [dict(r) for r in rows]

    @app.get("/api/auth/me")
    def auth_me():
        user_id = session.get("user_id")
        csrf = _csrf_token()
        conn = _conn()
        try:
            demo_accounts = _demo_accounts(conn)
            base = {"demo_accounts": demo_accounts, "csrf_token": csrf}
            if not user_id:
                return jsonify({"user": None, **base})

            user_row = _load_user(conn, user_id)
            if not user_row:
                session.pop("user_id", None)
                return jsonify({"user": None, **base})

            return jsonify({"user": _serialize_user(user_row), **base})
        finally:
            conn.close()

    @app.post("/api/auth/demo")
    def auth_demo():
        if not app.config["DEMO_ACCOUNTS_ENABLED"]:
            return jsonify({"error": "Sample accounts are disabled on this server."}), 404
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "aarav26042@iiitd.ac.in").strip().lower()
        conn = _conn()
        try:
            user_row = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = ? AND is_demo = 1", (email,)
            ).fetchone()
            if not user_row:
                return jsonify({"error": "Demo account not found."}), 404
            _start_session(user_row["id"])
            return jsonify({"user": _serialize_user(user_row), "csrf_token": session["csrf_token"]})
        finally:
            conn.close()

    @app.post("/api/auth/login")
    def auth_login():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "").strip().lower()
        password = payload.get("password") or ""
        if not email or not password:
            return jsonify({"error": "Email and password are required."}), 400
        if _rate_limited("login", email):
            return jsonify({"error": "Too many sign-in attempts. Wait a few minutes and try again."}), 429
        conn = _conn()
        try:
            user_row = conn.execute(
                "SELECT * FROM users WHERE LOWER(email) = ?", (email,)
            ).fetchone()
            if not user_row or not verify_user_password(user_row, password):
                return jsonify({"error": "Invalid email or password."}), 401
            limiter.reset(f"login:pair:{_client_ip()}:{email}")
            _start_session(user_row["id"])
            return jsonify({"user": _serialize_user(user_row), "csrf_token": session["csrf_token"]})
        finally:
            conn.close()

    @app.post("/api/auth/register")
    def auth_register():
        payload = request.get_json(silent=True) or {}
        email = (payload.get("email") or "").strip().lower()
        full_name = (payload.get("full_name") or "").strip()
        password = payload.get("password") or ""

        if payload.get("accept_terms") is not True:
            return jsonify({"error": "You need to agree to the Terms & Conditions to create an account."}), 400
        if not full_name or len(full_name) > 120:
            return jsonify({"error": "Enter your full name."}), 400
        if not EMAIL_RE.match(email) or len(email) > 254:
            return jsonify({"error": "Enter a valid email address."}), 400
        if len(password) < MIN_PASSWORD_LENGTH or len(password) > 200:
            return jsonify({"error": f"Use a password of at least {MIN_PASSWORD_LENGTH} characters."}), 400
        if _rate_limited("register"):
            return jsonify({"error": "Too many attempts. Wait a few minutes and try again."}), 429

        conn = _conn()
        try:
            existing = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = ?", (email,)
            ).fetchone()
            if existing:
                return jsonify({"error": "An account with that email already exists."}), 409

            user_id = conn.insert(
                """
                INSERT INTO users (email, full_name, roll_number, program, password_hash, is_demo, onboarded,
                                   terms_accepted_at, terms_version)
                VALUES (?, ?, '', '', ?, 0, 0, ?, ?)
                """,
                (
                    email,
                    full_name,
                    generate_password_hash(password),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    TERMS_VERSION,
                ),
            )
            conn.commit()
            user_row = _load_user(conn, user_id)
            _start_session(user_id)
            return jsonify({"user": _serialize_user(user_row), "csrf_token": session["csrf_token"]}), 201
        finally:
            conn.close()

    @app.post("/api/auth/logout")
    def auth_logout():
        session.pop("user_id", None)
        return jsonify({"ok": True})

    @app.patch("/api/preferences")
    @login_required
    def update_preferences():
        payload = request.get_json(silent=True) or {}
        user_id = session["user_id"]
        conn = _conn()
        try:
            user_row = _load_user(conn, user_id)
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
            return jsonify({"user": _serialize_user(_load_user(conn, user_id))})
        finally:
            conn.close()

    # ── Profile, institutions & course catalogue ────────────────────────

    @app.get("/api/institutions")
    def list_institutions():
        return jsonify({"institutions": [institution_payload(i) for i in INSTITUTIONS]})

    @app.patch("/api/profile")
    @login_required
    def update_profile():
        """Update student profile. Changing semester never touches course records."""
        payload = request.get_json(silent=True) or {}
        user_id = session["user_id"]
        conn = _conn()
        try:
            user_row = _load_user(conn, user_id)
            if not user_row:
                return jsonify({"error": "User not found."}), 404
            updates: dict[str, Any] = {}
            if "full_name" in payload:
                name = str(payload["full_name"] or "").strip()
                if not name or len(name) > 120:
                    return jsonify({"error": "Enter your full name."}), 400
                updates["full_name"] = name
            if "institution_id" in payload:
                inst = INSTITUTIONS_BY_ID.get(str(payload["institution_id"] or ""))
                if not inst:
                    return jsonify({"error": "Select an institution from the list."}), 400
                updates["institution_id"] = inst.id
                if inst.id == "other":
                    other_name = str(payload.get("institution_name") or "").strip()[:150]
                    if not other_name:
                        return jsonify({"error": "Enter your institution's name."}), 400
                    updates["institution_name"] = other_name
                else:
                    updates["institution_name"] = inst.name.split(" (")[0]
            if "roll_number" in payload:
                roll = str(payload["roll_number"] or "").strip()
                if len(roll) > 30 or (roll and not re.fullmatch(r"[A-Za-z0-9\-/]+", roll)):
                    return jsonify({"error": "Roll number can only contain letters, digits, - and /."}), 400
                updates["roll_number"] = roll
            if "program" in payload:
                updates["program"] = str(payload["program"] or "").strip()[:120]
            try:
                if "batch_year" in payload:
                    updates["batch_year"] = _parse_int(payload["batch_year"], "Admission year", 1990, 2100)
                if "current_semester" in payload:
                    updates["current_semester"] = _parse_int(
                        payload["current_semester"], "Current semester", 1, MAX_SEMESTER, allow_none=False
                    )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            if payload.get("complete_onboarding"):
                updates["onboarded"] = 1
            if updates:
                assignments = ", ".join(f"{col} = ?" for col in updates)
                conn.execute(
                    f"UPDATE users SET {assignments} WHERE id = ?",
                    (*updates.values(), user_id),
                )
                conn.commit()
            return jsonify({"user": _serialize_user(_load_user(conn, user_id))})
        finally:
            conn.close()

    @app.get("/api/catalog/suggestions")
    @login_required
    def catalog_suggestions():
        user_id = session["user_id"]
        conn = _conn()
        try:
            user = _load_user(conn, user_id)
            try:
                semester = _parse_int(
                    request.args.get("semester") or user.get("current_semester"),
                    "Semester", 1, MAX_SEMESTER, allow_none=False,
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            taken = {
                r["code"].upper()
                for r in conn.execute(
                    "SELECT code FROM courses WHERE user_id = ? AND semester_no = ?",
                    (user_id, semester),
                ).fetchall()
            }
        finally:
            conn.close()
        institution_id = user.get("institution_id") or ""
        inst = INSTITUTIONS_BY_ID.get(institution_id)
        if not inst or not inst.provider:
            return jsonify(
                {
                    "error": "Automatic course import is not available for your institution yet. Add courses manually.",
                    "manual_entry_required": True,
                }
            ), 404
        snapshot = catalog.get(institution_id)
        data = build_suggestions(snapshot, semester, taken)
        data["term_label"] = semester_term_label(semester, user.get("batch_year"))
        return jsonify(data)

    @app.post("/api/catalog/import")
    @login_required
    def catalog_import():
        """Add confirmed catalogue courses to a semester. Only server-side catalogue
        data is used; the client sends course codes, never names or metadata."""
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        codes = payload.get("codes")
        if not isinstance(codes, list) or not codes or len(codes) > 20:
            return jsonify({"error": "Select between 1 and 20 courses to add."}), 400
        conn = _conn()
        try:
            user = _load_user(conn, user_id)
            try:
                semester = _parse_int(
                    payload.get("semester") or user.get("current_semester"),
                    "Semester", 1, MAX_SEMESTER, allow_none=False,
                )
                target = float(payload.get("target_score") or 80.0)
            except (TypeError, ValueError) as exc:
                return jsonify({"error": str(exc)}), 400
            if not 0 < target <= 100:
                return jsonify({"error": "Target score must be between 1 and 100."}), 400
            institution_id = user.get("institution_id") or ""
            inst = INSTITUTIONS_BY_ID.get(institution_id)
            if not inst or not inst.provider:
                return jsonify({"error": "Automatic course import is not available for your institution."}), 400
            snapshot = catalog.get(institution_id)
            term_label = semester_term_label(semester, user.get("batch_year"))

            added, skipped, unknown = [], [], []
            for raw_code in codes:
                code = str(raw_code or "").strip().upper()
                course = snapshot.by_code.get(code)
                if not course:
                    unknown.append(code[:20])
                    continue
                if any(_code_exists(conn, user_id, c, semester) for c in course["codes"]):
                    skipped.append(course["code"])
                    continue
                conn.insert(
                    """
                    INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no,
                                         acronym, credits, catalog_source, catalog_synced_at)
                    VALUES (?, ?, ?, ?, ?, 100.0, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        course["code"],
                        course["name"],
                        term_label,
                        target,
                        semester,
                        course["acronym"],
                        course["credits"],
                        snapshot.source_name,
                        snapshot.fetched_at.isoformat(timespec="seconds"),
                    ),
                )
                added.append(course["code"])
            conn.commit()
            return jsonify({"added": added, "skipped_existing": skipped, "unknown": unknown, "semester": semester}), (
                201 if added else 200
            )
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
                item["is_suggestion"] = True
                item["disclaimer"] = TEMPLATE_DISCLAIMER
                templates.append(item)
            return jsonify({"templates": templates, "disclaimer": TEMPLATE_DISCLAIMER})
        finally:
            conn.close()

    @app.get("/api/dashboard")
    @login_required
    def get_dashboard():
        """Courses for one semester (default: the student's current semester).

        ?semester=<n> | none (courses without a semester) | all
        """
        user_id = session["user_id"]
        conn = _conn()
        try:
            user = _load_user(conn, user_id)
            requested = (request.args.get("semester") or "").strip().lower()
            semesters = _semester_overview(conn, user_id)
            if requested == "all":
                view: int | str | None = None
            elif requested == "none":
                view = "none"
            elif requested:
                try:
                    view = _parse_int(requested, "Semester", 1, MAX_SEMESTER, allow_none=False)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
            elif user.get("current_semester"):
                view = int(user["current_semester"])
            else:
                view = None

            raw_courses = fetch_user_courses_raw(conn, user_id, view)
            evaluated = [_evaluate(conn, raw) for raw in raw_courses]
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
                    "view": "all" if view is None else view,
                    "current_semester": user.get("current_semester"),
                    "semesters": semesters,
                    "benchmark": build_benchmark(evaluated),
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
            user = _load_user(conn, user_id)
            semester_no = _parse_int(
                payload.get("semester_no", user.get("current_semester")), "Semester", 1, MAX_SEMESTER
            )
            default_term = (
                semester_term_label(semester_no, user.get("batch_year")) if semester_no else "Monsoon 2026"
            )
            if template_slug:
                tpl_row = conn.execute(
                    "SELECT * FROM course_templates WHERE slug = ?", (template_slug,)
                ).fetchone()
                if not tpl_row:
                    return jsonify({"error": "Course template not found."}), 404
                code = (payload.get("code") or tpl_row["code"]).strip()
                name = (payload.get("name") or tpl_row["name"]).strip()
                target_score = float(payload.get("target_score") or tpl_row["target_score"])
                term = (payload.get("term") or default_term).strip()
                # Templates are suggestions: the student may submit edited
                # components; otherwise the template's own are used as-is.
                components_spec = payload.get("components") or json.loads(tpl_row["components_json"])
            else:
                code = (payload.get("code") or "").strip()
                name = (payload.get("name") or "").strip()
                term = (payload.get("term") or default_term).strip()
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
            if _code_exists(conn, user_id, code, semester_no):
                return jsonify({"error": f"{code} is already in semester {semester_no}."}), 409

            course_id = conn.insert(
                "INSERT INTO courses (user_id, code, name, term, target_score, total_scale, semester_no) VALUES (?, ?, ?, ?, ?, 100.0, ?)",
                (user_id, code, name, term, target_score, semester_no),
            )
            _insert_components(conn, course_id, components_spec, seed_pending=bool(template_slug))

            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, course_id)
            return jsonify({"course": _evaluate(conn, raw)}), 201
        except (TypeError, ValueError, KeyError) as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.post("/api/courses/<int:course_id>/components")
    @login_required
    def add_components(course_id: int):
        """Set up (or extend) the grading policy of an existing course, e.g. one
        imported from a course directory, using the existing rule types."""
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            raw = fetch_single_course_raw(conn, user_id, course_id)
            if not raw:
                return jsonify({"error": "Course not found."}), 404
            template_slug = (payload.get("template_slug") or "").strip()
            if template_slug:
                tpl_row = conn.execute(
                    "SELECT components_json FROM course_templates WHERE slug = ?", (template_slug,)
                ).fetchone()
                if not tpl_row:
                    return jsonify({"error": "Course template not found."}), 404
                components_spec = json.loads(tpl_row["components_json"])
            else:
                components_spec = payload.get("components") or []
            if not components_spec:
                return jsonify({"error": "Include at least one grading component."}), 400
            _insert_components(
                conn, course_id, components_spec,
                seed_pending=bool(template_slug), start_sort=len(raw[1]),
                existing_weight=sum(float(c["total_weight"]) for c, _ in raw[1]),
            )
            conn.commit()
            return jsonify({"course": _evaluate(conn, fetch_single_course_raw(conn, user_id, course_id))}), 201
        except (TypeError, ValueError, KeyError) as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    def _course_totals(conn, user_id: int, course_id: int) -> dict[str, Any] | None:
        raw = fetch_single_course_raw(conn, user_id, course_id)
        try:
            ev = evaluate_course(*raw)
        except ValueError:
            return None
        return {
            "earned_display": ev["earned_display"],
            "completed_weight": ev["completed_weight"],
            "configured_weight": ev["configured_weight"],
            "current_pace_pct": ev["current_pace_pct"],
        }

    @app.put("/api/courses/<int:course_id>/policy")
    @login_required
    def replace_policy(course_id: int):
        """Edit a course's grading policy in place.

        Body: {"components": [{"id"?: int, "name", "rule_type", "rule_param",
        "expected_count", "total_weight", "seed_pending"?: bool}, ...],
        "confirm_remove": [component ids whose recorded items may be deleted]}

        Components with an id are updated (their assessments and marks are
        kept); components without an id are added; components left out are
        removed, but only after explicit confirmation if they hold items.
        The engine then recalculates everything from the stored marks.
        """
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        conn = _conn()
        try:
            raw = fetch_single_course_raw(conn, user_id, course_id)
            if not raw:
                return jsonify({"error": "Course not found."}), 404
            existing = {comp["id"]: (comp, items) for comp, items in raw[1]}
            specs = _validate_policy(payload.get("components"))

            kept_ids: set[int] = set()
            for spec in specs:
                if spec.get("id") in (None, ""):
                    continue
                try:
                    comp_id = int(spec["id"])
                except (TypeError, ValueError):
                    return jsonify({"error": "Unknown component in this course."}), 400
                if comp_id not in existing or comp_id in kept_ids:
                    return jsonify({"error": "Unknown component in this course."}), 400
                kept_ids.add(comp_id)
                spec["id"] = comp_id
                item_count = len(existing[comp_id][1])
                if spec["expected_count"] < item_count:
                    return jsonify(
                        {
                            "error": (
                                f"{spec['name']} already has {item_count} items recorded. Set Total Items (N) "
                                f"to at least {item_count}, or delete items from the breakdown first."
                            )
                        }
                    ), 400

            confirmed = {int(x) for x in (payload.get("confirm_remove") or []) if str(x).isdigit()}
            removed = [cid for cid in existing if cid not in kept_ids]
            unconfirmed = [
                {
                    "id": cid,
                    "name": existing[cid][0]["name"],
                    "item_count": len(existing[cid][1]),
                    "graded_count": sum(1 for i in existing[cid][1] if i.get("status") == "graded"),
                }
                for cid in removed
                if existing[cid][1] and cid not in confirmed
            ]
            if unconfirmed:
                names = ", ".join(f"{u['name']} ({u['item_count']} items)" for u in unconfirmed)
                return jsonify(
                    {
                        "error": f"Removing {names} would delete their recorded items. Confirm to continue.",
                        "needs_confirmation": unconfirmed,
                    }
                ), 409

            before = _course_totals(conn, user_id, course_id)
            for cid in removed:
                conn.execute("DELETE FROM components WHERE id = ? AND course_id = ?", (cid, course_id))
            new_specs: list[dict[str, Any]] = []
            for sort_idx, spec in enumerate(specs, start=1):
                if spec.get("id") is None or spec.get("id") == "":
                    new_specs.append({**spec, "_sort": sort_idx})
                    continue
                conn.execute(
                    """
                    UPDATE components
                    SET name = ?, rule_type = ?, rule_param = ?, expected_count = ?, total_weight = ?, sort_order = ?
                    WHERE id = ? AND course_id = ?
                    """,
                    (
                        spec["name"], spec["rule_type"], spec["rule_param"], spec["expected_count"],
                        spec["total_weight"], sort_idx, spec["id"], course_id,
                    ),
                )
            for spec in new_specs:
                _insert_components(conn, course_id, [spec], seed_pending=False, start_sort=spec["_sort"] - 1)
            conn.commit()
            after = _course_totals(conn, user_id, course_id)
            return jsonify(
                {
                    "course": _evaluate(conn, fetch_single_course_raw(conn, user_id, course_id)),
                    "before": before,
                    "after": after,
                    "removed": len(removed),
                    "added": len(new_specs),
                    "updated": len(kept_ids),
                }
            )
        except (TypeError, ValueError, KeyError) as exc:
            conn.rollback()
            return jsonify({"error": str(exc)}), 400
        finally:
            conn.close()

    @app.get("/api/benchmark")
    @login_required
    def get_benchmark():
        """Historical Benchmark for one semester (default: current semester)."""
        user_id = session["user_id"]
        conn = _conn()
        try:
            user = _load_user(conn, user_id)
            requested = (request.args.get("semester") or "").strip().lower()
            if requested == "all":
                view: int | str | None = None
            elif requested == "none":
                view = "none"
            elif requested:
                try:
                    view = _parse_int(requested, "Semester", 1, MAX_SEMESTER, allow_none=False)
                except ValueError as exc:
                    return jsonify({"error": str(exc)}), 400
            else:
                view = user.get("current_semester")
            evaluated = [_evaluate(conn, raw) for raw in fetch_user_courses_raw(conn, user_id, view)]
            return jsonify({"view": "all" if view is None else view, "benchmark": build_benchmark(evaluated)})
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
            semester_no = (
                _parse_int(payload["semester_no"], "Semester", 1, MAX_SEMESTER)
                if "semester_no" in payload
                else course.get("semester_no")
            )
            if _code_exists(conn, user_id, code, semester_no, exclude_id=course_id):
                return jsonify({"error": f"{code} is already in semester {semester_no}."}), 409

            conn.execute(
                "UPDATE courses SET target_score = ?, name = ?, code = ?, semester_no = ? WHERE id = ? AND user_id = ?",
                (target_score, name, code, semester_no, course_id, user_id),
            )
            conn.commit()
            updated_raw = fetch_single_course_raw(conn, user_id, course_id)
            return jsonify({"course": _evaluate(conn, updated_raw)})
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

    @app.put("/api/courses/<int:course_id>/grade-distribution")
    @login_required
    def put_grade_distribution(course_id: int):
        """Save a past cohort's grade slabs for this course (private to the owner)."""
        user_id = session["user_id"]
        payload = request.get_json(silent=True) or {}
        cohort_label = str(payload.get("cohort_label") or "").strip()[:120]
        source_note = str(payload.get("source_note") or "").strip()[:300] or None
        if not cohort_label:
            return jsonify({"error": "Describe the cohort, for example 'CSE101 · Monsoon 2025'."}), 400
        try:
            bands = validate_bands(payload.get("bands"))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        conn = _conn()
        try:
            if not fetch_single_course_raw(conn, user_id, course_id):
                return jsonify({"error": "Course not found."}), 404
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            conn.execute("DELETE FROM grade_distributions WHERE course_id = ?", (course_id,))
            conn.execute(
                """
                INSERT INTO grade_distributions (course_id, cohort_label, source_note, bands_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (course_id, cohort_label, source_note, json.dumps(bands), now),
            )
            conn.commit()
            return jsonify({"course": _evaluate(conn, fetch_single_course_raw(conn, user_id, course_id))})
        finally:
            conn.close()

    @app.delete("/api/courses/<int:course_id>/grade-distribution")
    @login_required
    def delete_grade_distribution(course_id: int):
        user_id = session["user_id"]
        conn = _conn()
        try:
            if not fetch_single_course_raw(conn, user_id, course_id):
                return jsonify({"error": "Course not found."}), 404
            conn.execute("DELETE FROM grade_distributions WHERE course_id = ?", (course_id,))
            conn.commit()
            return jsonify({"course": _evaluate(conn, fetch_single_course_raw(conn, user_id, course_id))})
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
                SELECT comp.id, comp.course_id, comp.name, comp.expected_count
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

            item_count = conn.execute(
                "SELECT COUNT(*) AS n FROM assessments WHERE component_id = ?", (component_id,)
            ).fetchone()["n"]
            if item_count >= int(owner_row["expected_count"]):
                # More items than the policy's N would silently change how the
                # rule counts (e.g. drop more than K). Ask for a policy edit.
                return jsonify(
                    {
                        "error": (
                            f"{owner_row['name']} already has all {owner_row['expected_count']} items its policy expects. "
                            "Use Edit Policy to raise Total Items (N) first."
                        )
                    }
                ), 400

            max_sort = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS max_sort FROM assessments WHERE component_id = ?",
                (component_id,),
            ).fetchone()["max_sort"]

            conn.execute(
                """
                INSERT INTO assessments (component_id, title, score, maximum, status, due_label, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (component_id, title, score, maximum, status, due_label, max_sort + 1),
            )
            conn.commit()
            raw = fetch_single_course_raw(conn, user_id, owner_row["course_id"])
            return jsonify({"course": _evaluate(conn, raw)}), 201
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
            return jsonify({"course": _evaluate(conn, raw)})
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
            return jsonify({"course": _evaluate(conn, raw)})
        finally:
            conn.close()

    @app.post("/api/demo/reset")
    @login_required
    def reset_demo():
        """Restore synthetic demo accounts. Only available to a signed-in demo user."""
        if not app.config["DEMO_ACCOUNTS_ENABLED"]:
            return jsonify({"error": "Sample accounts are disabled on this server."}), 404
        conn = _conn()
        try:
            current = _load_user(conn, session["user_id"])
            if not current or not current["is_demo"]:
                return jsonify({"error": "Only sample accounts can be reset."}), 403
            conn.execute("DELETE FROM users WHERE is_demo = 1")
            conn.commit()
            _seed_demo_accounts(conn)
            aarav = conn.execute(
                "SELECT * FROM users WHERE email = 'aarav26042@iiitd.ac.in'"
            ).fetchone()
            _start_session(aarav["id"])
            return jsonify({"user": _serialize_user(aarav), "csrf_token": session["csrf_token"]})
        finally:
            conn.close()

    return app


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", 5050))
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=False)
