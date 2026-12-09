"""Tests for shared-database support, auth hardening, onboarding, course import,
semester management and historical grade comparison.

Course-directory tests use tests/fixtures/techtree_courses_sample.json: a small
subset of rows copied from the real TechTree Courses.json (plus one deliberately
malformed row and one duplicate row). No network access is needed.

Set SEMTRACK_TEST_DATABASE_URL=postgresql://... to run these tests against a
PostgreSQL database instead of SQLite (the public schema is reset per test).
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from app import create_app
from comparison import compare, validate_bands
from course_catalog import semester_term_label, split_codes, TechTreeProvider
from db import resolve_database

FIXTURE = Path(__file__).parent / "fixtures" / "techtree_courses_sample.json"
PG_URL = os.environ.get("SEMTRACK_TEST_DATABASE_URL")


class FakeFetcher:
    def __init__(self, body: bytes | None = None, fail: bool = False):
        self.body = body if body is not None else FIXTURE.read_bytes()
        self.fail = fail
        self.calls = 0

    def __call__(self, url, headers, timeout):
        self.calls += 1
        if self.fail:
            raise OSError("network down")
        return 200, self.body, {"last-modified": "Fri, 04 Dec 2026 06:31:09 GMT", "etag": '"abc"'}


def _reset_postgres(url: str) -> None:
    import psycopg

    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")


@pytest.fixture()
def make_app(tmp_path: Path):
    def factory(fetcher: FakeFetcher | None = None, **config):
        cfg = {"TESTING": True, "CATALOG_FETCHER": fetcher or FakeFetcher(), **config}
        if PG_URL:
            _reset_postgres(PG_URL)
            return create_app(database_url=PG_URL, config=cfg)
        return create_app(db_path=tmp_path / "platform.db", config=cfg)

    return factory


def _client(app):
    client = app.test_client()
    token = client.get("/api/auth/me").get_json()["csrf_token"]
    client.environ_base["HTTP_X_CSRF_TOKEN"] = token
    return client


def _register(client, email="student@example.com", password="correct-horse"):
    return client.post(
        "/api/auth/register",
        json={"full_name": "Test Student", "email": email, "password": password, "accept_terms": True},
    )


def _onboard(client, semester=1, batch=2025, institution="iiitd"):
    return client.patch(
        "/api/profile",
        json={
            "institution_id": institution,
            "institution_name": "Example College" if institution == "other" else None,
            "roll_number": "2025001",
            "batch_year": batch,
            "current_semester": semester,
            "complete_onboarding": True,
        },
    )


# ── Database configuration ───────────────────────────────────────────────


def test_resolve_database_urls():
    assert resolve_database(None).dialect == "sqlite"
    assert resolve_database("sqlite:///data/x.db").target == "data/x.db"
    pg = resolve_database("postgres://u:secret@db.example.com:5432/semtrack")
    assert pg.dialect == "postgres" and pg.target.startswith("postgresql://")
    assert "secret" not in pg.describe()
    with pytest.raises(ValueError):
        resolve_database("mysql://nope")


def test_production_requires_secret_and_shared_database(monkeypatch):
    monkeypatch.setenv("SEMTRACK_ENV", "production")
    monkeypatch.delenv("SEMTRACK_SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="SEMTRACK_SECRET_KEY"):
        create_app()
    monkeypatch.setenv("SEMTRACK_SECRET_KEY", "x" * 40)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_app()


def test_legacy_sqlite_database_is_migrated_without_data_loss(tmp_path: Path):
    """A prototype-era database (no profile/semester columns) keeps every row."""
    legacy = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy)
    conn.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL, roll_number TEXT NOT NULL, program TEXT NOT NULL DEFAULT 'x',
            password_hash TEXT NOT NULL, share_anonymous_templates INTEGER NOT NULL DEFAULT 0,
            allow_advisor_preview INTEGER NOT NULL DEFAULT 0, is_demo INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE courses (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            code TEXT NOT NULL, name TEXT NOT NULL, term TEXT NOT NULL DEFAULT 'Monsoon 2026',
            target_score REAL NOT NULL DEFAULT 80.0, total_scale REAL NOT NULL DEFAULT 100.0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        """
    )
    from werkzeug.security import generate_password_hash

    conn.execute(
        "INSERT INTO users (email, full_name, roll_number, program, password_hash) VALUES (?,?,?,?,?)",
        ("old@example.com", "Old User", "123", "B.Tech", generate_password_hash("old-password")),
    )
    conn.execute("INSERT INTO courses (user_id, code, name) VALUES (1, 'CSE101', 'IP')")
    conn.commit()
    conn.close()

    app = create_app(db_path=legacy, config={"TESTING": True})
    client = _client(app)
    login = client.post("/api/auth/login", json={"email": "old@example.com", "password": "old-password"})
    assert login.status_code == 200
    assert login.get_json()["user"]["onboarded"] is True  # existing users skip onboarding
    dash = client.get("/api/dashboard").get_json()
    assert [c["code"] for c in dash["courses"]] == ["CSE101"]
    assert dash["semesters"] == [{"semester_no": None, "course_count": 1, "term": "Monsoon 2026"}]
    # Re-running migrations is a no-op.
    create_app(db_path=legacy, config={"TESTING": True})
    assert sqlite3.connect(legacy).execute("SELECT COUNT(*) FROM courses").fetchone()[0] == 1


