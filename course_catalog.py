"""Institution registry and course-catalogue providers.

Each supported institution has a provider that knows how to fetch and
normalise its public course directory. Providers are independent of the rest of
the app: adding a college means adding a provider and registering it.

Only facts the source actually publishes are kept. Nothing here invents
assessment structures, weightages, enrolment or curriculum membership.

IIIT-Delhi / TechTree
---------------------
https://techtree.iiitd.edu.in/ renders its course directory table in the browser
from a public static JSON file (``/static/Courses.json``). Each row has course
name, code (sometimes several cross-listed codes joined by ``/``), acronym,
prerequisites, antirequisites, credits, cluster and an offering term in the
"Semester" field. That field is the *offering term* (Monsoon / Winter / Summer),
not a numbered semester, and the file has no programme- or batch-specific
curriculum mapping. SemTrack therefore:

* maps a student's numbered semester to the offering term using IIIT-Delhi's
  calendar (odd semesters run in Monsoon, even semesters in Winter);
* marks courses whose code level matches the student's year (1xx for year 1,
  2xx for year 2, ...) as *level matches*, a hint that is not a curriculum;
* never adds a course until the student confirms it.
"""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from db import DBConnection


class CatalogUnavailable(Exception):
    """Raised when no catalogue data (fresh or cached) can be provided."""


# ── Institution registry ─────────────────────────────────────────────────


@dataclass(frozen=True)
class Institution:
    id: str
    name: str
    provider: str | None  # provider key, or None for manual entry only
    note: str = ""


INSTITUTIONS: list[Institution] = [
    Institution(
        id="iiitd",
        name="IIIT-Delhi (Indraprastha Institute of Information Technology, Delhi)",
        provider="techtree",
        note="Courses are suggested from the public TechTree course directory.",
    ),
    Institution(
        id="other",
        name="Another institution",
        provider=None,
        note="Automatic course import is not available for this institution yet. Add courses manually.",
    ),
]

INSTITUTIONS_BY_ID = {inst.id: inst for inst in INSTITUTIONS}


def institution_payload(inst: Institution) -> dict[str, Any]:
    provider = PROVIDERS.get(inst.provider) if inst.provider else None
    return {
        "id": inst.id,
        "name": inst.name,
        "catalog_available": provider is not None,
        "source_name": provider.source_name if provider else None,
        "source_url": provider.homepage if provider else None,
        "note": inst.note,
    }


# ── Normalisation helpers ────────────────────────────────────────────────

_CODE_RE = re.compile(r"^[A-Z]{2,5}[0-9][0-9A-Z]{1,4}[A-Za-z]?$")
_NONE_VALUES = {"", "none", "nil", "na", "n/a", "-"}
_TERMS = ("Monsoon", "Winter", "Summer")


def _clean(value: Any) -> str:
    text = str(value or "").replace(" ", " ").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1].strip()
    return re.sub(r"\s+", " ", text)


def _optional(value: Any) -> str | None:
    text = _clean(value)
    return None if text.lower() in _NONE_VALUES else text[:300]


def split_codes(raw: str) -> list[str]:
    """'CSE340/540/ECE350' -> ['CSE340', 'CSE540', 'ECE350']."""
    codes: list[str] = []
    prefix = ""
    for part in _clean(raw).upper().replace(" ", "").split("/"):
        if not part:
            continue
        match = re.match(r"^([A-Z]+)", part)
        if match:
            prefix = match.group(1)
        elif prefix:
            part = prefix + part
        codes.append(part)
    return codes


def course_level(codes: list[str]) -> int | None:
    """Lowest hundreds digit across codes: CSE101 -> 1, CSE340/CSE540 -> 3."""
    levels = []
    for code in codes:
        match = re.match(r"^[A-Z]+(\d)", code)
        if match:
            levels.append(int(match.group(1)))
    return min(levels) if levels else None


def offering_terms(raw: str) -> list[str]:
    text = _clean(raw).lower()
    return [t for t in _TERMS if t.lower() in text]


def semester_to_term(semester: int) -> str:
    """IIIT-Delhi calendar: odd semesters run in Monsoon, even in Winter."""
    return "Monsoon" if semester % 2 == 1 else "Winter"


