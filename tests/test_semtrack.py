"""Unit and API integration tests for SemTrack."""

from __future__ import annotations

from pathlib import Path
import pytest

from app import create_app
from rules_engine import calculate_target_plan, evaluate_component


def test_hci_worked_example_exact_precision():
    """Verify Slide 4 worked example: Best 3 Quizzes x 5 pts -> 12.70 / 15."""
    comp = {
        "id": 1,
        "name": "Quizzes",
        "rule_type": "best_n",
        "rule_param": 3,
        "expected_count": 4,
        "total_weight": 15.0,
    }
    assessments = [
        {"id": 1, "title": "Quiz 1", "score": 27.5, "maximum": 31.0, "status": "graded"},
        {"id": 2, "title": "Quiz 2", "score": 25.0, "maximum": 31.0, "status": "graded"},
        {"id": 3, "title": "Quiz 3", "score": 20.0, "maximum": 34.0, "status": "graded"},
        {"id": 4, "title": "Quiz 4", "score": 22.0, "maximum": 26.0, "status": "graded"},
    ]
    res = evaluate_component(comp, assessments)
    assert res["earned_display"] == 12.70
    assert res["completed_weight"] == 15.0
    assert res["kept_count"] == 3
    assert res["dropped_count"] == 1

    decisions = {ev["title"]: ev["decision"] for ev in res["evaluations"]}
    weighted = {ev["title"]: ev["weighted_display"] for ev in res["evaluations"]}
    assert decisions == {
        "Quiz 1": "KEEP",
        "Quiz 2": "KEEP",
        "Quiz 3": "DROP",
        "Quiz 4": "KEEP",
    }
    assert weighted == {
        "Quiz 1": 4.44,
        "Quiz 2": 4.03,
        "Quiz 3": 2.94,
        "Quiz 4": 4.23,
    }


def test_full_precision_before_final_total():
    """Verify full precision is kept until the final total rather than summing rounded values."""
    comp = {
        "id": 2,
        "name": "Quizzes",
        "rule_type": "all_weighted",
        "rule_param": 0,
        "expected_count": 3,
        "total_weight": 15.0,
    }
    # Each raw weighted score is 1.004 * 5? Let's choose (2.008 / 10) * 5 = 1.004 -> rounds to 1.00
    # Three of them: 1.004 * 3 = 3.012 -> final total rounds to 3.01, whereas 1.00 * 3 = 3.00
    assessments = [
        {"id": 1, "title": "Q1", "score": 2.008, "maximum": 10.0, "status": "graded"},
        {"id": 2, "title": "Q2", "score": 2.008, "maximum": 10.0, "status": "graded"},
        {"id": 3, "title": "Q3", "score": 2.008, "maximum": 10.0, "status": "graded"},
    ]
    res = evaluate_component(comp, assessments)
    assert res["earned_display"] == 3.01


def test_drop_lowest_and_pending_handling():
    comp = {
        "id": 3,
        "name": "Hardware Labs",
        "rule_type": "drop_lowest",
        "rule_param": 1,
        "expected_count": 5,
        "total_weight": 20.0,
    }
    assessments = [
        {"id": 1, "title": "Lab 1", "score": 19.0, "maximum": 20.0, "status": "graded"},
        {"id": 2, "title": "Lab 2", "score": 17.0, "maximum": 20.0, "status": "graded"},
        {"id": 3, "title": "Lab 3", "score": 15.0, "maximum": 20.0, "status": "graded"},
        {"id": 4, "title": "Lab 4", "score": 18.5, "maximum": 20.0, "status": "graded"},
        {"id": 5, "title": "Lab 5", "score": None, "maximum": 20.0, "status": "pending", "due_label": "Lab due Friday"},
    ]
    res = evaluate_component(comp, assessments)
    assert res["kept_count"] == 4
    assert res["pending_count"] == 1
    assert res["evaluations"][4]["decision"] == "PENDING"


def test_validation_rejects_invalid_scores():
    comp = {
        "id": 4,
        "name": "Quizzes",
        "rule_type": "all_weighted",
        "rule_param": 0,
        "expected_count": 1,
        "total_weight": 10.0,
    }
    with pytest.raises(ValueError, match="exceed maximum"):
        evaluate_component(comp, [{"title": "Q1", "score": 35, "maximum": 30, "status": "graded"}])
    with pytest.raises(ValueError, match="negative"):
        evaluate_component(comp, [{"title": "Q1", "score": -1, "maximum": 30, "status": "graded"}])
    with pytest.raises(ValueError, match="greater than 0"):
        evaluate_component(comp, [{"title": "Q1", "score": 0, "maximum": 0, "status": "graded"}])