def test_migrate_local_sqlite_into_shared_database(tmp_path: Path, make_app):
    from db import DatabaseConfig
    from migrate_data import copy_accounts

    # A local database with one real account (plus seeded demo accounts).
    local_path = tmp_path / "local.db"
    local_app = create_app(db_path=local_path, config={"TESTING": True})
    local = _client(local_app)
    _register(local, email="moving@example.com")
    _onboard(local)
    local.post("/api/courses", json={"code": "CSE101", "name": "IP", "components": [{"name": "Endsem", "total_weight": 100}]})

    shared_app = make_app(DEMO_ACCOUNTS_ENABLED=False)
    target = shared_app.config["DB_CONFIG"]
    source = DatabaseConfig("sqlite", str(local_path))

    dry = copy_accounts(source, target, apply=False, include_demo=False)
    assert dry["copied"] == ["moving@example.com"] and len(dry["skipped_demo"]) == 2
    report = copy_accounts(source, target, apply=True, include_demo=False)
    assert report["courses"] == 1
    # Running it again never duplicates or overwrites.
    again = copy_accounts(source, target, apply=True, include_demo=False)
    assert again["copied"] == [] and again["skipped_existing"] == ["moving@example.com"]

    device = _client(shared_app)
    assert device.post("/api/auth/login", json={"email": "moving@example.com", "password": "correct-horse"}).status_code == 200
    assert [c["code"] for c in device.get("/api/dashboard").get_json()["courses"]] == ["CSE101"]


# ── Auth, CSRF, rate limiting, isolation ─────────────────────────────────


def test_csrf_token_required_for_mutations(make_app):
    app = make_app()
    client = app.test_client()
    resp = client.post("/api/auth/register", json={"full_name": "A", "email": "a@b.co", "password": "x" * 10})
    assert resp.status_code == 403
    client.get("/api/auth/me")  # issues a token, but the header is still missing
    assert client.post("/api/auth/logout").status_code == 403


def test_register_validation_and_password_hashing(make_app):
    app = make_app()
    client = _client(app)
    assert _register(client, password="short").status_code == 400
    assert _register(client, email="not-an-email").status_code == 400
    resp = _register(client)
    assert resp.status_code == 201
    user = resp.get_json()["user"]
    assert user["onboarded"] is False and user["roll_number"] == ""
    assert _register(client).status_code == 409


def test_same_account_on_two_devices_sees_same_records(make_app):
    """Two independent clients (devices) against one database see one account."""
    app = make_app()
    laptop = _client(app)
    _register(laptop, email="riya@example.com")
    _onboard(laptop, semester=1)
    created = laptop.post(
        "/api/courses",
        json={"code": "CSE101", "name": "IP", "components": [{"name": "Endsem", "rule_type": "all_weighted", "total_weight": 100}]},
    )
    assert created.status_code == 201

    phone = _client(app)
    assert phone.get("/api/dashboard").status_code == 401
    login = phone.post("/api/auth/login", json={"email": "RIYA@example.com", "password": "correct-horse"})
    assert login.status_code == 200
    assert [c["code"] for c in phone.get("/api/dashboard").get_json()["courses"]] == ["CSE101"]


