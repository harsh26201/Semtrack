"""Deterministic grading-rule engine for SemTrack.

All calculations use explicit Python arithmetic (no AI/heuristics).
Formula: (score / maximum) * assessment_weight, preserving full floating-point
precision until the final component/course totals are rounded for display.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


VALID_RULE_TYPES = ("best_n", "drop_lowest", "all_weighted")


@dataclass
class AssessmentEvaluation:
    """Evaluation output for a single assessment inside a component."""

    id: int | None
    title: str
    score: float | None
    maximum: float
    status: str  # "graded" | "pending"
    due_label: str | None
    weight_possible: float
    weighted_exact: float
    weighted_display: float
    percentage: float | None
    decision: str  # "KEEP" | "DROP" | "PENDING"
    formula_text: str


def _round2(value: float) -> float:
    """Round half-to-even to 2 decimal places for display."""
    return round(value + 1e-12 if value >= 0 else value - 1e-12, 2)


def validate_assessment_values(
    score: float | None,
    maximum: float,
    status: str = "graded",
) -> None:
    """Validate raw assessment inputs strictly."""
    if maximum is None or maximum <= 0:
        raise ValueError("Maximum marks must be greater than 0.")
    if status not in ("graded", "pending"):
        raise ValueError("Status must be 'graded' or 'pending'.")
    if status == "graded":
        if score is None:
            raise ValueError("Graded assessments must include a score.")
        if score < 0:
            raise ValueError("Score cannot be negative.")
        if score > maximum:
            raise ValueError("Score cannot exceed maximum marks.")
    else:
        if score is not None and (score < 0 or score > maximum):
            raise ValueError("Pending simulated score must be between 0 and maximum.")


MAX_EXPECTED_ITEMS = 50


def _whole_number(value: Any, label: str) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a whole number.") from None
    if number != int(number):
        raise ValueError(f"{label} must be a whole number.")
    return int(number)


def validate_component_config(
    rule_type: Any,
    rule_param: Any,
    expected_count: Any,
    total_weight: Any,
    name: str = "Component",
) -> dict[str, Any]:
    """Validate one grading component and return its normalised settings.

    Rules (N = expected_count, K = rule_param):
      * best_n:       N >= 1 and 1 <= K <= N   (keep the best K of N)
      * drop_lowest:  N >= 1 and 0 <= K < N    (at least one item is kept)
      * all_weighted: N >= 1; K is unused and stored as 0
    Raises ValueError with a student-readable message.
    """
    label = str(name or "Component").strip() or "Component"
    if rule_type not in VALID_RULE_TYPES:
        raise ValueError(f"{label}: unsupported rule type '{rule_type}'.")
    try:
        weight = float(total_weight)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: weight must be a number.") from None
    if not weight > 0 or weight > 100 or weight != weight:
        raise ValueError(f"{label}: weight must be more than 0 and at most 100 points.")
    n = _whole_number(expected_count, f"{label}: Total Items (N)")
    if not 1 <= n <= MAX_EXPECTED_ITEMS:
        raise ValueError(f"{label}: Total Items (N) must be between 1 and {MAX_EXPECTED_ITEMS}.")
    k = _whole_number(rule_param if rule_param not in (None, "") else 0, f"{label}: K")
    if rule_type == "best_n":
        if not 1 <= k <= n:
            raise ValueError(f"{label}: Keep Best (K) must be between 1 and the total items ({n}).")
    elif rule_type == "drop_lowest":
        if not 0 <= k < n:
            raise ValueError(
                f"{label}: Drop Lowest (K) must be at least 0 and less than the total items ({n}), "
                "so at least one item still counts."
            )
    else:
        k = 0
    return {"rule_type": rule_type, "rule_param": k, "expected_count": n, "total_weight": weight}


def counted_slots(rule_type: str, rule_param: int, expected_count: int) -> int:
    """How many items count toward the component when it is complete."""
    if rule_type == "best_n":
        return rule_param
    if rule_type == "drop_lowest":
        return expected_count - rule_param
    return expected_count


def evaluate_component(
    component: dict[str, Any],
    assessments: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate a single course component deterministically.

    Supported rule_types:
      - best_n: keeps the top `rule_param` graded assessments. Total possible weight
        is `total_weight`. Each kept item has weight `total_weight / rule_param`
        (e.g., Best 3 Quizzes x 5 pts = 15 pts total).
      - drop_lowest: drops the lowest `rule_param` graded assessments when more
        items than `expected_count - rule_param` (or > 1) are graded.
        Each counted item gets weight `total_weight / kept_target_count`.
      - all_weighted: every item shares `total_weight` equally (or by its own
        item_weight if provided), keeping all graded items.
    """
    rule_type = component["rule_type"]
    if rule_type not in VALID_RULE_TYPES:
        raise ValueError(f"Unsupported rule_type: {rule_type}")

    # A missing N falls back to the items present (prototype behaviour); an
    # explicit invalid N such as 0 is rejected.
    expected_raw = component.get("expected_count")
    if expected_raw is None:
        expected_raw = len(assessments) or 1
    config = validate_component_config(
        rule_type,
        component.get("rule_param") or 0,
        expected_raw,
        component["total_weight"],
        component.get("name", "Component"),
    )
    total_weight = config["total_weight"]
    rule_param = config["rule_param"]
    expected_count = config["expected_count"]

    if rule_type == "best_n":
        kept_capacity = max(1, rule_param)
        item_weight = total_weight / kept_capacity
    elif rule_type == "drop_lowest":
        drop_count = max(0, rule_param)
        kept_capacity = max(1, expected_count - drop_count)
        item_weight = total_weight / kept_capacity
    else:  # all_weighted
        item_count = max(1, expected_count, len(assessments))
        kept_capacity = item_count
        item_weight = total_weight / item_count

    graded_entries: list[tuple[int, float, dict[str, Any], float]] = []
    pending_entries: list[tuple[int, dict[str, Any], float]] = []

    for idx, item in enumerate(assessments):
        status = item.get("status", "graded")
        maximum = float(item["maximum"])
        score = float(item["score"]) if item.get("score") is not None else None
        validate_assessment_values(score, maximum, status)

        w_item = float(item["item_weight"]) if item.get("item_weight") else item_weight

        if status == "graded" and score is not None:
            weighted_exact = (score / maximum) * w_item
            graded_entries.append((idx, weighted_exact, item, w_item))
        else:
            pending_entries.append((idx, item, w_item))

    # Determine KEEP vs DROP among graded assessments using normalized weighted score
    # Sort descending by weighted_exact (with original index ascending for deterministic ties)
    kept_indices: set[int] = set()
    if rule_type == "best_n":
        ranked = sorted(graded_entries, key=lambda row: (-row[1], row[0]))
        for row in ranked[:kept_capacity]:
            kept_indices.add(row[0])
    elif rule_type == "drop_lowest":
        drop_count = max(0, rule_param)
        # Drop lowest only once there are more graded items than kept_capacity,
        # or if all expected items are graded; wait: if a student has 4 graded labs
        # out of 5 with drop_lowest=1, should the lowest of the 4 be preview-dropped
        # or only once > kept_capacity? If expected_count=5 and drop=1, kept_capacity=4.
        # If 4 are graded, keeping all 4 equals kept_capacity (4). Once 5 are graded,
        # 1 is dropped so 4 are kept! And if expected_count <= len(graded) + drop_count
        # isn't met yet, keeping up to kept_capacity naturally handles it!
        ranked = sorted(graded_entries, key=lambda row: (-row[1], row[0]))
        for row in ranked[:kept_capacity]:
            kept_indices.add(row[0])
    else:
        for row in graded_entries:
            kept_indices.add(row[0])

    # Build evaluations in original assessment order
    evaluations: list[AssessmentEvaluation] = []
    earned_exact = 0.0
    graded_weight_counted = 0.0
    dropped_count = 0

    graded_lookup = {row[0]: row for row in graded_entries}
    pending_lookup = {row[0]: row for row in pending_entries}

    for idx, item in enumerate(assessments):
        maximum = float(item["maximum"])
        if idx in graded_lookup:
            _, weighted_exact, _, w_item = graded_lookup[idx]
            score = float(item["score"])
            decision = "KEEP" if idx in kept_indices else "DROP"
            if decision == "KEEP":
                earned_exact += weighted_exact
                graded_weight_counted += w_item
            else:
                dropped_count += 1
            pct = (score / maximum) * 100.0
            formula_text = (
                f"({score:g} / {maximum:g}) x {w_item:g} = {weighted_exact:.6f} "
                f"(display {_round2(weighted_exact):.2f}) -> {decision}"
            )
            evaluations.append(
                AssessmentEvaluation(
                    id=item.get("id"),
                    title=item["title"],
                    score=score,
                    maximum=maximum,
                    status="graded",
                    due_label=item.get("due_label"),
                    weight_possible=round(w_item, 4),
                    weighted_exact=weighted_exact,
                    weighted_display=_round2(weighted_exact),
                    percentage=_round2(pct),
                    decision=decision,
                    formula_text=formula_text,
                )
            )
        else:
            _, _, w_item = pending_lookup[idx]
            evaluations.append(
                AssessmentEvaluation(
                    id=item.get("id"),
                    title=item["title"],
                    score=None,
                    maximum=maximum,
                    status="pending",
                    due_label=item.get("due_label"),
                    weight_possible=round(w_item, 4),
                    weighted_exact=0.0,
                    weighted_display=0.0,
                    percentage=None,
                    decision="PENDING",
                    formula_text=f"Pending ({w_item:g} pts max weight)",
                )
            )

    # Account for uncreated future assessments if expected_count > len(assessments)
    # Completed weight is the weight of kept graded slots (capped at total_weight).
    completed_weight = min(total_weight, graded_weight_counted)
    remaining_weight = max(0.0, total_weight - completed_weight)
    pending_items_count = len(pending_entries) + max(
        0, expected_count - len(assessments)
    )

    # Structure check: compare the items the student has created with what
    # the policy needs. Missing items are never counted as completed; they
    # stay in remaining_weight.
    created_count = len(assessments)
    required_count = counted_slots(rule_type, rule_param, expected_count)
    if created_count > expected_count:
        structure_status = "over"
        structure_message = (
            f"{created_count} items added but the policy expects {expected_count}. "
            "Raise Total Items (N) in Edit Policy so the rule applies as intended."
        )
    elif created_count < required_count:
        structure_status = "short"
        structure_message = (
            f"Needs at least {required_count} item{'s' if required_count != 1 else ''}; "
            f"currently {created_count} added."
        )
    elif created_count < expected_count:
        structure_status = "partial"
        structure_message = f"{created_count} of {expected_count} expected items added."
    else:
        structure_status = "ok"
        structure_message = None

    if rule_type == "best_n":
        rule_summary = f"Best {kept_capacity} of {expected_count} x {round(item_weight, 4):g} pts"
    elif rule_type == "drop_lowest":
        rule_summary = f"Drop lowest {rule_param} of {expected_count}, keep {expected_count - rule_param} x {round(item_weight, 4):g} pts"
    else:
        rule_summary = f"All weighted ({total_weight:g} pts)"

    return {
        "id": component.get("id"),
        "name": component["name"],
        "rule_type": rule_type,
        "rule_param": rule_param,
        "expected_count": expected_count,
        "total_weight": total_weight,
        "item_weight": round(item_weight, 4),
        "rule_summary": rule_summary,
        "earned_exact": earned_exact,
        "earned_display": _round2(earned_exact),
        "completed_weight": _round2(completed_weight),
        "completed_weight_exact": completed_weight,
        "remaining_weight": _round2(remaining_weight),
        "graded_count": len(graded_entries),
        "kept_count": len(kept_indices),
        "dropped_count": dropped_count,
        "pending_count": pending_items_count,
        "created_count": created_count,
        "required_count": required_count,
        "structure_status": structure_status,
        "structure_message": structure_message,
        "evaluations": [asdict(ev) for ev in evaluations],
    }


