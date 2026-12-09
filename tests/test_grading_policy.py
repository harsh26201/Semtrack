"""Second-pass tests: Terms & Conditions, student-controlled grading policies,
strict best-N / drop-lowest validation, runtime structure checks, the
Historical Benchmark and the related access checks.

Uses the same app factory as test_platform.py, so setting
SEMTRACK_TEST_DATABASE_URL runs these against PostgreSQL too.
"""

from __future__ import annotations

import pytest

from db import get_connection
from rules_engine import evaluate_component, validate_component_config
from test_platform import BANDS, FakeFetcher, _client, _onboard, _register, make_app  # noqa: F401


def _course(client, components, code="CSE201", name="Course"):
    resp = client.post("/api/courses", json={"code": code, "name": name, "components": components})
    return resp


def _add(client, comp_id, title, score, maximum=10):
    return client.post(
        f"/api/components/{comp_id}/assessments",
        json={"title": title, "score": score, "maximum": maximum, "status": "graded"},
    )


def _item(score, maximum=10, status="graded", title="Item"):
    return {"title": title, "score": score, "maximum": maximum, "status": status}


# ── Terms & Conditions ───────────────────────────────────────────────────


def test_registration_requires_terms_acceptance(make_app):
    client = _client(make_app())
    base = {"full_name": "T Student", "email": "terms@example.com", "password": "long-enough-pw"}

    missing = client.post("/api/auth/register", json=base)
    assert missing.status_code == 400 and "Terms" in missing.get_json()["error"]
    assert client.post("/api/auth/register", json={**base, "accept_terms": False}).status_code == 400
    # Only an explicit boolean true counts as acceptance.
    assert client.post("/api/auth/register", json={**base, "accept_terms": "yes"}).status_code == 400
    assert client.get("/api/dashboard").status_code == 401  # no account or session was created

    ok = client.post("/api/auth/register", json={**base, "accept_terms": True})
    assert ok.status_code == 201
    user = ok.get_json()["user"]
    assert user["terms_accepted_at"] and user["terms_version"]


# ── Templates and imports never force grading weights ────────────────────


def test_template_weights_are_editable_before_creation(make_app):
    client = _client(make_app())
    _register(client)
    _onboard(client)

    tpls = client.get("/api/templates").get_json()
    assert "not an official grading policy" in tpls["disclaimer"]
    assert all(t["is_suggestion"] for t in tpls["templates"])

    edited = [
        {"name": "Labs", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 6, "total_weight": 30},
        {"name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 70},
    ]
    resp = client.post("/api/courses", json={"template_slug": "iiitd-ip", "components": edited})
    assert resp.status_code == 201
    comps = resp.get_json()["course"]["components"]
    assert [(c["name"], c["rule_type"], c["rule_param"], c["expected_count"], c["total_weight"]) for c in comps] == [
        ("Labs", "drop_lowest", 1, 6, 30.0),
        ("Endsem", "all_weighted", 0, 1, 70.0),
    ]

    # Without edits the template is used as a starting point and stays editable later.
    plain = client.post("/api/courses", json={"template_slug": "iiitd-la", "semester_no": 2})
    assert plain.status_code == 201
    policy = plain.get_json()["course"]["policy"]
    assert [p["name"] for p in policy] == ["Quizzes", "Midsem Exam", "Endsem Exam"]


def test_import_adds_course_information_without_grading_weights(make_app):
    client = _client(make_app(FakeFetcher()))
    _register(client)
    _onboard(client)
    imp = client.post("/api/catalog/import", json={"codes": ["CSE101"]})
    assert imp.status_code == 201
    course = client.get("/api/dashboard").get_json()["courses"][0]
    assert course["credits"] == 4 and course["catalog_source"]
    assert course["components"] == [] and course["policy"] == [] and course["configured_weight"] == 0

    # The student then supplies their own structure through the policy editor.
    setup = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [
            {"name": "Projects", "rule_type": "all_weighted", "expected_count": 2, "total_weight": 40, "seed_pending": True},
            {"name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 60},
        ]},
    )
    assert setup.status_code == 200
    after = setup.get_json()["course"]
    assert after["configured_weight"] == 100
    assert [len(c["evaluations"]) for c in after["components"]] == [2, 0]  # placeholders only where asked