def test_users_cannot_touch_each_others_records(make_app):
    app = make_app()
    alice = _client(app)
    _register(alice, email="alice@example.com")
    _onboard(alice)
    course = alice.post(
        "/api/courses",
        json={"code": "MTH100", "name": "LA", "components": [{"name": "Quizzes", "rule_type": "best_n", "rule_param": 1, "expected_count": 2, "total_weight": 100}]},
    ).get_json()["course"]
    comp_id = course["components"][0]["id"]
    item = alice.post(f"/api/components/{comp_id}/assessments", json={"title": "Q1", "score": 5, "maximum": 10}).get_json()
    assessment_id = item["course"]["components"][0]["evaluations"][0]["id"]

    bob = _client(app)
    _register(bob, email="bob@example.com")
    cid = course["id"]
    assert bob.patch(f"/api/courses/{cid}", json={"target_score": 99}).status_code == 404
    assert bob.delete(f"/api/courses/{cid}").status_code == 404
    assert bob.post(f"/api/courses/{cid}/simulate", json={}).status_code == 404
    assert bob.post(f"/api/courses/{cid}/components", json={"components": [{"name": "X", "total_weight": 5}]}).status_code == 404
    assert bob.put(f"/api/courses/{cid}/grade-distribution", json={"cohort_label": "x", "bands": [{"grade": "A", "min_score": 80}, {"grade": "B", "min_score": 60}]}).status_code == 404
    assert bob.post(f"/api/components/{comp_id}/assessments", json={"title": "Q", "score": 1, "maximum": 10}).status_code == 404
    assert bob.patch(f"/api/assessments/{assessment_id}", json={"score": 10}).status_code == 404
    assert bob.delete(f"/api/assessments/{assessment_id}").status_code == 404
    assert bob.get("/api/dashboard?semester=all").get_json()["courses"] == []


def test_login_rate_limited(make_app):
    app = make_app()
    client = _client(app)
    _register(client, email="rl@example.com")
    codes = [
        client.post("/api/auth/login", json={"email": "rl@example.com", "password": "wrong-password"}).status_code
        for _ in range(9)
    ]
    assert codes[:8] == [401] * 8 and codes[8] == 429


def test_demo_accounts_disabled_and_reset_restricted(make_app):
    app = make_app(DEMO_ACCOUNTS_ENABLED=False)
    client = _client(app)
    assert client.get("/api/auth/me").get_json()["demo_accounts"] == []
    assert client.post("/api/auth/demo", json={}).status_code == 404

    app2 = make_app()
    other = _client(app2)
    _register(other, email="real@example.com")
    assert other.post("/api/demo/reset").status_code == 403


def test_demo_dashboard_precision_on_configured_database(make_app):
    """The worked HCI example must give identical numbers on SQLite and PostgreSQL."""
    app = make_app()
    client = _client(app)
    assert client.post("/api/auth/demo", json={"email": "aarav26042@iiitd.ac.in"}).status_code == 200
    hci = next(c for c in client.get("/api/dashboard").get_json()["courses"] if c["name"] == "HCI")
    assert hci["earned_display"] == 26.12
    assert hci["target_plan"]["needed_points"] == 53.88
    assert hci["semester_no"] == 1


def test_roll_number_not_exposed_in_public_demo_list(make_app):
    app = make_app()
    client = _client(app)
    demos = client.get("/api/auth/me").get_json()["demo_accounts"]
    assert demos and all("roll_number" not in d for d in demos)


# ── Course directory (TechTree) ──────────────────────────────────────────


def test_techtree_parser_normalises_real_rows():
    courses, skipped = TechTreeProvider().parse(FIXTURE.read_bytes())
    by_code = {c["code"]: c for c in courses}
    assert skipped == 2  # malformed row + duplicate row
    assert by_code["CSE101"]["name"] == "Introduction to Programming"
    assert by_code["CSE101"]["terms"] == ["Monsoon"] and by_code["CSE101"]["level"] == 1
    assert by_code["BIO213"]["prerequisites"] == "MTH100" and by_code["BIO213"]["credits"] == 4
    cross = by_code["CSE340"]
    assert cross["codes"] == ["CSE340", "CSE540", "ECE350"] and cross["level"] == 3
    assert by_code["CSE531"]["terms"] == ["Monsoon", "Winter"]
    assert split_codes(" CSE342/CSE542/ECE356 ") == ["CSE342", "CSE542", "ECE356"]


def test_semester_term_mapping():
    assert semester_term_label(1, 2025) == "Monsoon 2025"
    assert semester_term_label(2, 2025) == "Winter 2026"
    assert semester_term_label(3, 2025) == "Monsoon 2026"
    assert semester_term_label(4, None) == "Winter"


