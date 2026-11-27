"""The proxy dev suite: seven tasks that stand in for the gated PLE dev set.

Design constraints that shaped it:

* it must exercise the same deliverable formats as the real set (`.md`, `.xlsx`,
  `.docx`, `.ifc`, `.csv`, and a PDF input), because format handling is where a
  small model loses points;
* it must contain one constraint-objective task with a gated hard constraint, so
  the scoring shape of the competition is represented;
* every grader is deterministic, so an ablation run measures the harness and not
  a judge model's mood.

It is not a substitute for the real 29 tasks - it is a stand-in that runs without
the gated dataset (see BLOCKERS.md B1) and shares the scoring shape.
"""

from __future__ import annotations

TASKS: list[dict] = [
    {
        "id": "moment-demand",
        "title": "Factored bending moment of a simple span",
        "grader": "moment",
        "fixtures": [],
        "time_limit_min": 15,
        "grader_size": "check",
        "instruction": """# Factored bending moment

A simply supported beam spans 8.0 m and carries a superimposed dead load of 12 kN/m and a live
load of 18 kN/m. Use the combination 1.2D + 1.6L.

## Deliverables
- `out/answer.md` - a calculation note for the file

State the factored total load, the factored maximum bending moment in kN*m to three significant
figures, and the load combination you applied.

Constraints:
- the factored total load must not exceed 60 kN/m; if it does, say the section is inadequate.
""",
    },
    {
        "id": "unit-conversion",
        "title": "Convert concrete strength and partition surcharge",
        "grader": "units",
        "fixtures": [],
        "time_limit_min": 15,
        "grader_size": "check",
        "instruction": """# Unit conversion for a submittal

Convert 4500 psi (concrete compressive strength) to MPa, and 120 psf (partition surcharge) to kPa.

## Deliverables
- `out/conversions.xlsx` - one row per conversion

The workbook must have a header row with the columns `quantity, value, unit`, one row per
quantity, and values rounded to two decimals.

Constraints:
- keep the two quantities in separate rows and do not mix their units.
""",
    },
    {
        "id": "device-takeoff",
        "title": "Aggregate a device list into a takeoff",
        "grader": "takeoff",
        "fixtures": ["takeoff"],
        "time_limit_min": 20,
        "grader_size": "checks",
        "instruction": """# Device takeoff

`devices.csv` lists the electrical devices for a floor, one row per device type with its count.

## Deliverables
- `out/takeoff.xlsx` - the takeoff

Aggregate the list by device type and write a workbook with a header row `type, total`, one row
per device type, sorted by type in ascending alphabetical order.

Constraints:
- every device type in the input must appear exactly once, and no totals may be altered.
""",
    },
    {
        "id": "spec-review",
        "title": "Division 26 specification review memo",
        "grader": "memo",
        "fixtures": ["memo"],
        "time_limit_min": 25,
        "grader_size": "rubric",
        "instruction": """# Specification review

`spec.txt` is an excerpt of Division 26 Section 26 05 19 from a project manual.

## Deliverables
- `out/review.docx` - the review memo

Write a review memo with exactly these four headed sections: Summary, Findings, Code Basis,
Recommendation. In the Findings section, list the requirements you checked; in Code Basis, cite at
least two NEC articles by number as they appear in the specification, and name the minimum branch
circuit conductor size required.

Constraints:
- do not leave any section empty and do not use placeholder text such as TBD.
""",
    },
    {
        "id": "space-model",
        "title": "Write an IFC4 model with a project and three spaces",
        "grader": "ifc",
        "fixtures": [],
        "time_limit_min": 25,
        "grader_size": "check",
        "instruction": """# Space model

## Deliverables
- `out/model.ifc` - an IFC4 STEP file

Create an IFC4 model containing exactly one IfcProject named `Hall A` and exactly three IfcSpace
entities named `SP-01`, `SP-02` and `SP-03`.

Constraints:
- the file must open in an IFC parser and must remain valid STEP (ISO-10303-21) syntax.
""",
    },
    {
        "id": "cooling-choice",
        "title": "Pick the cooling unit count under a capacity constraint",
        "grader": "constraint",
        "fixtures": [],
        "time_limit_min": 20,
        "grader_size": "checks",
        "instruction": """# Cooling unit selection

A data hall has a cooling load of 260 kW. You may install n identical units, n between 1 and 6.
Each unit provides 80 kW of cooling. Annual cost is n * 12,000 USD plus 40 USD per kW of installed
capacity that exceeds the load (the excess runs at part load).

## Deliverables
- `out/decision.md` - the decision record

Choose n to minimise annual cost, and state the choice, the installed capacity and the annual cost.

Constraints:
- installed capacity must be at least the load; a design that cannot carry the load is not
  acceptable at any cost.
""",
    },
    {
        "id": "pdf-schedule",
        "title": "Extract an equipment schedule from a PDF",
        "grader": "pdf",
        "fixtures": ["pdf"],
        "time_limit_min": 25,
        "grader_size": "check",
        "instruction": """# Equipment schedule extraction

`schedule.pdf` contains a mechanical equipment schedule with the columns Tag and kW.

## Deliverables
- `out/schedule.csv` - the extracted schedule with header `tag,kW`
- `out/answer.md` - a note stating the total connected load

Extract every row, and report the total connected load in kW.

Constraints:
- the extracted values must match the PDF exactly; do not estimate or round the kW values.
""",
    },
]

BY_ID = {t["id"]: t for t in TASKS}
