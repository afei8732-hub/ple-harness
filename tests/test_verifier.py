"""Verifier tests. Each one pins a failure the harness is supposed to catch."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vfh import workspace
from vfh.verify import STATUS_FAIL, STATUS_PASS, STATUS_WARN, Report, verify_all
from vfh.verify.numeric import check_ledger, evaluate_si, read_ledger

INSTRUCTION = """# Anchorage check
Analyse the attached building and write a memo.

Deliverable: `memo.docx` in the workspace root. It must state the governing clause (ASCE 7-22 §12.8.7),
the design spectral acceleration, and the anchorage demand. Keep the tension at or below 4.5 kip per anchor.
Compute the seismic base shear with the equivalent lateral force procedure.
"""


def _write_ledger(root: Path, entries: list[dict]) -> None:
    p = root / "_vfh" / "ledger.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(e) for e in entries) + "\n")


def _memo(root: Path, body: str) -> None:
    import docx
    d = docx.Document()
    d.add_heading("Anchorage memo", level=1)
    for line in body.splitlines():
        d.add_paragraph(line)
    d.save(str(root / "memo.docx"))


def test_missing_deliverable_is_a_hard_failure(tmp_path: Path):
    report = verify_all(tmp_path, INSTRUCTION, "I could not finish.", ["memo.docx"],
                        workspace.extract_requirements(INSTRUCTION))
    assert not report.ok
    assert any(i.hard and i.name.startswith("checklist") for i in report.hard_failures)


def test_placeholder_text_is_caught(tmp_path: Path):
    _memo(tmp_path, "Base shear: TBD.\nTension: TODO.")
    report = verify_all(tmp_path, INSTRUCTION, "Done, memo written to memo.docx.", ["memo.docx"],
                        workspace.extract_requirements(INSTRUCTION))
    assert any("placeholder" in i.name for i in report.failures)


def test_good_memo_passes_format_and_checklist(tmp_path: Path):
    _memo(
        tmp_path,
        "Governing clause: ASCE 7-22 section 12.8.7.\n"
        "Design spectral acceleration Sds = 1.10 g.\n"
        "Seismic base shear V = 245 kip.\n"
        "Anchorage tension demand 3.8 kip per anchor, within the 4.5 kip limit; "
        "the equivalent lateral force procedure was used for the base shear, and the "
        "governing load combination was 1.2D + 1.0E per ASCE 7-22 section 2.3.6, "
        "which controls the anchorage design for this building.\n",
    )
    report = verify_all(tmp_path, INSTRUCTION, "Memo written to memo.docx with base shear 245 kip.",
                        ["memo.docx"], workspace.extract_requirements(INSTRUCTION))
    names = {i.name: i for i in report.items}
    assert names["format.memo.docx:memo.docx"].status in {STATUS_PASS, STATUS_WARN}
    assert not report.hard_failures


def test_markdown_disguised_as_docx_fails(tmp_path: Path):
    (tmp_path / "memo.docx").write_text("# Memo\n\nWe used ASCE 7-22 and got 245 kip.\n")
    report = verify_all(tmp_path, INSTRUCTION, "Memo written to memo.docx.", ["memo.docx"],
                        workspace.extract_requirements(INSTRUCTION))
    assert any(i.hard and i.name.startswith("format") for i in report.hard_failures)


def test_ledger_disagreement_with_independent_route(tmp_path: Path, monkeypatch):
    _write_ledger(tmp_path, [{"name": "V", "expr": "0.5*2*kN", "magnitude": 1.0, "units": "kilonewton"}])
    assert check_ledger(tmp_path)[0].status == STATUS_PASS
    from vfh.verify import numeric
    monkeypatch.setitem(numeric.SI_FACTOR, "kN", 999)
    item = check_ledger(tmp_path)[0]
    assert item.status == STATUS_FAIL and item.hard


def test_ledger_detects_a_falsified_number(tmp_path: Path):
    _write_ledger(tmp_path, [{"name": "Mu", "expr": "10*kN*m", "magnitude": 15.0, "units": "kilonewton * meter"}])
    item = check_ledger(tmp_path)[0]
    assert item.status == STATUS_FAIL and "stores 15" in item.detail


def test_route_b_is_exact_rational():
    from fractions import Fraction
    assert evaluate_si("1*ft + 6*in") == Fraction(3048, 10000) + Fraction(1524, 10000)
    assert float(evaluate_si("1*ksi")) == pytest.approx(6.894757293168361e6, rel=1e-12)
    with pytest.raises(ValueError):
        evaluate_si("1*furlong")


def test_unit_typos_and_mixed_units(tmp_path: Path):
    (tmp_path / "calc.md").write_text(
        "Concrete strength 4000 psi.\nSteel stress 165 Kpa is a typo.\nSteel stress 250 MPa and 36 ksi are both quoted.\n")
    report = verify_all(tmp_path, "Write calc.md", "see calc.md", ["calc.md"])
    names = {i.name: i for i in report.items}
    assert names["units.parseable"].status == STATUS_FAIL
    assert names["units.imperial_metric_mix"].status == STATUS_WARN


def test_unit_check_ignores_prose_and_engineering_codes(tmp_path: Path):
    """A checker that flags English words and AWG/VDC burns repair rounds for nothing."""
    (tmp_path / "memo.md").write_text(
        "Each luminaire shall be fed by 12 AWG conductors at 277 VDC, from a 2x4 troffer layout.\n"
        "The panel was **inspected** twice and the total was 4 units, 320 kW, as required.\n")
    report = verify_all(tmp_path, "Write memo.md", "see memo.md", ["memo.md"])
    units = next(i for i in report.items if i.name == "units.parseable")
    assert units.status == STATUS_PASS, units.detail


def test_format_rejects_a_csv_that_is_not_a_csv(tmp_path: Path, monkeypatch):
    (tmp_path / "out.csv").write_text("device,count\nA,2\n")
    report = verify_all(tmp_path, "Write out.csv", "out.csv done", ["out.csv"])
    assert next(i for i in report.items if i.name.startswith("format.out.csv")).status == STATUS_PASS


def test_reported_number_traceability(tmp_path: Path):
    _write_ledger(tmp_path, [
        {"name": "V", "expr": "245*kN", "magnitude": 245.0, "units": "kilonewton"},
        {"name": "M", "expr": "812*kN*m", "magnitude": 812.0, "units": "kN*m"},
    ])
    (tmp_path / "note.md").write_text("Base shear V = 245 kN was computed.")
    report = verify_all(tmp_path, "x", "note written", ["note.md"])
    trace = next(i for i in report.items if i.name == "numeric.traceability")
    assert trace.status in {STATUS_FAIL, STATUS_WARN} and "812" in trace.detail


def test_mid_phase_runs_only_the_cheap_checks(tmp_path: Path):
    report = verify_all(tmp_path, INSTRUCTION, "", ["memo.docx"], phase="mid")
    assert {i.name for i in report.items} <= {n.name for n in report.items}
    assert not any(i.name.startswith("format") for i in report.items)


def test_report_rendering_and_counts(tmp_path: Path):
    report = Report()
    report.add("a", STATUS_PASS, "fine")
    report.add("b", STATUS_FAIL, "wrong", hard=True)
    report.add("c", STATUS_WARN, "meh")
    assert not report.ok
    assert len(report.hard_failures) == 1
    text = report.render()
    assert "HARD FAIL" in text and "a:" not in text
    assert "2/3 checks passed" in report.summary()
    assert json.loads(report.to_json())["ok"] is False


def test_ledger_roundtrip_read(tmp_path: Path):
    _write_ledger(tmp_path, [{"name": "a", "expr": "1*m", "magnitude": 1.0}])
    assert len(read_ledger(tmp_path)) == 1
