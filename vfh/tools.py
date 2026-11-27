"""The tool surface the agent may call.

Design rules:

* **Every tool is a deterministic Python function.** No tool asks a model to do
  anything, so a tool result is evidence, not an opinion.
* **Calculations are logged.** `calc` writes each evaluated expression into
  `_vfh/ledger.jsonl`; the verifier later re-evaluates every entry through a
  second, independent path (exact rational arithmetic) and fails the task if the
  numbers disagree. That is what makes "recompute it twice" mechanical.
* **Documents are rendered, not hand-assembled.** `docx_write` takes markdown and
  emits a real .docx (headings, paragraphs, tables); `xlsx_write` takes rows;
  `ifc_write` wraps entity lines in a valid ISO-10303-21 envelope. A small model
  that cannot hand-write OOXML can still ship a valid deliverable.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import logging
import math
import os
import re
import shlex
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("vfh.tools")

MAX_RESULT_CHARS = 12_000
LEDGER = "_vfh/ledger.jsonl"


# --------------------------------------------------------------------------
# unit-aware calculator
# --------------------------------------------------------------------------
_UREG = None


def ureg():
    """A lazily built pint registry with engineering-friendly defaults."""
    global _UREG
    if _UREG is not None:
        return _UREG
    import pint
    u = pint.UnitRegistry()
    # A/E shorthand that pint does not ship, so a model does not have to spell it out
    for definition in (
        "kN_per_m = kilonewton / meter",
        "psf = pound_force / foot ** 2",
        "ksf = 1000 * psf",
        "lf = foot",
        "sf = foot ** 2",
        "sy = yard ** 2",
        "cf = foot ** 3",
        "cy = yard ** 3",
        "plf = pound_force / foot",
        "klf = 1000 * plf",
        "pcf = pound_force / foot ** 3",
        "gpm = gallon / minute",
        "cfm = foot ** 3 / minute",
        "fpm = foot / minute",
        "ton_refrig = 12000 * BTU / hour",
        "ton_ac = 12000 * BTU / hour",
        "mh2o = meter * water_density * g_0",
        "kcmil = 1000 * circular_mil",
    ):
        try:
            u.define(definition)
        except Exception:  # noqa: BLE001 - a duplicate definition is harmless
            pass
    _UREG = u
    return u


SAFE_NAMES = {
    "abs": abs, "min": min, "max": max, "round": round, "sum": sum, "len": len,
    "sqrt": lambda x: x ** 0.5, "float": float, "int": int,
}
IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
# `in` is a Python keyword, so inches must be spelled out before evaluation.
KEYWORD_UNITS = {"in": "inch", "del": "delta", "lambda": "wavelength"}


def normalize_expr(text: str) -> str:
    for word, unit in KEYWORD_UNITS.items():
        text = re.sub(rf"\b{word}\b", unit, text)
    return text


def unit_namespace(u, text: str) -> dict[str, Any]:
    """Namespace with exactly the units this expression mentions and nothing else.

    Walking `dir(registry)` is both slow (pint warns on every attribute) and
    incomplete (prefixes such as `kN` are not enumerable), so the identifiers are
    taken from the expression and each one must resolve to a real parsed unit.
    """
    import pint

    ns: dict[str, Any] = {"__builtins__": {}}
    ns.update(SAFE_NAMES)
    ns.update({"pi": math.pi, "e": math.e})
    unknown: list[str] = []
    for name in set(IDENT.findall(text)):
        if name in ns:
            continue
        try:
            value = getattr(u, name)
        except Exception:  # noqa: BLE001 - not an attribute; try the parser
            try:
                value = u.Unit(name.replace("_", " "))
            except Exception:  # noqa: BLE001
                unknown.append(name)
                continue
        if isinstance(value, (pint.Unit, pint.Quantity)):
            ns[name] = value
        else:
            unknown.append(name)
    if unknown:
        raise ValueError(
            "unknown unit or symbol(s): " + ", ".join(sorted(unknown)[:6])
            + ". Use pint spellings, e.g. kN, m, mm, MPa, psi, psf, ft, in, degC."
        )
    return ns


def calc_value(expr: str) -> Any:
    """Evaluates a unit-carrying expression and returns a pint Quantity.

    Raises ValueError with a readable message on anything unsafe or unparsable.
    """
    import pint
    u = ureg()
    text = normalize_expr((expr or "").strip())
    if not text:
        raise ValueError("empty expression")
    if len(text) > 2000:
        raise ValueError("expression too long")
    if re.search(r"(__|\bimport\b|\bopen\b|\beval\b|\bexec\b|\blambda\b|;)", text):
        raise ValueError("expression contains a forbidden construct")
    ns = unit_namespace(u, text)
    try:
        value = eval(text, ns)  # noqa: S307 - restricted namespace, no builtins
    except ZeroDivisionError as exc:
        raise ValueError(f"division by zero in {text!r}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"cannot evaluate {text!r}: {type(exc).__name__}: {exc}") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float, pint.Quantity)):
        raise ValueError(f"{text!r} did not evaluate to a number or a quantity")
    if isinstance(value, (int, float)):
        return u.Quantity(float(value), "")
    return value


def format_quantity(q: Any) -> str:
    try:
        mag = float(q.magnitude)
    except (TypeError, ValueError, AttributeError):
        return str(q)
    units = str(q.units)
    dims = str(q.dimensionality)
    si = q.to_base_units()
    return (
        f"magnitude={mag:.10g}\nunit={units or 'dimensionless'}\n"
        f"dimension={dims}\nSI={float(si.magnitude):.10g} {si.units}"
    )


# --------------------------------------------------------------------------
# toolbox
# --------------------------------------------------------------------------
@dataclasses.dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict


def _spec(name: str, description: str, props: dict, required: list[str]) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters={"type": "object", "properties": props, "required": required},
    )


class ToolBox:
    """Executes tool calls against one task workspace."""

    def __init__(self, bridge, workdir: str, budget=None) -> None:
        self.bridge = bridge
        self.workdir = workdir
        self.budget = budget
        self.calls: list[dict] = []
        self._handlers: dict[str, Callable[..., str]] = {
            "exec": self.t_exec,
            "read_file": self.t_read_file,
            "write_file": self.t_write_file,
            "list_dir": self.t_list_dir,
            "summarize": self.t_summarize,
            "pdf_text": self.t_pdf_text,
            "pdf_tables": self.t_pdf_tables,
            "xlsx_read": self.t_xlsx_read,
            "xlsx_write": self.t_xlsx_write,
            "docx_read": self.t_docx_read,
            "docx_write": self.t_docx_write,
            "csv_write": self.t_csv_write,
            "ifc_write": self.t_ifc_write,
            "ifc_check": self.t_ifc_check,
            "calc": self.t_calc,
            "ledger": self.t_ledger,
        }

    # ----- schema ---------------------------------------------------------
    @staticmethod
    def specs() -> list[ToolSpec]:
        s = lambda p, r=(): {"type": "string"} if p == "str" else {"type": "array"}  # noqa: E731
        return [
            _spec("exec", "Run a shell command in the task container (bash -c). Returns stdout+stderr and the exit code.",
                  {"cmd": s("str"), "timeout_sec": {"type": "integer"}}, ["cmd"]),
            _spec("read_file", "Read a text file (or a byte range of one). Binary files are summarized instead.",
                  {"path": s("str"), "max_chars": {"type": "integer"}}, ["path"]),
            _spec("write_file", "Write text to a file, creating parent directories.",
                  {"path": s("str"), "content": s("str"), "append": {"type": "boolean"}}, ["path", "content"]),
            _spec("list_dir", "List a directory with sizes and file kinds.",
                  {"path": s("str"), "depth": {"type": "integer"}}, ["path"]),
            _spec("summarize", "Deterministic summary of one file: sheet names and header rows, PDF pages and text head, docx headings, IFC entity counts.",
                  {"path": s("str")}, ["path"]),
            _spec("pdf_text", "Extract text from a PDF, e.g. pages='1-4,9'.",
                  {"path": s("str"), "pages": s("str"), "max_chars": {"type": "integer"}}, ["path"]),
            _spec("pdf_tables", "Extract tables from the first N pages of a PDF as rows.",
                  {"path": s("str"), "pages": {"type": "integer"}}, ["path"]),
            _spec("xlsx_read", "Read rows from a spreadsheet sheet (default: active sheet).",
                  {"path": s("str"), "sheet": s("str"), "max_rows": {"type": "integer"}}, ["path"]),
            _spec("xlsx_write", "Write a spreadsheet from a 2-D array of rows (numbers stay numbers).",
                  {"path": s("str"), "sheet": s("str"), "rows": {"type": "array"}}, ["path", "rows"]),
            _spec("docx_read", "Read a Word document: headings, paragraphs, tables.",
                  {"path": s("str")}, ["path"]),
            _spec("docx_write", "Render markdown (headings, paragraphs, pipe tables, bullet lists) into a .docx.",
                  {"path": s("str"), "markdown": s("str"), "title": s("str")}, ["path", "markdown"]),
            _spec("csv_write", "Write a CSV from a header row and data rows.",
                  {"path": s("str"), "header": {"type": "array"}, "rows": {"type": "array"}}, ["path", "rows"]),
            _spec("ifc_write", "Write an IFC4 STEP file from entity lines the caller supplies; the header/footer and entity numbering are handled here.",
                  {"path": s("str"), "entities": {"type": "array"}, "schema": s("str")}, ["path", "entities"]),
            _spec("ifc_check", "Validate an IFC file: ISO-10303-21 header, entity count, class histogram.",
                  {"path": s("str")}, ["path"]),
            _spec("calc", "Evaluate a unit-carrying expression with pint, e.g. '12.5*kN/m * 6*m'. Every call is logged to the calculation ledger for independent re-checking.",
                  {"name": s("str"), "expr": s("str"), "note": s("str")}, ["expr"]),
            _spec("ledger", "Show the calculation ledger recorded so far.",
                  {}, []),
        ]

    def native_specs(self) -> list[dict]:
        return [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
            for t in self.specs()
        ]

    # ----- dispatch -------------------------------------------------------
    def resolve(self, path: str) -> Path:
        p = Path(str(path))
        if not p.is_absolute():
            p = Path(self.workdir) / p
        return p

    async def call(self, name: str, args: dict) -> str:
        handler = self._handlers.get(name)
        if handler is None:
            known = ", ".join(sorted(self._handlers))
            return f"ERROR: unknown tool {name!r}. Known tools: {known}"
        if self.budget is not None:
            self.budget.charge_exec()
        started = len(self.calls)
        try:
            result = handler(**(args or {}))
            if hasattr(result, "__await__"):
                result = await result
        except TypeError as exc:
            result = f"ERROR: bad arguments for {name}: {exc}"
        except Exception as exc:  # noqa: BLE001 - a tool must never kill the task
            result = f"ERROR: {name} failed: {type(exc).__name__}: {exc}"
        text = str(result)
        if len(text) > MAX_RESULT_CHARS:
            text = text[: MAX_RESULT_CHARS // 2] + "\n…[truncated]…\n" + text[-MAX_RESULT_CHARS // 2 :]
        if self.budget is not None:
            self.budget.usage.tool_bytes += len(text)
        if len(self.calls) == started:
            self.calls.append({"tool": name, "args": args, "result_chars": len(text)})
        return text

    # ----- exec -----------------------------------------------------------
    async def t_exec(self, cmd: str = "", timeout_sec: int = 120, **_: Any) -> str:
        if not cmd.strip():
            return "ERROR: empty command"
        res = await self.bridge.exec(cmd, timeout_sec)
        return res.brief(limit=MAX_RESULT_CHARS // 2)

    # ----- files ----------------------------------------------------------
    def t_read_file(self, path: str = "", max_chars: int = 8000, **_: Any) -> str:
        p = self.resolve(path)
        if not p.exists() or not p.is_file():
            return f"ERROR: no such file {path}"
        kind = self.t_summarize.__self__  # noqa: F841 - keeps linters quiet about unused
        data = p.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = data.decode("latin-1")
            except UnicodeDecodeError:
                return f"binary file ({len(data)} bytes); use summarize/exec instead"
        if len(text) > max_chars:
            return text[:max_chars] + f"\n…[truncated {len(text) - max_chars} chars of {len(text)}]"
        return text

    def t_write_file(self, path: str = "", content: str = "", append: bool = False, **_: Any) -> str:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with open(p, mode, encoding="utf-8", newline="") as fh:
            fh.write(content if isinstance(content, str) else str(content))
        return f"wrote {len(content)} chars to {p}"

    def t_list_dir(self, path: str = ".", depth: int = 2, **_: Any) -> str:
        p = self.resolve(path)
        if not p.exists():
            return f"ERROR: no such directory {path}"
        limit = max(1, min(int(depth), 4))
        out: list[str] = []
        base_depth = len(p.parts)
        for dirpath, dirnames, filenames in os.walk(p):
            here = Path(dirpath)
            depth_here = len(here.parts) - base_depth
            if depth_here >= limit:
                dirnames[:] = []
            dirnames[:] = sorted(d for d in dirnames if d not in {".git", "__pycache__", ".venv", "node_modules"})
            rel = here.relative_to(p)
            if str(rel) != "." and depth_here > 0:
                out.append(f"{rel}/")
            for name in sorted(filenames)[:60]:
                f = here / name
                try:
                    shown = f"{rel}/{name}" if str(rel) != "." else name
                    out.append(f"  {shown}  {f.stat().st_size}B")
                except OSError:
                    continue
            if len(out) > 400:
                out.append("…truncated")
                break
        return "\n".join(out) or "(empty)"

    def t_summarize(self, path: str = "", **_: Any) -> str:
        from . import workspace
        p = self.resolve(path)
        if not p.exists():
            return f"ERROR: no such file {path}"
        s = workspace.summarize(p)
        return json.dumps(s, indent=1)[:MAX_RESULT_CHARS]

    # ----- pdf ------------------------------------------------------------
    def t_pdf_text(self, path: str = "", pages: str = "1-4", max_chars: int = 8000, **_: Any) -> str:
        p = self.resolve(path)
        try:
            from pypdf import PdfReader
        except ImportError:
            return "ERROR: pypdf is not installed"
        reader = PdfReader(str(p))
        idx = _page_range(pages, len(reader.pages))
        text = []
        for i in idx:
            try:
                text.append(f"--- page {i + 1} ---\n" + (reader.pages[i].extract_text() or ""))
            except Exception as exc:  # noqa: BLE001
                text.append(f"--- page {i + 1} --- (extract failed: {exc})")
            if sum(len(t) for t in text) > max_chars:
                break
        out = "\n".join(text)
        return out[:max_chars] + ("…[truncated]" if len(out) > max_chars else "")

    def t_pdf_tables(self, path: str = "", pages: int = 3, **_: Any) -> str:
        p = self.resolve(path)
        try:
            import pdfplumber
        except ImportError:
            return "ERROR: pdfplumber is not installed"
        rows_out: list[str] = []
        with pdfplumber.open(str(p)) as pdf:
            for i, page in enumerate(pdf.pages[: max(1, min(int(pages), 20))]):
                for t in page.extract_tables() or []:
                    rows_out.append(f"--- page {i + 1} table ---")
                    for row in t[:25]:
                        rows_out.append(" | ".join("" if c is None else str(c) for c in row))
        return "\n".join(rows_out)[:MAX_RESULT_CHARS] or "no tables found"

    # ----- spreadsheets ---------------------------------------------------
    def t_xlsx_read(self, path: str = "", sheet: str = "", max_rows: int = 40, **_: Any) -> str:
        p = self.resolve(path)
        from openpyxl import load_workbook
        wb = load_workbook(str(p), data_only=True, read_only=True)
        ws = wb[sheet] if sheet and sheet in wb.sheetnames else wb.active
        lines = [f"sheet={ws.title} sheets={wb.sheetnames}"]
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max(1, min(int(max_rows), 500)):
                lines.append("…")
                break
            lines.append(" | ".join("" if v is None else str(v) for v in row))
        wb.close()
        return "\n".join(lines)[:MAX_RESULT_CHARS]

    def t_xlsx_write(self, path: str = "", rows: Any = None, sheet: str = "Sheet1", **_: Any) -> str:
        from openpyxl import Workbook
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = (sheet or "Sheet1")[:31]
        if isinstance(rows, dict):  # allow {"Sheet2": [[...]]} for multi-sheet output
            first = True
            for name, data in rows.items():
                target = ws if first else wb.create_sheet(title=str(name)[:31])
                first = False
                _fill_sheet(target, data)
        else:
            _fill_sheet(ws, rows or [])
        wb.save(str(p))
        return f"wrote {p} (sheet {ws.title})"

    # ----- documents ------------------------------------------------------
    def t_docx_read(self, path: str = "", **_: Any) -> str:
        import docx
        d = docx.Document(str(self.resolve(path)))
        out = []
        for para in d.paragraphs:
            if para.text.strip():
                style = para.style.name if para.style is not None else ""
                tag = "#" if style.lower().startswith("heading") else ""
                out.append(f"{tag} {para.text.strip()}".strip())
        for ti, table in enumerate(d.tables[:6]):
            out.append(f"[table {ti + 1}] {len(table.rows)}x{len(table.columns)}")
            for row in table.rows[:6]:
                out.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(out)[:MAX_RESULT_CHARS]

    def t_docx_write(self, path: str = "", markdown: str = "", title: str = "", **_: Any) -> str:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        blocks = markdown_to_blocks(markdown or "")
        write_docx(p, blocks, title=title)
        return f"wrote {p}: {len(blocks)} blocks"

    # ----- csv ------------------------------------------------------------
    def t_csv_write(self, path: str = "", rows: Any = None, header: Any = None, **_: Any) -> str:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if header:
                w.writerow(list(header))
            for row in rows or []:
                w.writerow(list(row) if isinstance(row, (list, tuple)) else [row])
        return f"wrote {p}"

    # ----- ifc ------------------------------------------------------------
    def t_ifc_write(self, path: str = "", entities: Any = None, schema: str = "IFC4", **_: Any) -> str:
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = ifc_envelope([step_statement(e, schema or "IFC4") for e in (entities or [])],
                             schema=schema or "IFC4")
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return f"wrote {p}: {len(lines)} entity lines"

    def t_ifc_check(self, path: str = "", **_: Any) -> str:
        from . import workspace
        s = workspace.summarize(self.resolve(path), use_cache=False)
        return json.dumps(s, indent=1)[:MAX_RESULT_CHARS]

    # ----- calculation ledger --------------------------------------------
    def t_calc(self, name: str = "", expr: str = "", note: str = "", **_: Any) -> str:
        q = calc_value(expr)
        text = format_quantity(q)
        entry = {"name": name or expr[:60], "expr": expr, "note": note,
                 "magnitude": float(q.magnitude), "units": str(q.units), "dimension": str(q.dimensionality)}
        self._append_ledger(entry)
        return text

    def _append_ledger(self, entry: dict) -> None:
        p = Path(self.workdir) / LEDGER
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

    def t_ledger(self, **_: Any) -> str:
        p = Path(self.workdir) / LEDGER
        if not p.exists():
            return "(ledger empty)"
        lines = p.read_text(encoding="utf-8").splitlines()
        return "\n".join(f"{i + 1}. {l}" for i, l in enumerate(lines[-60:]))


def _fill_sheet(ws, data) -> None:
    for row in data or []:
        ws.append([_cell(v) for v in (row if isinstance(row, (list, tuple)) else [row])])


def _cell(v):
    if isinstance(v, str):
        s = v.strip()
        try:
            return int(s) if re.fullmatch(r"-?\d+", s) else float(s) if re.fullmatch(r"-?\d*\.\d+(?:[eE][-+]?\d+)?", s) else v
        except ValueError:
            return v
    return v


def _page_range(spec: str, total: int) -> list[int]:
    out: list[int] = []
    for part in str(spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            try:
                lo, hi = int(a), int(b)
            except ValueError:
                continue
            out.extend(i - 1 for i in range(lo, hi + 1) if 1 <= i <= total)
        else:
            try:
                i = int(part)
            except ValueError:
                continue
            if 1 <= i <= total:
                out.append(i - 1)
    return out[:40] or list(range(min(4, total)))


# --------------------------------------------------------------------------
# markdown -> docx
# --------------------------------------------------------------------------
def markdown_to_blocks(md: str) -> list[dict]:
    """Parses the markdown subset a memo needs: headings, bullets, tables, text."""
    blocks: list[dict] = []
    lines = (md or "").replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            blocks.append({"type": "heading", "level": len(m.group(1)), "text": m.group(2).strip()})
            i += 1
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:-]+\|", lines[i + 1]):
            table: list[list[str]] = []
            header = [c.strip() for c in line.strip().strip("|").split("|")]
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                table.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            blocks.append({"type": "table", "header": header, "rows": table})
            continue
        if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", line):
            items: list[str] = []
            while i < len(lines) and re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", lines[i]):
                items.append(re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", lines[i]).strip())
                i += 1
            blocks.append({"type": "bullets", "items": items})
            continue
        para: list[str] = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,4}\s|\s*\||\s*(?:[-*•]|\d+[.)])\s+)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        blocks.append({"type": "paragraph", "text": " ".join(para)})
    return blocks


def write_docx(path, blocks: list[dict], title: str = "") -> None:
    import docx
    from docx.shared import Pt

    d = docx.Document()
    style = d.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    if title:
        d.add_heading(title, level=0)
    for b in blocks:
        if b["type"] == "heading":
            d.add_heading(b["text"], level=min(4, max(1, b["level"])))
        elif b["type"] == "paragraph":
            d.add_paragraph(b["text"])
        elif b["type"] == "bullets":
            for item in b["items"]:
                d.add_paragraph(item, style="List Bullet")
        elif b["type"] == "table":
            header = b.get("header") or []
            rows = b.get("rows") or []
            width = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
            if width == 0:
                continue
            t = d.add_table(rows=1, cols=width)
            t.style = "Table Grid"
            for j in range(width):
                t.rows[0].cells[j].text = header[j] if j < len(header) else ""
            for row in rows:
                cells = t.add_row().cells
                for j in range(width):
                    cells[j].text = row[j] if j < len(row) else ""
    d.save(str(path))


# --------------------------------------------------------------------------
# ifc envelope
# --------------------------------------------------------------------------
def step_value(value: Any) -> str:
    if value is None:
        return "$"
    if isinstance(value, bool):
        return ".T." if value else ".F."
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "(" + ",".join(step_value(v) for v in value) + ")"
    text = str(value)
    if text == "$" or text.startswith("#") or text.startswith("."):
        return text
    return "'" + text.replace("'", "''") + "'"


def _arity(entity: str, schema: str) -> int:
    """Number of attributes the schema declares, so short dicts can be padded."""
    try:
        import ifcopenshell.ifcopenshell_wrapper as w
        return int(w.schema_by_name(schema).declaration_by_name(entity).attribute_count())
    except Exception:  # noqa: BLE001 - best effort; a short list still parses
        return 0


def step_statement(spec: Any, schema: str = "IFC4") -> str:
    """Turns a dict or a raw string into one STEP entity statement."""
    if isinstance(spec, str):
        return spec.strip().rstrip(";")
    if not isinstance(spec, dict):
        raise ValueError(f"entity must be a dict or a string, got {type(spec).__name__}")
    entity = str(spec.get("type") or spec.get("entity") or "").strip().upper()
    if not entity:
        raise ValueError("entity dict needs a 'type', e.g. {'type': 'IFCPROJECT', ...}")
    if not entity.startswith("IFC"):
        entity = "IFC" + entity
    args = spec.get("args")
    if args is None:
        args = [v for k, v in spec.items() if k not in {"type", "entity", "args", "comment"}]
    args = list(args)
    total = _arity(entity, schema)
    if total > len(args):
        args += [None] * (total - len(args))
    return f"{entity}(" + ",".join(step_value(a) for a in args) + ")"


def ifc_envelope(entity_lines: list[str], schema: str = "IFC4") -> list[str]:
    """Wraps caller-supplied entity statements into a valid STEP physical file."""
    out = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
        "FILE_NAME('model.ifc','2026-01-01T00:00:00',('harness'),('harness'),"
        "'vfh-ifc-writer','vfh','');",
        f"FILE_SCHEMA(('{schema}'));",
        "ENDSEC;",
        "DATA;",
    ]
    for i, line in enumerate(entity_lines, start=1):
        text = line.strip().rstrip(";")
        if not text:
            continue
        if not text.startswith("#"):
            text = f"#{i}={text}"
        out.append(text + ";")
    out += ["ENDSEC;", "END-ISO-10303-21;"]
    return out
