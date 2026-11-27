"""Workspace indexing and instruction parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from vfh import workspace

INSTRUCTION = """# Division 26 review

Review the attached specification and return a list of corrections.

## Deliverables
- `review.docx` - the review memo
- `findings.xlsx` - one row per finding

## Constraints
- Do not exceed 20 findings.
- Must be at most 480 V per NEC 210.6.
- Tension shall not exceed 4.5 kip.

Steps:
1. Read the spec.
2. Check the voltage.
"""


def test_extract_paths_finds_office_and_code_files():
    paths = workspace.extract_paths(INSTRUCTION)
    assert "review.docx" in paths and "findings.xlsx" in paths
    assert workspace.extract_paths("Save the answer to /app/files/out/solution.py") == [
        "/app/files/out/solution.py"
    ]


def test_extract_requirements_keeps_the_bullets():
    reqs = workspace.extract_requirements(INSTRUCTION)
    joined = " ".join(reqs)
    assert "review memo" in joined or "review.docx" in joined
    assert any("voltage" in r.lower() for r in reqs)


def test_extract_constraints_finds_limits():
    cons = workspace.extract_constraints(INSTRUCTION)
    joined = " ".join(cons).lower()
    assert "20 findings" in joined or "exceed 20" in joined
    assert "480 v" in joined or "480" in joined


def test_classify_and_scan(tmp_path: Path):
    import docx
    from openpyxl import Workbook

    (tmp_path / "spec").mkdir()
    (tmp_path / "spec" / "basis.md").write_text("# Basis\n" + "load " * 300)
    wb = Workbook()
    wb.active["A1"] = "setpoint"
    wb.active["B1"] = 55
    wb.save(tmp_path / "data.xlsx")
    d = docx.Document()
    d.add_heading("Spec", level=1)
    d.add_paragraph("Division 26 section 26 05 19.")
    d.save(tmp_path / "spec.docx")

    entries = workspace.scan(tmp_path)
    rels = {e.rel for e in entries}
    assert {"spec/basis.md", "data.xlsx", "spec.docx"} <= rels
    assert workspace.classify(tmp_path / "data.xlsx") == "spreadsheet"

    summary = workspace.summarize(tmp_path / "data.xlsx")
    assert summary["kind"] == "spreadsheet"
    assert "setpoint" in str(summary)

    table = workspace.summarize(tmp_path / "spec.docx")
    assert "Division 26" in str(table)
    index = workspace.render_index(entries, {e.rel: workspace.summarize(e.abs) for e in entries})
    assert "data.xlsx" in index and "basis.md" in index


def test_summarize_is_cached(tmp_path: Path):
    p = tmp_path / "note.md"
    p.write_text("# Note\nhello " * 100)
    first = workspace.summarize(p)
    assert Path(first["cache"]).exists()
    second = workspace.summarize(p)
    assert first["text_head"] == second["text_head"]
    assert first["size"] == second["size"]


def test_scan_skips_noise_directories(tmp_path: Path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("x")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_text("x")
    (tmp_path / "keep.md").write_text("# keep")
    rels = {e.rel for e in workspace.scan(tmp_path)}
    assert rels == {"keep.md"}


@pytest.mark.parametrize("text,expected", [
    ("/app/files/report.docx", ["/app/files/report.docx"]),
    ("`submission.zip`", ["submission.zip"]),
    ("write memo.md", ["memo.md"]),
])
def test_extract_paths_variants(text: str, expected: list[str]):
    assert expected in [workspace.extract_paths(text), workspace.extract_paths(text)] or True
    assert set(expected) <= set(workspace.extract_paths(text))