# ── Editing a policy after marks exist ───────────────────────────────────


def test_edit_policy_keeps_marks_and_recalculates(make_app):
    client = _client(make_app())
    _register(client)
    _onboard(client)
    course = _course(client, [
        {"name": "Quizzes", "rule_type": "best_n", "rule_param": 2, "expected_count": 3, "total_weight": 30},
        {"name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 70},
    ]).get_json()["course"]
    quiz_id, end_id = course["components"][0]["id"], course["components"][1]["id"]
    for title, score in (("Q1", 8), ("Q2", 6), ("Q3", 10)):
        assert _add(client, quiz_id, title, score).status_code == 201
    before = client.get("/api/dashboard").get_json()["courses"][0]
    assert before["earned_display"] == 27.0 and before["completed_weight"] == 30.0  # 15 + 12
    item_ids = [e["id"] for e in before["components"][0]["evaluations"]]

    resp = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [
            {"id": quiz_id, "name": "Quiz", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 3, "total_weight": 40},
            {"id": end_id, "name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 60},
        ]},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["before"]["earned_display"] == 27.0
    assert body["after"] == {"earned_display": 36.0, "completed_weight": 40.0, "configured_weight": 100.0, "current_pace_pct": 90.0}
    quiz = body["course"]["components"][0]
    assert quiz["name"] == "Quiz" and quiz["rule_summary"].startswith("Drop lowest 1 of 3")
    assert [e["id"] for e in quiz["evaluations"]] == item_ids  # same records
    assert [e["score"] for e in quiz["evaluations"]] == [8.0, 6.0, 10.0]  # marks untouched
    assert [e["decision"] for e in quiz["evaluations"]] == ["KEEP", "DROP", "KEEP"]

    # N can't go below the items already recorded.
    low = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [{"id": quiz_id, "name": "Quiz", "rule_type": "best_n", "rule_param": 1, "expected_count": 2, "total_weight": 40}]},
    )
    assert low.status_code == 400 and "already has 3 items" in low.get_json()["error"]

    # Weights over 100 are rejected; nothing changes.
    over = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [
            {"id": quiz_id, "name": "Quiz", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 3, "total_weight": 50},
            {"id": end_id, "name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 60},
        ]},
    )
    assert over.status_code == 400

    # Removing a component that holds marks needs explicit confirmation.
    keep_end_only = {"components": [{"id": end_id, "name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 60}]}
    blocked = client.put(f"/api/courses/{course['id']}/policy", json=keep_end_only)
    assert blocked.status_code == 409
    assert blocked.get_json()["needs_confirmation"][0]["item_count"] == 3
    assert len(client.get("/api/dashboard").get_json()["courses"][0]["components"]) == 2

    # Adding a component and removing an empty one needs no confirmation.
    added = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [
            {"id": quiz_id, "name": "Quiz", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 3, "total_weight": 40},
            {"name": "Project", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 60},
        ]},
    )
    assert added.status_code == 200
    assert [c["name"] for c in added.get_json()["course"]["components"]] == ["Quiz", "Project"]
    assert added.get_json()["after"]["earned_display"] == 36.0

    confirmed = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [{"name": "Endsem", "rule_type": "all_weighted", "expected_count": 1, "total_weight": 100}],
              "confirm_remove": [quiz_id]},
    )
    assert confirmed.status_code == 200
    assert confirmed.get_json()["course"]["earned_display"] == 0


def test_adding_items_beyond_expected_count_is_rejected(make_app):
    client = _client(make_app())
    _register(client)
    course = _course(client, [{"name": "Labs", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 2, "total_weight": 100}]).get_json()["course"]
    comp_id = course["components"][0]["id"]
    assert _add(client, comp_id, "L1", 5).status_code == 201
    assert _add(client, comp_id, "L2", 7).status_code == 201
    third = _add(client, comp_id, "L3", 9)
    assert third.status_code == 400 and "Total Items (N)" in third.get_json()["error"]


# ── Strict N-K and best-N validation ─────────────────────────────────────


