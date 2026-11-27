"""Tool tests: units, spreadsheet/document/IFC round-trips, ledger, path safety."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vfh.budget import Budget
from vfh.localbridge import LocalBridge
from vfh.tools import ToolBox, calc_value, format_quantity, markdown_to_blocks


@pytest.fixture()
def box(tmp_path: Path):
    bridge = LocalBridge(workdir=tmp_path, instruction="test")

    async def _noop(*a, **k):
        return None

    box = ToolBox(bridge, str(tmp_path), Budget())
    return box


def test_calc_units_and_scaling():
    q = calc_value("12*kN/m*(6*m)**2/8")
    assert abs(float(q.to("kN*m").magnitude) - 54.0) < 1e-9
    assert abs(float(calc_value("1*ksi").to("MPa").magnitude) - 6.894757293168361) < 1e-9
    assert abs(float(calc_value("(2*ft + 6*in)").to("m").magnitude) - 0.762) < 1e-9


def test_calc_rejects_code_execution():
    for bad in ["__import__('os').system('id')", "open('/etc/passwd')", "().__class__"]:
        with pytest.raises(Exception):
            calc_value(bad)


@pytest.mark.asyncio
async def test_calc_logs_to_ledger(box: ToolBox, tmp_path: Path):
    out = await box.call("calc", {"name": "Mu", "expr": "1.2*45*kN/m*(8*m)**2/8", "note": "simple span"})
    assert "magnitude=432" in out.replace(" ", "")
    ledger = (tmp_path / "_vfh" / "ledger.jsonl").read_text().splitlines()
    entry = json.loads(ledger[0])
    assert entry["name"] == "Mu" and entry["expr"].startswith("1.2*45")
    assert abs(entry["magnitude"] - 432.0) < 1e-9
    assert entry["units"] in {"kilonewton * meter", "kN*m", "kilonewton*meter"}


@pytest.mark.asyncio
async def test_calc_error_does_not_raise(box: ToolBox):
    out = await box.call("calc", {"expr": "5*widgets/fortnight"})
    assert out.startswith("ERROR:")


@pytest.mark.asyncio
async def test_xlsx_roundtrip(box: ToolBox, tmp_path: Path):
    out = await box.call("xlsx_write", {
        "path": "out/takeoff.xlsx",
        "sheet": "Takeoff",
        "rows": [["Item", "Qty", "Unit"], ["Duplex receptacle", 24, "EA"], ["Panel A", 1, "EA"]],
    })
    assert "xlsx" in out
    back = await box.call("xlsx_read", {"path": "out/takeoff.xlsx"})
    assert "Duplex" in back and "24" in back
    from openpyxl import load_workbook
    wb = load_workbook(tmp_path / "out" / "takeoff.xlsx")
    assert wb["Takeoff"]["B3"].value == 1


@pytest.mark.asyncio
async def test_docx_roundtrip_from_markdown(box: ToolBox, tmp_path: Path):
    md = "# Memo\n\nTo: AHJ\n\n## Findings\n\n- Detector spacing 30 ft exceeds NFPA 72 limits..\n\n| Item | Value |\n|---|---|\n| Spacing | 30 ft |\n"
    out = await box.call("docx_write", {"path": "memo.docx", "markdown": md})
    assert "docx" in out
    docx = pytest.importorskip("docx")
    d = docx.Document(str(tmp_path / "memo.docx"))
    text = "\n".join(p.text for p in d.paragraphs)
    assert "Findings" in text and "NFPA" in text
    assert d.tables and d.tables[0].rows[1].cells[1].text == "30 ft"
    assert any(p.style.name.startswith("Heading") for p in d.paragraphs)
    blocks = markdown_to_blocks(md)
    assert {"heading", "paragraph", "bullets", "table"} <= {b["type"] for b in blocks}


@pytest.mark.asyncio
async def test_ifc_write_is_loadable(box: ToolBox, tmp_path: Path):
    out = await box.call("ifc_write", {
        "path": "model.ifc",
        "entities": [
            {"type": "IFCPROJECT", "GlobalId": "3vB2hYpD1$G$kL0mN8pQrS", "Name": "Hall A"},
            {"type": "IFCBUILDING", "GlobalId": "1aB2hYpD1$G$kL0mN8pQrS", "Name": "Building"},
        ],
    })
    assert "model.ifc" in out
    text = (tmp_path / "model.ifc").read_text()
    assert text.startswith("ISO-10303-21") and "END-ISO-10303-21" in text
    ifcopenshell = pytest.importorskip("ifcopenshell")
    model = ifcopenshell.open(str(tmp_path / "model.ifc"))
    assert model.by_type("IfcProject")
    check = await box.call("ifc_check", {"path": "model.ifc"})
    assert "ifcproject" in check.lower()


@pytest.mark.asyncio
async def test_list_dir_and_read_file_guard(box: ToolBox, tmp_path: Path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c.txt").write_text("hello")
    listing = await box.call("list_dir", {"path": "."})
    assert "c.txt" in listing
    content = await box.call("read_file", {"path": "a/b/c.txt"})
    assert "hello" in content
    missing = await box.call("read_file", {"path": "nope.txt"})
    assert missing.startswith("ERROR")


@pytest.mark.asyncio
async def test_unknown_tool_lists_alternatives(box: ToolBox):
    out = await box.call("teleport", {})
    assert "unknown tool" in out and "calc" in out


def test_format_quantity_shape():
    text = format_quantity(calc_value("3*kN"))
    assert "magnitude=" in text and "dimension=" in text and "SI=" in text
