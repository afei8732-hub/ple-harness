"""Deliverable format validation.

A task's grader opens the deliverable with a real parser. A file with the right
name and the wrong bytes scores zero, and that is the cheapest failure to prevent:
every format used by the dev set (xlsx, docx, pdf, csv, py, zip, ifc) is opened
here with its real library, and magic bytes are compared against the extension so
that a markdown file renamed to `.docx` is caught before delivery.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from pathlib import Path

from .base import STATUS_FAIL, STATUS_PASS, STATUS_SKIP, STATUS_WARN, CheckItem
from .checklist import resolve

MAGIC = {
    ".xlsx": (b"PK\x03\x04", b"PK\x05\x06"),
    ".docx": (b"PK\x03\x04", b"PK\x05\x06"),
    ".zip": (b"PK\x03\x04", b"PK\x05\x06"),
    ".pdf": (b"%PDF",),
    ".png": (b"\x89PNG",),
    ".json": (b"{", b"["),
    ".csv": (b"",),
}
MIN_TEXT = 80


def _magic_ok(path: Path) -> tuple[bool, str]:
    suffix = path.suffix.lower()
    want = MAGIC.get(suffix)
    if not want:
        return True, ""
    try:
        head = path.read_bytes()[:16]
    except OSError as exc:
        return False, f"unreadable: {exc}"
    if any(head.startswith(w) for w in want if w):
        return True, ""
    text_hint = head.decode("utf-8", "replace")[:12]
    return False, f"first bytes {text_hint!r} do not match {suffix}"


def _check_xlsx(path: Path) -> tuple[str, str]:
    from openpyxl import load_workbook
    wb = load_workbook(str(path), data_only=True)
    sheets = wb.sheetnames
    populated = 0
    problems: list[str] = []
    for ws in wb.worksheets:
        rows = [r for r in ws.iter_rows(values_only=True)]
        cells = sum(1 for r in rows for v in r if v not in (None, ""))
        if cells:
            populated += 1
        header = next((r for r in rows if any(v not in (None, "") for v in r)), ())
        if cells and sum(1 for v in header if v not in (None, "")) < 2:
            problems.append(f"sheet {ws.title!r} has a header row with <2 labels")
    wb.close()
    if not populated:
        return STATUS_FAIL, f"{len(sheets)} sheets, none populated"
    if problems:
        return STATUS_WARN, "; ".join(problems[:3])
    return STATUS_PASS, f"{len(sheets)} sheets ({', '.join(sheets[:5])}), {populated} populated"


def _check_docx(path: Path) -> tuple[str, str]:
    import docx
    d = docx.Document(str(path))
    paras = [p.text.strip() for p in d.paragraphs if p.text.strip()]
    heads = [p.text.strip() for p in d.paragraphs
             if p.style is not None and p.style.name.lower().startswith("heading") and p.text.strip()]
    chars = sum(len(p) for p in paras) + sum(len(c.text) for t in d.tables for row in t.rows for c in row.cells)
    if chars < MIN_TEXT:
        return STATUS_FAIL, f"only {chars} chars of text"
    if not heads:
        return STATUS_WARN, f"{chars} chars, {len(d.tables)} tables, but no headings"
    return STATUS_PASS, f"{chars} chars, {len(heads)} headings, {len(d.tables)} tables"


def _check_pdf(path: Path) -> tuple[str, str]:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = len(reader.pages)
    text = ""
    for page in reader.pages[:5]:
        try:
            text += page.extract_text() or ""
        except Exception:  # noqa: BLE001
            continue
    if pages == 0:
        return STATUS_FAIL, "no pages"
    if len(text.strip()) < 40:
        return STATUS_WARN, f"{pages} pages, almost no extractable text (scanned?)"
    return STATUS_PASS, f"{pages} pages, {len(text)} chars extractable"


def _check_csv(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return STATUS_FAIL, "empty"
    widths = {len(r) for r in rows if r}
    if len(widths) > 1:
        return STATUS_WARN, f"{len(rows)} rows, ragged widths {sorted(widths)[:5]}"
    if len(rows) < 2:
        return STATUS_WARN, "header only"
    return STATUS_PASS, f"{len(rows)} rows x {widths.pop() if widths else 0} cols"


def _check_python(path: Path) -> tuple[str, str]:
    src = path.read_text(encoding="utf-8", errors="replace")
    try:
        compile(src, str(path), "exec")
    except SyntaxError as exc:
        return STATUS_FAIL, f"syntax error line {exc.lineno}: {exc.msg}"
    if len(src.strip()) < 40:
        return STATUS_WARN, "compiles but is nearly empty"
    return STATUS_PASS, f"{len(src.splitlines())} lines compile"


def _check_text(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text.strip()) < MIN_TEXT:
        return STATUS_FAIL, f"{len(text.strip())} chars"
    return STATUS_PASS, f"{len(text)} chars"


def _check_json(path: Path) -> tuple[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        return STATUS_FAIL, f"invalid JSON: {exc.msg} line {exc.lineno}"
    n = len(data) if hasattr(data, "__len__") else 1
    return STATUS_PASS, f"valid JSON, {n} top-level entries"


def _check_zip(path: Path) -> tuple[str, str]:
    with zipfile.ZipFile(path) as zf:
        bad = zf.testzip()
        names = zf.namelist()
    if bad:
        return STATUS_FAIL, f"corrupt member {bad}"
    interesting = [n for n in names if Path(n).suffix.lower() in {".xlsx", ".docx", ".pdf", ".csv", ".py", ".ifc", ".md"}]
    return STATUS_PASS, f"{len(names)} entries ({len(interesting)} deliverable files)"


def _check_ifc(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    if "ISO-10303-21" not in text[:200]:
        return STATUS_FAIL, "no ISO-10303-21 header"
    if "END-ISO-10303-21" not in text[-500:]:
        return STATUS_FAIL, "no END-ISO-10303-21 trailer"
    entities = sum(1 for line in text.splitlines() if line.startswith("#") and "=" in line)
    if entities < 10:
        return STATUS_WARN, f"only {entities} entity statements"
    return STATUS_PASS, f"{entities} entity statements"


VALIDATORS = {
    ".xlsx": _check_xlsx, ".xlsm": _check_xlsx,
    ".docx": _check_docx,
    ".pdf": _check_pdf,
    ".csv": _check_csv, ".tsv": _check_csv,
    ".py": _check_python,
    ".md": _check_text, ".txt": _check_text, ".mdx": _check_text,
    ".json": _check_json,
    ".zip": _check_zip,
    ".ifc": _check_ifc,
}


def check_format(root: Path, deliverables: list[str]) -> list[CheckItem]:
    items: list[CheckItem] = []
    for path in deliverables:
        target = resolve(root, path)
        name = f"format.{Path(str(path).rstrip('/')).name or path}"
        if target is None:
            items.append(CheckItem(name, STATUS_FAIL, f"{path} not found", hard=True))
            continue
        files: list[Path]
        if target.is_dir():
            files = [p for p in sorted(target.rglob("*")) if p.is_file()]
            if not files:
                items.append(CheckItem(name, STATUS_FAIL, "directory is empty", hard=True))
                continue
        else:
            files = [target]
        for f in files[:12]:
            if f.stat().st_size == 0:
                items.append(CheckItem(f"{name}:{f.name}", STATUS_FAIL, "zero bytes", hard=True))
                continue
            ok, detail = _magic_ok(f)
            if not ok:
                items.append(CheckItem(f"{name}:{f.name}", STATUS_FAIL, detail, hard=True))
                continue
            validator = VALIDATORS.get(f.suffix.lower())
            if validator is None:
                items.append(CheckItem(f"{name}:{f.name}", STATUS_SKIP,
                                       f"{f.suffix or 'no extension'}, {f.stat().st_size} bytes"))
                continue
            try:
                status, note = validator(f)
            except Exception as exc:  # noqa: BLE001 - a broken file is the finding
                status, note = STATUS_FAIL, f"{type(exc).__name__}: {exc}"[:300]
            items.append(CheckItem(f"{name}:{f.name}", status, note,
                                   hard=status == STATUS_FAIL and status != STATUS_SKIP))
    return items