def calculate_target_plan(
    earned_exact: float,
    completed_weight: float,
    total_possible_weight: float,
    target_total: float,
) -> dict[str, Any]:
    """Compute exact remaining points & average percentage needed to reach target_total."""
    remaining_weight = max(0.0, total_possible_weight - completed_weight)
    needed_exact = target_total - earned_exact
    needed_display = _round2(needed_exact)
    remaining_display = _round2(remaining_weight)

    if remaining_weight <= 1e-9:
        achieved = earned_exact >= target_total - 1e-9
        return {
            "target_total": target_total,
            "earned_display": _round2(earned_exact),
            "completed_weight": _round2(completed_weight),
            "remaining_weight": 0.0,
            "needed_points": max(0.0, needed_display),
            "required_percentage": 0.0 if achieved else None,
            "status": "achieved" if achieved else "closed",
            "message": (
                f"Target {target_total:g} / {total_possible_weight:g} already achieved!"
                if achieved
                else f"Course complete at {_round2(earned_exact):g} / {total_possible_weight:g}."
            ),
        }

    if needed_exact <= 0:
        return {
            "target_total": target_total,
            "earned_display": _round2(earned_exact),
            "completed_weight": _round2(completed_weight),
            "remaining_weight": remaining_display,
            "needed_points": 0.0,
            "required_percentage": 0.0,
            "status": "achieved",
            "message": f"You already secured {target_total:g} / {total_possible_weight:g}!",
        }

    required_pct = (needed_exact / remaining_weight) * 100.0
    if required_pct > 100.0 + 1e-9:
        status = "unreachable"
        max_possible = _round2(earned_exact + remaining_weight)
        message = (
            f"Need {needed_display:.2f} / {remaining_display:g} ({_round2(required_pct):.1f}%), "
            f"which exceeds remaining weight. Max possible is {max_possible:.2f} / {total_possible_weight:g}."
        )
    elif required_pct >= 85.0:
        status = "stretch"
        message = (
            f"Need {needed_display:.2f} / {remaining_display:g} "
            f"({_round2(required_pct):.1f}% avg on remaining work) to reach {target_total:g}."
        )
    else:
        status = "on_track"
        message = (
            f"Need {needed_display:.2f} / {remaining_display:g} "
            f"({_round2(required_pct):.1f}% avg on remaining work) to reach {target_total:g}."
        )

    return {
        "target_total": target_total,
        "earned_display": _round2(earned_exact),
        "completed_weight": _round2(completed_weight),
        "remaining_weight": remaining_display,
        "needed_points": needed_display,
        "required_percentage": _round2(required_pct),
        "status": status,
        "message": message,
    }