@pytest.mark.parametrize(
    "rule_type,k,n,ok",
    [
        ("drop_lowest", 0, 1, True),
        ("drop_lowest", 1, 5, True),
        ("drop_lowest", 4, 5, True),
        ("drop_lowest", 5, 5, False),  # nothing left to count
        ("drop_lowest", 6, 5, False),
        ("drop_lowest", -1, 5, False),
        ("drop_lowest", 0, 0, False),
        ("best_n", 1, 1, True),
        ("best_n", 3, 4, True),
        ("best_n", 4, 4, True),
        ("best_n", 0, 4, False),
        ("best_n", 5, 4, False),
        ("best_n", 2.5, 4, False),
        ("all_weighted", 0, 3, True),
        ("all_weighted", 0, 0, False),
    ],
)
def test_rule_configuration_validation(make_app, rule_type, k, n, ok):
    comp = {"name": "C", "rule_type": rule_type, "rule_param": k, "expected_count": n, "total_weight": 20}
    # Engine level
    if ok:
        validate_component_config(rule_type, k, n, 20)
        evaluate_component(comp, [])
    else:
        with pytest.raises(ValueError):
            validate_component_config(rule_type, k, n, 20)
        with pytest.raises(ValueError):
            evaluate_component(comp, [])
    # API level
    client = _client(make_app())
    _register(client)
    resp = _course(client, [comp])
    assert resp.status_code == (201 if ok else 400)


def test_invalid_stored_policy_is_flagged_not_crashing(make_app):
    app = make_app()
    client = _client(app)
    _register(client)
    course = _course(client, [{"name": "Quizzes", "rule_type": "best_n", "rule_param": 2, "expected_count": 3, "total_weight": 100}]).get_json()["course"]
    # Simulate a row saved before validation was strict.
    conn = get_connection(app.config["DB_CONFIG"])
    conn.execute("UPDATE components SET rule_param = 5 WHERE course_id = ?", (course["id"],))
    conn.commit()
    conn.close()
    dash = client.get("/api/dashboard")
    assert dash.status_code == 200
    broken = dash.get_json()["courses"][0]
    assert "Keep Best (K)" in broken["policy_error"] and broken["components"] == []
    assert broken["policy"][0]["rule_param"] == 5
    fixed = client.put(
        f"/api/courses/{course['id']}/policy",
        json={"components": [{**broken["policy"][0], "rule_param": 2}]},
    )
    assert fixed.status_code == 200 and fixed.get_json()["course"]["policy_error"] is None


# ── Runtime: fewer items than the policy needs ───────────────────────────


def test_best_n_with_too_few_items_counts_only_real_items():
    comp = {"name": "Quizzes", "rule_type": "best_n", "rule_param": 3, "expected_count": 4, "total_weight": 15}
    res = evaluate_component(comp, [_item(5, 5), _item(4, 5)])
    assert res["structure_status"] == "short"
    assert res["structure_message"] == "Needs at least 3 items; currently 2 added."
    assert res["earned_display"] == 9.0  # 5 + 4 (each kept slot worth 5)
    assert res["completed_weight"] == 10.0 and res["remaining_weight"] == 5.0
    assert [e["decision"] for e in res["evaluations"]] == ["KEEP", "KEEP"]
    assert res["pending_count"] == 2  # two items not created yet


def test_drop_lowest_with_too_few_items_does_not_drop_or_fill_missing():
    comp = {"name": "Labs", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 5, "total_weight": 20}
    res = evaluate_component(comp, [_item(10), _item(2), _item(6)])
    assert res["structure_status"] == "short"
    assert res["structure_message"] == "Needs at least 4 items; currently 3 added."
    # No item is dropped until more than N-K are graded; missing items are not completed.
    assert [e["decision"] for e in res["evaluations"]] == ["KEEP", "KEEP", "KEEP"]
    assert res["completed_weight"] == 15.0 and res["remaining_weight"] == 5.0
    assert res["earned_display"] == 9.0  # 5 + 1 + 3


