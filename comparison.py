"""Historical grade-slab comparison.

A student records a past cohort's grade slabs for one course: each grade's
minimum score (out of 100) and, when published, how many students received it.

What can honestly be derived:

* cutoffs only        -> the grade band a score falls in; no percentile.
* cutoffs + counts    -> a percentile *range*: the share of that cohort in
                         lower bands up to the share at or below this band.

A class average alone never yields a percentile, and nothing here invents a
distribution. Results always carry the cohort label, sample size and whether
the score used is final or a projection.
"""

from __future__ import annotations

from typing import Any


def validate_bands(raw_bands: Any) -> list[dict[str, Any]]:
    """Validate grade slabs. Raises ValueError with a student-readable message."""
    if not isinstance(raw_bands, list) or not (2 <= len(raw_bands) <= 15):
        raise ValueError("Enter between 2 and 15 grade slabs.")
    bands: list[dict[str, Any]] = []
    seen_grades: set[str] = set()
    for raw in raw_bands:
        if not isinstance(raw, dict):
            raise ValueError("Each grade slab needs a grade and a minimum score.")
        grade = str(raw.get("grade") or "").strip()[:10]
        if not grade:
            raise ValueError("Each grade slab needs a grade label (for example A or B-).")
        if grade.upper() in seen_grades:
            raise ValueError(f"Grade {grade} is listed twice.")
        seen_grades.add(grade.upper())
        try:
            min_score = float(raw.get("min_score"))
        except (TypeError, ValueError):
            raise ValueError(f"Grade {grade}: minimum score must be a number.") from None
        if not 0 <= min_score <= 100:
            raise ValueError(f"Grade {grade}: minimum score must be between 0 and 100.")
        count_raw = raw.get("count")
        count: int | None = None
        if count_raw not in (None, ""):
            try:
                count_f = float(count_raw)
            except (TypeError, ValueError):
                raise ValueError(f"Grade {grade}: student count must be a whole number.") from None
            if count_f < 0 or count_f != int(count_f):
                raise ValueError(f"Grade {grade}: student count must be a whole number.")
            count = int(count_f)
        bands.append({"grade": grade, "min_score": min_score, "count": count})

    bands.sort(key=lambda b: -b["min_score"])
    cutoffs = [b["min_score"] for b in bands]
    if len(set(cutoffs)) != len(cutoffs):
        raise ValueError("Two grades share the same minimum score.")
    counts = [b["count"] for b in bands]
    if any(c is not None for c in counts) and any(c is None for c in counts):
        raise ValueError("Enter student counts for every grade, or leave all of them blank.")
    if all(c is not None for c in counts) and sum(counts) == 0:
        raise ValueError("Student counts add up to zero.")
    return bands


def compare(
    bands: list[dict[str, Any]],
    score_pct: float,
) -> dict[str, Any]:
    """Locate score_pct (0-100) against validated, descending bands."""
    band_index = None
    for idx, band in enumerate(bands):
        if score_pct + 1e-9 >= band["min_score"]:
            band_index = idx
            break

    has_counts = all(b["count"] is not None for b in bands)
    result: dict[str, Any] = {
        "grade": bands[band_index]["grade"] if band_index is not None else None,
        "below_lowest_cutoff": band_index is None,
        "percentile_low": None,
        "percentile_high": None,
        "sample_size": sum(b["count"] for b in bands) if has_counts else None,
        "method": "counts" if has_counts else "cutoffs_only",
    }
    if band_index is not None:
        upper = bands[band_index - 1]["min_score"] if band_index > 0 else None
        result["band_range"] = [bands[band_index]["min_score"], upper]
    if has_counts:
        total = result["sample_size"]
        if band_index is None:
            below_band = 0
            in_band = 0
        else:
            below_band = sum(b["count"] for b in bands[band_index + 1 :])
            in_band = bands[band_index]["count"]
        result["percentile_low"] = round(100.0 * below_band / total, 1)
        result["percentile_high"] = round(100.0 * (below_band + in_band) / total, 1)
    return result


def course_comparison(evaluated_course: dict[str, Any], distribution: dict[str, Any] | None) -> dict[str, Any] | None:
    """Build the comparison block shown on a course, or None without data."""
    if not distribution:
        return None
    bands = distribution["bands"]
    configured = evaluated_course["configured_weight"]
    remaining = evaluated_course["remaining_weight"]
    base = {
        "cohort_label": distribution["cohort_label"],
        "source_note": distribution.get("source_note"),
        "bands": bands,
        "updated_at": distribution.get("updated_at"),
    }
    if configured <= 0 or evaluated_course["completed_weight"] <= 0:
        return {**base, "basis": None, "score_pct": None, "result": None}

    if remaining <= 1e-9:
        score_pct = 100.0 * evaluated_course["earned_exact"] / configured
        basis = "final"
    else:
        score_pct = evaluated_course["current_pace_pct"]
        basis = "projected"
    return {
        **base,
        "basis": basis,
        "score_pct": round(score_pct, 2),
        "result": compare(bands, score_pct),
    }