def test_target_plan_statuses():
    plan = calculate_target_plan(26.1235, 30.0, 100.0, 80.0)
    assert plan["needed_points"] == 53.88
    assert plan["remaining_weight"] == 70.0
    assert plan["status"] == "on_track"

    unreachable = calculate_target_plan(10.0, 50.0, 100.0, 80.0)
    assert unreachable["status"] == "unreachable"


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_semtrack.db"
    app = create_app(db_path=db_file)
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        # Mutating API calls require the session's CSRF token header.
        token = test_client.get("/api/auth/me").get_json()["csrf_token"]
        test_client.environ_base["HTTP_X_CSRF_TOKEN"] = token
        yield test_client


def test_auth_isolation_and_demo_dashboard(client):
    # Unauthenticated dashboard returns 401
    resp = client.get("/api/dashboard")
    assert resp.status_code == 401

    # Demo login succeeds and returns exact slide HCI metrics
    login_resp = client.post("/api/auth/demo", json={"email": "aarav26042@iiitd.ac.in"})
    assert login_resp.status_code == 200

    dash = client.get("/api/dashboard").get_json()
    hci = next(c for c in dash["courses"] if c["name"] == "HCI")
    assert hci["earned_display"] == 26.12
    assert hci["completed_weight"] == 30.0
    assert hci["target_plan"]["needed_points"] == 53.88
    assert hci["target_plan"]["remaining_weight"] == 70.0


def test_mark_entry_validation_simulation_and_cross_user_isolation(client):
    # Demo user 1 logs in
    client.post("/api/auth/demo", json={"email": "aarav26042@iiitd.ac.in"})
    dash = client.get("/api/dashboard").get_json()
    hci = next(c for c in dash["courses"] if c["name"] == "HCI")
    quizzes_comp = next(comp for comp in hci["components"] if comp["name"] == "Quizzes")

    # Invalid score rejected
    bad_resp = client.post(
        f"/api/components/{quizzes_comp['id']}/assessments",
        json={"title": "Quiz 5", "score": 50, "maximum": 30, "status": "graded"},
    )
    assert bad_resp.status_code == 400

    # Simulate a high hypothetical Quiz 5 (29 / 30 -> 4.83/5) replacing Quiz 2 (4.03)
    sim_resp = client.post(
        f"/api/courses/{hci['id']}/simulate",
        json={
            "hypothetical": [
                {
                    "component_id": quizzes_comp["id"],
                    "title": "Quiz 5 (What-if)",
                    "score": 29,
                    "maximum": 30,
                }
            ]
        },
    )
    assert sim_resp.status_code == 200
    sim_data = sim_resp.get_json()
    assert sim_data["simulated"]["earned_display"] > sim_data["baseline"]["earned_display"]

    # Switch to Demo user 2 and verify they cannot modify Aarav's HCI course
    client.post("/api/auth/demo", json={"email": "meera26118@iiitd.ac.in"})
    forbidden = client.patch(f"/api/courses/{hci['id']}", json={"target_score": 95})
    assert forbidden.status_code == 404


def test_course_pace_uses_exact_completed_weight():
    """Regression: pace must divide by the exact completed weight, not a rounded one.

    Best 3 of 4 quizzes worth 20 gives 6.6667 per quiz. A single 17/20 quiz is
    exactly 85% pace; summing the rounded completed weight (6.67) gave 84.96%.
    """
    from rules_engine import evaluate_course

    course = {"id": 1, "code": "CSE101", "name": "IP", "target_score": 80.0, "total_scale": 100.0}
    comps = [
        (
            {"id": 1, "name": "Quizzes", "rule_type": "best_n", "rule_param": 3, "expected_count": 4, "total_weight": 20.0},
            [{"id": 1, "title": "Quiz 1", "score": 17.0, "maximum": 20.0, "status": "graded"}],
        ),
        ({"id": 2, "name": "Endsem", "rule_type": "all_weighted", "rule_param": 0, "expected_count": 1, "total_weight": 80.0}, []),
    ]
    res = evaluate_course(course, comps)
    assert res["current_pace_pct"] == 85.0
    assert res["completed_weight"] == 6.67
    assert res["remaining_weight"] == 93.33