def semester_term_label(semester: int, batch_year: int | None) -> str:
    """Semester 1 of the 2025 batch -> 'Monsoon 2025'; semester 2 -> 'Winter 2026'."""
    term = semester_to_term(semester)
    if not batch_year:
        return term
    year = batch_year + (semester - 1) // 2 if term == "Monsoon" else batch_year + semester // 2
    return f"{term} {year}"


# ── Providers ────────────────────────────────────────────────────────────


Fetcher = Callable[[str, dict[str, str], float], tuple[int, bytes, dict[str, str]]]


def http_fetch(url: str, headers: dict[str, str], timeout: float) -> tuple[int, bytes, dict[str, str]]:
    """GET with a timeout and a hard size limit. Returns (status, body, headers)."""
    req = urllib.request.Request(url, headers={"User-Agent": "SemTrack course-catalogue sync", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
            body = resp.read(8 * 1024 * 1024 + 1)
            if len(body) > 8 * 1024 * 1024:
                raise CatalogUnavailable("Course directory response is unexpectedly large.")
            return resp.status, body, {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, b"", {k.lower(): v for k, v in exc.headers.items()}
        raise


@dataclass
class TechTreeProvider:
    key: str = "techtree"
    source_name: str = "IIIT-Delhi TechTree course directory"
    homepage: str = "https://techtree.iiitd.edu.in/"
    data_url: str = "https://techtree.iiitd.edu.in/static/Courses.json"

    def parse(self, body: bytes) -> tuple[list[dict[str, Any]], int]:
        """Validate and normalise the raw JSON. Returns (courses, skipped_count)."""
        try:
            doc = json.loads(body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CatalogUnavailable("Course directory returned data that is not valid JSON.") from exc
        rows = doc.get("data") if isinstance(doc, dict) else None
        if not isinstance(rows, list):
            raise CatalogUnavailable("Course directory format changed: no 'data' list found.")

        courses: dict[str, dict[str, Any]] = {}
        skipped = 0
        for row in rows:
            if not isinstance(row, dict):
                skipped += 1
                continue
            raw_name = _clean(row.get("Course Name"))
            name = _clean(raw_name.split("#", 1)[0])
            codes = [c for c in split_codes(row.get("Course Code", "")) if _CODE_RE.match(c)]
            if not name or not codes or len(name) > 200:
                skipped += 1
                continue
            code = codes[0]
            if code in courses:  # duplicate detection
                skipped += 1
                continue
            credits_raw = _clean(row.get("Credits"))
            courses[code] = {
                "code": code,
                "codes": codes,
                "code_display": "/".join(codes),
                "name": name,
                "acronym": _optional(row.get("Course Acronym")),
                "credits": int(credits_raw) if credits_raw.isdigit() and 0 < int(credits_raw) <= 20 else None,
                "terms": offering_terms(row.get("Semester", "")),
                "prerequisites": _optional(row.get("Prerequisites")),
                "antirequisites": _optional(row.get("Antirequisites")),
                "department": _optional(row.get("Cluster")),
                "level": course_level(codes),
            }
        if not courses:
            raise CatalogUnavailable("Course directory contained no valid courses.")
        return sorted(courses.values(), key=lambda c: c["code"]), skipped


PROVIDERS: dict[str, TechTreeProvider] = {"techtree": TechTreeProvider()}


# ── Cached catalogue service ─────────────────────────────────────────────


@dataclass
class CatalogSnapshot:
    institution_id: str
    source_name: str
    source_url: str
    homepage: str
    courses: list[dict[str, Any]]
    skipped_count: int
    fetched_at: datetime
    source_last_modified: str | None
    stale: bool = False
    warning: str | None = None
    by_code: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_code = {}
        for course in self.courses:
            for code in course["codes"]:
                self.by_code.setdefault(code, course)

    def meta(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "source_url": self.homepage,
            "data_url": self.source_url,
            "fetched_at": self.fetched_at.isoformat(timespec="seconds"),
            "source_last_modified": self.source_last_modified,
            "course_count": len(self.courses),
            "skipped_count": self.skipped_count,
            "stale": self.stale,
            "warning": self.warning,
        }


class CatalogService:
    def __init__(
        self,
        connect: Callable[[], DBConnection],
        ttl: timedelta = timedelta(hours=24),
        fetcher: Fetcher = http_fetch,
        timeout: float = 15.0,
    ):
        self._connect = connect
        self.ttl = ttl
        self.fetcher = fetcher
        self.timeout = timeout
        self._lock = threading.Lock()

    def _read_cache(self, conn: DBConnection, institution_id: str) -> dict[str, Any] | None:
        return conn.execute(
            "SELECT * FROM catalog_cache WHERE institution_id = ?", (institution_id,)
        ).fetchone()

    def _snapshot(self, provider: TechTreeProvider, row: dict[str, Any], stale: bool, warning: str | None) -> CatalogSnapshot:
        return CatalogSnapshot(
            institution_id=row["institution_id"],
            source_name=provider.source_name,
            source_url=row["source_url"],
            homepage=provider.homepage,
            courses=json.loads(row["payload_json"]),
            skipped_count=int(row["skipped_count"] or 0),
            fetched_at=datetime.fromisoformat(row["fetched_at"]),
            source_last_modified=row.get("source_last_modified"),
            stale=stale,
            warning=warning,
        )

    def get(self, institution_id: str, force_refresh: bool = False) -> CatalogSnapshot:
        inst = INSTITUTIONS_BY_ID.get(institution_id)
        if not inst or not inst.provider:
            raise CatalogUnavailable("No verified course directory is available for this institution.")
        provider = PROVIDERS[inst.provider]

        with self._lock:
            conn = self._connect()
            try:
                cached = self._read_cache(conn, institution_id)
                now = datetime.now(timezone.utc)
                if cached and not force_refresh:
                    age = now - datetime.fromisoformat(cached["fetched_at"])
                    if age < self.ttl:
                        return self._snapshot(provider, cached, stale=False, warning=None)

                headers: dict[str, str] = {}
                if cached:
                    if cached.get("source_etag"):
                        headers["If-None-Match"] = cached["source_etag"]
                    if cached.get("source_last_modified"):
                        headers["If-Modified-Since"] = cached["source_last_modified"]
                try:
                    status, body, resp_headers = self.fetcher(provider.data_url, headers, self.timeout)
                    if status == 304 and cached:
                        conn.execute(
                            "UPDATE catalog_cache SET fetched_at = ? WHERE institution_id = ?",
                            (now.isoformat(), institution_id),
                        )
                        conn.commit()
                        cached = self._read_cache(conn, institution_id)
                        return self._snapshot(provider, cached, stale=False, warning=None)
                    if status != 200:
                        raise CatalogUnavailable(f"Course directory responded with HTTP {status}.")
                    courses, skipped = provider.parse(body)
                except Exception as exc:  # network errors, bad data, timeouts
                    message = str(exc) if isinstance(exc, CatalogUnavailable) else "Could not reach the course directory."
                    if cached:
                        return self._snapshot(
                            provider,
                            cached,
                            stale=True,
                            warning=f"{message} Showing the copy saved on {cached['fetched_at'][:10]}.",
                        )
                    raise CatalogUnavailable(message) from exc

                values = (
                    provider.data_url,
                    json.dumps(courses),
                    len(courses),
                    skipped,
                    now.isoformat(),
                    resp_headers.get("last-modified"),
                    resp_headers.get("etag"),
                    institution_id,
                )
                if cached:
                    conn.execute(
                        """
                        UPDATE catalog_cache SET source_url = ?, payload_json = ?, record_count = ?,
                            skipped_count = ?, fetched_at = ?, source_last_modified = ?, source_etag = ?
                        WHERE institution_id = ?
                        """,
                        values,
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO catalog_cache (source_url, payload_json, record_count, skipped_count,
                            fetched_at, source_last_modified, source_etag, institution_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        values,
                    )
                conn.commit()
                return self._snapshot(provider, self._read_cache(conn, institution_id), stale=False, warning=None)
            finally:
                conn.close()


def build_suggestions(
    snapshot: CatalogSnapshot,
    semester: int,
    taken_codes: set[str],
) -> dict[str, Any]:
    """Courses offered in the semester's term, with an honest relevance hint."""
    term = semester_to_term(semester)
    year_of_study = (semester + 1) // 2
    offered = []
    for course in snapshot.courses:
        if term not in course["terms"]:
            continue
        offered.append(
            {
                **course,
                "level_match": course["level"] == year_of_study,
                "already_added": any(code in taken_codes for code in course["codes"]),
            }
        )
    offered.sort(key=lambda c: (not c["level_match"], c["level"] or 9, c["code"]))
    return {
        "semester": semester,
        "term": term,
        "year_of_study": year_of_study,
        "courses": offered,
        "source": snapshot.meta(),
    }