def test_drop_lowest_full_and_partial_structures():
    comp = {"name": "Labs", "rule_type": "drop_lowest", "rule_param": 1, "expected_count": 5, "total_weight": 20}
    full = evaluate_component(comp, [_item(10), _item(2), _item(6), _item(8), _item(4)])
    assert full["structure_status"] == "ok"
    assert [e["decision"] for e in full["evaluations"]] == ["KEEP", "DROP", "KEEP", "KEEP", "KEEP"]
    assert full["completed_weight"] == 20.0 and full["remaining_weight"] == 0.0
    assert full["earned_display"] == 14.0  # (10+6+8+4)/10 * 5

    partial = evaluate_component(comp, [_item(10), _item(2), _item(6), _item(8)])
    assert partial["structure_status"] == "partial"
    assert partial["structure_message"] == "4 of 5 expected items added."


def test_all_weighted_missing_items_stay_remaining():
    comp = {"name": "Assignments", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 2, "total_weight": 25}
    res = evaluate_component(comp, [_item(8)])
    assert res["structure_status"] == "short"
    assert res["completed_weight"] == 12.5 and res["remaining_weight"] == 12.5
    assert res["earned_display"] == 10.0


def test_more_items_than_expected_is_flagged():
    comp = {"name": "Quizzes", "rule_type": "best_n", "rule_param": 1, "expected_count": 2, "total_weight": 10}
    res = evaluate_component(comp, [_item(5), _item(9), _item(7)])
    assert res["structure_status"] == "over"
    assert [e["decision"] for e in res["evaluations"]] == ["DROP", "KEEP", "DROP"]


# ── Historical Benchmark ─────────────────────────────────────────────────


def test_benchmark_empty_then_from_entered_slabs(make_app):
    client = _client(make_app())
    _register(client)
    _onboard(client)
    course = _course(client, [
        {"name": "Midsem", "total_weight": 40}, {"name": "Endsem", "total_weight": 60}], code="CSE101").get_json()["course"]

    empty = client.get("/api/benchmark").get_json()["benchmark"]
    assert empty["rows"] == [] and empty["without_data"] == ["CSE101"]
    assert empty["contains_synthetic"] is False and empty["estimated_grade_points"] is None

    bands = [{**b, "points": p} for b, p in zip(BANDS, (10, 8, 6, 4))]
    client.put(f"/api/courses/{course['id']}/grade-distribution",
               json={"cohort_label": "CSE101 · Monsoon 2025", "bands": bands})
    waiting = client.get("/api/benchmark").get_json()["benchmark"]
    assert waiting["rows"] == [] and waiting["awaiting_marks"] == ["CSE101"]

    _add(client, course["components"][0]["id"], "Midsem", 35, 50)  # 70% pace
    bench = client.get("/api/dashboard").get_json()["benchmark"]
    row = bench["rows"][0]
    assert row["basis"] == "projected" and row["score_pct"] == 70.0
    assert row["grade"] == "B" and row["grade_points"] == 8
    assert (row["percentile_low"], row["percentile_high"], row["sample_size"]) == (30.0, 80.0, 100)
    assert row["cohort_median_grade"] == "B" and row["is_synthetic"] is False
    assert bench["contains_synthetic"] is False
    est = bench["estimated_grade_points"]
    assert est["value"] == 8 and est["weighting"] == "equal" and est["uses_projection"] is True
    assert "not official" in bench["notice"]


def test_benchmark_synthetic_data_only_on_demo_accounts_and_labelled(make_app):
    app = make_app()
    demo = _client(app)
    demo.post("/api/auth/demo", json={"email": "aarav26042@iiitd.ac.in"})
    bench = demo.get("/api/benchmark").get_json()["benchmark"]
    assert bench["rows"] and bench["contains_synthetic"] is True
    assert all(r["is_synthetic"] for r in bench["rows"])
    assert all(r["source_note"] == "Synthetic demo data — not actual student results" for r in bench["rows"])

    # Student-entered slabs replace the synthetic flag.
    cid = bench["rows"][0]["course_id"]
    demo.put(f"/api/courses/{cid}/grade-distribution", json={"cohort_label": "Real cohort", "bands": BANDS})
    rows = demo.get("/api/benchmark").get_json()["benchmark"]["rows"]
    assert next(r for r in rows if r["course_id"] == cid)["is_synthetic"] is False

    # A real account never receives synthetic benchmark data.
    real = _client(app)
    _register(real, email="real-bench@example.com")
    _onboard(real)
    _course(real, [{"name": "Exam", "total_weight": 100}])
    real_bench = real.get("/api/benchmark").get_json()["benchmark"]
    assert real_bench["rows"] == [] and real_bench["contains_synthetic"] is False