def test_onboarding_suggestions_and_confirmed_import(make_app):
    fetcher = FakeFetcher()
    app = make_app(fetcher)
    client = _client(app)
    _register(client)
    assert _onboard(client, semester=1, batch=2025).status_code == 200

    sugg = client.get("/api/catalog/suggestions").get_json()
    assert sugg["term"] == "Monsoon" and sugg["term_label"] == "Monsoon 2025"
    codes = [c["code"] for c in sugg["courses"]]
    assert "CSE101" in codes and "CSE102" not in codes  # CSE102 is a Winter offering
    level_matches = {c["code"] for c in sugg["courses"] if c["level_match"]}
    assert level_matches == {"CSE101", "ECE111", "MTH100"}
    assert sugg["source"]["source_url"] == "https://techtree.iiitd.edu.in/"
    # Nothing was added automatically.
    assert client.get("/api/dashboard").get_json()["courses"] == []

    imp = client.post("/api/catalog/import", json={"codes": ["CSE101", "MTH100", "FAKE999"]})
    assert imp.status_code == 201
    body = imp.get_json()
    assert body["added"] == ["CSE101", "MTH100"] and body["unknown"] == ["FAKE999"]

    # Repeating the import does not duplicate courses.
    again = client.post("/api/catalog/import", json={"codes": ["CSE101"]}).get_json()
    assert again["added"] == [] and again["skipped_existing"] == ["CSE101"]

    dash = client.get("/api/dashboard").get_json()
    ip = next(c for c in dash["courses"] if c["code"] == "CSE101")
    assert ip["name"] == "Introduction to Programming"
    assert ip["term"] == "Monsoon 2025" and ip["semester_no"] == 1 and ip["credits"] == 4
    # No assessment structure was invented.
    assert ip["components"] == [] and ip["earned_display"] == 0
    # Catalogue cached: one network fetch for all of the above.
    assert fetcher.calls == 1

    # Student configures grading with the existing rule types.
    setup = client.post(
        f"/api/courses/{ip['id']}/components",
        json={"components": [
            {"name": "Quizzes", "rule_type": "best_n", "rule_param": 2, "expected_count": 3, "total_weight": 30},
            {"name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 70},
        ]},
    )
    assert setup.status_code == 201
    assert setup.get_json()["course"]["configured_weight"] == 100


def test_other_institution_requires_manual_entry(make_app):
    app = make_app()
    client = _client(app)
    _register(client)
    assert _onboard(client, institution="other").status_code == 200
    resp = client.get("/api/catalog/suggestions")
    assert resp.status_code == 404 and resp.get_json()["manual_entry_required"] is True


def test_catalog_unavailable_without_cache_and_stale_cache_fallback(make_app):
    failing = FakeFetcher(fail=True)
    app = make_app(failing)
    client = _client(app)
    _register(client)
    _onboard(client)
    resp = client.get("/api/catalog/suggestions")
    assert resp.status_code == 503 and resp.get_json()["manual_entry_required"] is True

    # Populate the cache, then fail: cached data is served and marked stale.
    failing.fail = False
    service = app.extensions["semtrack_catalog"]
    service.get("iiitd", force_refresh=True)
    failing.fail = True
    snapshot = service.get("iiitd", force_refresh=True)
    assert snapshot.stale is True and "Showing the copy saved" in snapshot.warning


def test_catalog_rejects_malformed_source(make_app):
    app = make_app(FakeFetcher(body=b"<html>not json</html>"))
    client = _client(app)
    _register(client)
    _onboard(client)
    resp = client.get("/api/catalog/suggestions")
    assert resp.status_code == 503 and "not valid JSON" in resp.get_json()["error"]


# ── Semester management ──────────────────────────────────────────────────


def test_changing_semester_preserves_previous_records(make_app):
    app = make_app()
    client = _client(app)
    _register(client)
    _onboard(client, semester=1, batch=2025)
    client.post("/api/catalog/import", json={"codes": ["CSE101", "MTH100"]})
    sem1 = client.get("/api/dashboard").get_json()["courses"]
    ip = next(c for c in sem1 if c["code"] == "CSE101")
    client.post(f"/api/courses/{ip['id']}/components", json={"components": [{"name": "Endsem", "total_weight": 100}]})
    comp_id = client.get("/api/dashboard").get_json()["courses"][0]["components"][0]["id"]
    client.post(f"/api/components/{comp_id}/assessments", json={"title": "Endsem", "score": 88, "maximum": 100})

    # Move on to semester 2.
    assert client.patch("/api/profile", json={"current_semester": 2}).get_json()["user"]["current_semester"] == 2
    sugg = client.get("/api/catalog/suggestions").get_json()
    assert sugg["term_label"] == "Winter 2026" and "CSE102" in [c["code"] for c in sugg["courses"]]
    client.post("/api/catalog/import", json={"codes": ["CSE102"]})

    current = client.get("/api/dashboard").get_json()
    assert current["view"] == 2 and [c["code"] for c in current["courses"]] == ["CSE102"]
    assert {s["semester_no"] for s in current["semesters"]} == {1, 2}

    previous = client.get("/api/dashboard?semester=1").get_json()["courses"]
    prev_ip = next(c for c in previous if c["code"] == "CSE101")
    assert prev_ip["earned_display"] == 88.0  # marks intact
    assert len(client.get("/api/dashboard?semester=all").get_json()["courses"]) == 3

    # Same course can be imported again in another semester (e.g. a repeat), but
    # not twice in the same semester.
    assert client.post("/api/catalog/import", json={"codes": ["CSE102"]}).get_json()["skipped_existing"] == ["CSE102"]


def test_manual_course_duplicate_in_same_semester_rejected(make_app):
    app = make_app()
    client = _client(app)
    _register(client)
    _onboard(client)
    spec = {"code": "CSE101", "name": "IP", "components": [{"name": "Endsem", "total_weight": 100}]}
    assert client.post("/api/courses", json=spec).status_code == 201
    assert client.post("/api/courses", json=spec).status_code == 409
    assert client.post("/api/courses", json={**spec, "semester_no": 3}).status_code == 201


# ── Historical grade comparison ──────────────────────────────────────────


BANDS = [
    {"grade": "A", "min_score": 80, "count": 20},
    {"grade": "B", "min_score": 65, "count": 50},
    {"grade": "C", "min_score": 50, "count": 20},
    {"grade": "D", "min_score": 40, "count": 10},
]


def test_percentile_range_from_slab_counts():
    bands = validate_bands(BANDS)
    res = compare(bands, 70.0)
    assert res["grade"] == "B" and res["sample_size"] == 100
    assert (res["percentile_low"], res["percentile_high"]) == (30.0, 80.0)
    assert compare(bands, 95)["percentile_high"] == 100.0
    below = compare(bands, 10)
    assert below["below_lowest_cutoff"] is True and below["percentile_high"] == 0.0


def test_cutoffs_only_give_grade_band_not_percentile():
    bands = validate_bands([{"grade": "A", "min_score": 80}, {"grade": "B", "min_score": 60}])
    res = compare(bands, 85)
    assert res["grade"] == "A" and res["method"] == "cutoffs_only"
    assert res["percentile_low"] is None and res["sample_size"] is None


def test_band_validation():
    with pytest.raises(ValueError, match="every grade"):
        validate_bands([{"grade": "A", "min_score": 80, "count": 3}, {"grade": "B", "min_score": 60}])
    with pytest.raises(ValueError, match="same minimum"):
        validate_bands([{"grade": "A", "min_score": 80}, {"grade": "B", "min_score": 80}])
    with pytest.raises(ValueError, match="between 0 and 100"):
        validate_bands([{"grade": "A", "min_score": 180}, {"grade": "B", "min_score": 80}])


def test_comparison_attached_to_course(make_app):
    app = make_app()
    client = _client(app)
    _register(client)
    _onboard(client)
    course = client.post(
        "/api/courses",
        json={"code": "CSE101", "name": "IP", "components": [
            {"name": "Midsem", "total_weight": 40}, {"name": "Endsem", "total_weight": 60}]},
    ).get_json()["course"]
    assert course["comparison"] is None
    mid = course["components"][0]["id"]
    client.post(f"/api/components/{mid}/assessments", json={"title": "Midsem", "score": 35, "maximum": 50})

    saved = client.put(
        f"/api/courses/{course['id']}/grade-distribution",
        json={"cohort_label": "CSE101 · Monsoon 2025", "source_note": "Instructor's grade sheet", "bands": BANDS},
    )
    assert saved.status_code == 200
    comp = saved.get_json()["course"]["comparison"]
    assert comp["basis"] == "projected" and comp["score_pct"] == 70.0
    assert comp["result"]["grade"] == "B" and comp["result"]["percentile_low"] == 30.0

    # Grading engine output is unchanged by the comparison.
    assert saved.get_json()["course"]["earned_display"] == 28.0
    cleared = client.delete(f"/api/courses/{course['id']}/grade-distribution").get_json()["course"]
    assert cleared["comparison"] is None
