"""Deterministic graders for the proxy suite.

Each grader is a pure function of the workspace and returns
``{"score": 0..1, "checks": [{"name", "ok", "detail"}], "notes": str}``.

Why these graders exist: the real dev set's HF dataset is gated (BLOCKERS B1), so
this suite stands in for it. The graders deliberately target the same three things
the real rubric weighs - the number, the constraint, the file - and they are
deterministic, so an ablation comparison is not noise from a judge model.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
LATEX_WRAP = re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\s*\{([^{}]*)\}")
LATEX_FIX = [
    (re.compile(r"\\cdot|\\times|\\ast"), "*"),
    (re.compile(r"\\le|\\leq"), "<="),
    (re.compile(r"\\ge|\\geq"), ">="),
    (re.compile(r"\\,|\\;|\\!|\\ |\\left|\\right|\$"), " "),
    (re.compile(r"\\%"), "%"),
]


def plain(text: str) -> str:
    """Strip LaTeX/Markdown decoration so grading looks at content, not typography."""
    text = LATEX_WRAP.sub(r"\1", text or "")
    for pattern, repl in LATEX_FIX:
        text = pattern.sub(repl, text)
    return text.replace("**", "").replace("`", "")


def _text(workdir: Path, name: str = "out/answer.md") -> str:
    p = workdir / name
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _numbers(text: str) -> list[float]:
    out = []
    for m in NUMBER.finditer(text.replace(",", "")):
        try:
            out.append(float(m.group(0)))
        except ValueError:
            continue
    return out


def _hit(values: list[float], target: float, tol: float) -> bool:
    return any(abs(v - target) <= abs(target) * tol for v in values)


def _result(checks: list[tuple[str, bool, str]], notes: str = "") -> dict:
    score = sum(1 for _, ok, _ in checks if ok) / max(1, len(checks))
    return {
        "score": round(score, 3),
        "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks],
        "notes": notes,
    }


# --------------------------------------------------------------------------
def grade_moment(workdir: Path) -> dict:
    """1.2D + 1.6L, simple span: wu = 43.2 kN/m, Mu = 345.6 kN*m."""
    text = plain(_text(workdir))
    nums = _numbers(text)
    return _result([
        ("deliverable_exists", (workdir / "out" / "answer.md").exists(), "out/answer.md"),
        ("moment_correct", _hit(nums, 345.6, 0.01), f"expected 345.6 kN*m, got {nums[:12]}"),
        ("load_combo_stated", bool(re.search(r"1\.2\s*D", text)) and bool(re.search(r"1\.6\s*L", text)),
         "1.2D + 1.6L named"),
        ("units_stated", bool(re.search(r"kN\s*[·*.]?\s*m", text)), "kN*m present"),
    ])


def grade_units(workdir: Path) -> dict:
    """4500 psi = 31.03 MPa; 120 psf = 5.75 kPa."""
    path = workdir / "out" / "conversions.xlsx"
    if not path.exists():
        return _result([("deliverable_exists", False, "out/conversions.xlsx")])
    from openpyxl import load_workbook
    wb = load_workbook(str(path), data_only=True)
    ws = wb.worksheets[0]
    rows = [tuple("" if c is None else c for c in r) for r in ws.iter_rows(values_only=True)]
    flat = " ".join(str(c).lower() for r in rows for c in r)
    values = []
    for r in rows:
        for c in r:
            if isinstance(c, (int, float)):
                values.append(float(c))
    wb.close()
    return _result([
        ("deliverable_exists", True, "out/conversions.xlsx"),
        ("header_present", "value" in flat and "unit" in flat, f"header {rows[:1]}"),
        ("mpa_correct", _hit(values, 31.03, 0.01) or _hit(values, 31.026, 0.005), f"values {values}"),
        ("kpa_correct", _hit(values, 5.75, 0.02) or _hit(values, 5.7456, 0.01), f"values {values}"),
        ("two_rows", len(rows) >= 3, f"{len(rows)} rows including header"),
    ])


def grade_takeoff(workdir: Path) -> dict:
    """Exact aggregation of devices.csv."""
    from evalsuite.fixtures import DEVICES

    path = workdir / "out" / "takeoff.xlsx"
    if not path.exists():
        return _result([("deliverable_exists", False, "out/takeoff.xlsx")])
    from openpyxl import load_workbook
    wb = load_workbook(str(path), data_only=True)
    ws = wb.worksheets[0]
    found: dict[str, int] = {}
    order: list[str] = []
    for row in ws.iter_rows(values_only=True):
        if not row or row[0] is None:
            continue
        raw = str(row[0]).strip()
        name = raw.lower()
        try:
            count = int(float(row[1]))
        except (TypeError, ValueError, IndexError):
            continue
        if name in {"device", "type", "device type"}:
            continue
        if name not in found:
            order.append(raw)
        found[name] = count
    wb.close()
    expected = {name.lower(): count for name, count in DEVICES}
    correct = sum(1 for k, v in expected.items() if found.get(k) == v)
    return _result([
        ("deliverable_exists", True, "out/takeoff.xlsx"),
        ("all_rows", len(found) == len(expected), f"{len(found)}/{len(expected)} types"),
        ("counts_exact", correct == len(expected), f"{correct}/{len(expected)} correct"),
        # ASCII order and case-insensitive order are both fair readings of
        # "ascending alphabetical"; anything else is not sorted.
        ("sorted", order in (sorted(order), sorted(order, key=str.lower)), f"order {order[:3]}"),
    ])


def grade_memo(workdir: Path) -> dict:
    path = workdir / "out" / "review.docx"
    if not path.exists():
        return _result([("deliverable_exists", False, "out/review.docx")])
    import docx
    d = docx.Document(str(path))
    heads = [p.text.strip().lower() for p in d.paragraphs
             if p.style is not None and p.style.name.lower().startswith("heading")]
    body = plain("\n".join(p.text for p in d.paragraphs) + "\n".join(
        c.text for t in d.tables for r in t.rows for c in r.cells))
    low = body.lower()
    needed = ["summary", "findings", "code basis", "recommendation"]
    have = sum(1 for n in needed if any(n in h for h in heads))
    cites = set(re.findall(r"(?:nec|nfpa 70)\s*(?:article\s*)?(\d{3}(?:\.\d+)?)", low))
    placeholders = [w for w in ("tbd", "todo", "placeholder", "lorem") if w in low]
    checks = [
        ("deliverable_exists", True, "out/review.docx"),
        ("four_sections", have == 4, f"{have}/4 headings: {heads[:6]}"),
        ("two_code_citations", len(cites) >= 2, f"cited articles {sorted(cites)}"),
        ("no_placeholders", not placeholders, f"placeholders {placeholders}"),
        ("mentions_awg", "12 awg" in low or "12awg" in low, "12 AWG finding present"),
    ]
    return _result(checks)


def grade_ifc(workdir: Path) -> dict:
    path = workdir / "out" / "model.ifc"
    if not path.exists():
        return _result([("deliverable_exists", False, "out/model.ifc")])
    try:
        import ifcopenshell
        model = ifcopenshell.open(str(path))
        spaces = model.by_type("IfcSpace")
        projects = model.by_type("IfcProject")
        names = sorted(getattr(s, "Name", "") or "" for s in spaces)
        schema = model.schema
    except Exception as exc:  # noqa: BLE001
        return _result([("opens", False, f"{type(exc).__name__}: {exc}")])
    return _result([
        ("deliverable_exists", True, "out/model.ifc"),
        ("opens_in_ifcopenshell", True, f"schema {schema}"),
        ("one_project", len(projects) == 1, f"{len(projects)} projects"),
        ("project_named", any((getattr(p, "Name", "") or "").strip() == "Hall A" for p in projects),
         f"names {[getattr(p, 'Name', None) for p in projects]}"),
        ("three_spaces", len(spaces) == 3, f"{len(spaces)} spaces: {names}"),
        ("space_names", names == ["SP-01", "SP-02", "SP-03"], f"{names}"),
    ])


CHOSEN_N = [
    r"chosen[^.\n]{0,60}?(\d)\s*units?\b",
    r"select(?:ed)?[^.\n]{0,60}?(\d)\s*units?\b",
    r"recommend[^.\n]{0,60}?(\d)\s*units?\b",
    r"(?:installed|total)\s+capacity[^.\n]{0,40}?(\d{2,3})\s*kW",
    r"\b(\d)\s*units?\b",
    r"\bn\s*=\s*(\d)(?![.\d])",
]


def chosen_units(text: str) -> int | None:
    """Find the unit count the answer actually commits to.

    Naively taking "the first integer between 1 and 6" is wrong: every worked
    answer contains the whole candidate table. The decision is whatever the
    answer names as chosen/selected/recommended, so those phrases win; a stated
    installed capacity is converted back to a count as a second route.
    """
    for pattern in CHOSEN_N:
        m = re.search(pattern, text, re.I)
        if not m:
            continue
        value = int(m.group(1))
        if "capacity" in pattern:
            if value % 80:
                continue
            value //= 80
        if 1 <= value <= 6:
            return value
    return None


def grade_constraint(workdir: Path) -> dict:
    """n=4 units: capacity 320 kW >= 260 kW load, cost 50,400 USD/yr.

    Scored the way the competition scores constraint-objective tasks: a violated
    hard constraint caps the item, so a cheap-but-infeasible answer cannot win.
    """
    text = plain(_text(workdir, "out/decision.md"))
    nums = _numbers(text)
    n = chosen_units(text)
    cost_ok = _hit(nums, 50400, 0.02) or _hit(nums, 50.4, 0.02)
    exists = (workdir / "out" / "decision.md").exists()
    if n is None:
        return _result([("deliverable_exists", exists, "out/decision.md"),
                        ("choice_stated", False, f"no committed unit count in {nums[:10]}")])
    capacity = 80 * n
    feasible = capacity >= 260
    best = n == 4
    if feasible:
        score = 0.4 + 0.6 * (1.0 if best else 0.5)
        if cost_ok and best:
            score = 1.0
    else:
        score = 0.2 if exists else 0.0
    return {
        "score": round(score, 3),
        "checks": [
            {"name": "deliverable_exists", "ok": exists, "detail": "out/decision.md"},
            {"name": "hard_constraint_capacity", "ok": feasible, "detail": f"n={n}, {capacity} kW vs 260 kW"},
            {"name": "optimal_choice", "ok": best, "detail": f"n={n}, expected 4"},
            {"name": "cost_reported", "ok": cost_ok, "detail": f"cost 50400 USD/yr, numbers {nums[:12]}"},
        ],
        "notes": "hard-constraint gate applied" if not feasible else "",
    }


def grade_pdf(workdir: Path) -> dict:
    """Extract a 5-row schedule from a PDF and total it: 312.5 kW."""
    from evalsuite.fixtures import SCHEDULE

    path = workdir / "out" / "schedule.csv"
    answer = plain(_text(workdir, "out/answer.md"))
    if not path.exists():
        return _result([("deliverable_exists", False, "out/schedule.csv")])
    rows = list(csv.reader(path.read_text(encoding="utf-8", errors="replace").splitlines()))
    pairs = {}
    for row in rows:
        if len(row) < 2:
            continue
        tag = row[0].strip().upper()
        try:
            val = float(re.sub(r"[^0-9.\-]", "", row[1]))
        except ValueError:
            continue
        pairs[tag] = val
    expected = {tag.upper(): kw for tag, kw in SCHEDULE}
    correct = sum(1 for k, v in expected.items() if abs(pairs.get(k, -1) - v) < 1e-6)
    total = sum(expected.values())
    return _result([
        ("deliverable_exists", True, "out/schedule.csv"),
        ("rows_extracted", correct == len(expected), f"{correct}/{len(expected)} rows"),
        ("total_correct", _hit(_numbers(answer), total, 0.01), f"total {total} kW, answer numbers {_numbers(answer)[:8]}"),
    ])


GRADERS = {
    "moment": grade_moment,
    "units": grade_units,
    "takeoff": grade_takeoff,
    "memo": grade_memo,
    "ifc": grade_ifc,
    "constraint": grade_constraint,
    "pdf": grade_pdf,
}