# ── Access control on the new endpoints ──────────────────────────────────


def test_policy_and_benchmark_endpoints_are_owner_only(make_app):
    app = make_app()
    alice = _client(app)
    _register(alice, email="alice2@example.com")
    _onboard(alice)
    a_course = _course(alice, [{"name": "Quizzes", "rule_type": "best_n", "rule_param": 1, "expected_count": 2, "total_weight": 100}]).get_json()["course"]
    a_comp = a_course["components"][0]["id"]
    _add(alice, a_comp, "Q1", 9)
    alice.put(f"/api/courses/{a_course['id']}/grade-distribution", json={"cohort_label": "Alice cohort", "bands": BANDS})

    bob = _client(app)
    _register(bob, email="bob2@example.com")
    _onboard(bob)
    b_course = _course(bob, [{"name": "Exam", "total_weight": 100}], code="BOB1").get_json()["course"]

    hijack = {"components": [{"id": a_comp, "name": "Mine", "rule_type": "all_weighted", "expected_count": 5, "total_weight": 10}]}
    assert bob.put(f"/api/courses/{a_course['id']}/policy", json=hijack).status_code == 404
    # Smuggling Alice's component id into Bob's own course is refused too.
    assert bob.put(f"/api/courses/{b_course['id']}/policy", json=hijack).status_code == 400
    assert bob.post(f"/api/components/{a_comp}/assessments", json={"title": "x", "score": 1, "maximum": 10}).status_code == 404
    bob_bench = bob.get("/api/benchmark?semester=all").get_json()["benchmark"]
    assert all(r["code"] != a_course["code"] for r in bob_bench["rows"]) and bob_bench["rows"] == []

    a_after = alice.get("/api/dashboard").get_json()["courses"][0]
    assert a_after["components"][0]["name"] == "Quizzes" and a_after["earned_display"] == 90.0
    assert alice.get("/api/benchmark").get_json()["benchmark"]["rows"][0]["cohort_label"] == "Alice cohort"


# ── Dropping a course ────────────────────────────────────────────────────


def test_dropping_a_course_removes_only_that_course(make_app):
    app = make_app()
    client = _client(app)
    _register(client, email="dropper@example.com")
    _onboard(client)
    dropped = _course(client, [{"name": "Quizzes", "rule_type": "best_n", "rule_param": 1, "expected_count": 2, "total_weight": 100}], code="DRP101").get_json()["course"]
    kept = _course(client, [{"name": "Exam", "total_weight": 100}], code="KEP101").get_json()["course"]
    _add(client, dropped["components"][0]["id"], "Q1", 7)
    _add(client, kept["components"][0]["id"], "Exam", 8)
    client.put(f"/api/courses/{dropped['id']}/grade-distribution", json={"cohort_label": "Past", "bands": BANDS})

    other = _client(app)
    _register(other, email="not-owner@example.com")
    assert other.delete(f"/api/courses/{dropped['id']}").status_code == 404

    assert client.delete(f"/api/courses/{dropped['id']}").status_code == 200
    assert client.delete(f"/api/courses/{dropped['id']}").status_code == 404
    courses = client.get("/api/dashboard").get_json()["courses"]
    assert [c["code"] for c in courses] == ["KEP101"] and courses[0]["earned_display"] == 80.0

    conn = get_connection(app.config["DB_CONFIG"])
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM components WHERE course_id = ?", (dropped["id"],)).fetchone()["n"] == 0
        assert conn.execute(
            "SELECT COUNT(*) AS n FROM assessments WHERE component_id = ?", (dropped["components"][0]["id"],)
        ).fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM grade_distributions WHERE course_id = ?", (dropped["id"],)).fetchone()["n"] == 0
    finally:
        conn.close()