def evaluate_course(
    course: dict[str, Any],
    components_with_assessments: list[tuple[dict[str, Any], list[dict[str, Any]]]],
    target_override: float | None = None,
) -> dict[str, Any]:
    """Evaluate all components of a course and produce an explainable summary."""
    component_results: list[dict[str, Any]] = []
    earned_exact_total = 0.0
    completed_weight_total = 0.0
    configured_weight_total = 0.0
    pending_count_total = 0
    next_due_label: str | None = None

    for comp, assessments in components_with_assessments:
        res = evaluate_component(comp, assessments)
        component_results.append(res)
        earned_exact_total += res["earned_exact"]
        # Sum the exact completed weight; rounding happens only for display.
        completed_weight_total += res["completed_weight_exact"]
        configured_weight_total += res["total_weight"]
        pending_count_total += res["pending_count"]
        for ev in res["evaluations"]:
            if ev["status"] == "pending" and ev.get("due_label") and not next_due_label:
                next_due_label = ev["due_label"]

    total_scale = float(course.get("total_scale") or 100.0)
    effective_target = (
        float(target_override)
        if target_override is not None
        else float(course.get("target_score") or 80.0)
    )

    target_plan = calculate_target_plan(
        earned_exact=earned_exact_total,
        completed_weight=completed_weight_total,
        total_possible_weight=configured_weight_total or total_scale,
        target_total=effective_target,
    )

    current_pace_pct = (
        _round2((earned_exact_total / completed_weight_total) * 100.0)
        if completed_weight_total > 1e-9
        else None
    )

    return {
        "id": course.get("id"),
        "code": course["code"],
        "name": course["name"],
        "term": course.get("term", "Monsoon 2026"),
        "target_score": effective_target,
        "total_scale": total_scale,
        "configured_weight": _round2(configured_weight_total),
        "earned_exact": earned_exact_total,
        "earned_display": _round2(earned_exact_total),
        "completed_weight": _round2(completed_weight_total),
        "remaining_weight": _round2(
            max(0.0, (configured_weight_total or total_scale) - completed_weight_total)
        ),
        "current_pace_pct": current_pace_pct,
        "pending_count": pending_count_total,
        "next_due_label": next_due_label,
        "formula_note": "Formula: (score / maximum) x assessment weight. Keep full precision until the final total.",
        "components": component_results,
        "target_plan": target_plan,
    }
