"""Workspace indexing: turn a task folder into a cheap, model-readable index.

The dev tasks ship tens of megabytes of drawings, spreadsheets, specs and solver
scripts. A harness that reads them through tool calls pays for every byte twice
(once as a tool result, once as context). This module builds a *deterministic*
summary of every file - sheet names, column headers, page count, headings, entity
counts, a short text preview - and caches it under `/tmp/vfh-cache`, keyed by
path + size + mtime + a hash of the head. The agent then gets one compact index
in the first prompt and asks for specific files only when a summary is not
enough. That is the single largest token saving in the harness.

Nothing here calls a model, so it is fast, free, and testable.
"""

from __future__ import annotations

import csv
import dataclasses
import hashlib
import io
import json
import logging
import os
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Iterator

log = logging.getLogger("vfh.workspace")

SKIP_DIRS = {
    ".git", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".cache",
    ".pytest_cache", ".mypy_cache", ".idea", ".vscode", ".config", "site-packages",
}
SKIP_NAMES = {"Thumbs.db", ".DS_Store"}
TEXT_EXT = {
    ".txt", ".md", ".rst", ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".log", ".py", ".sh", ".sql", ".xml", ".html", ".tex", ".m", ".r",
}
KIND_BY_EXT = {
    ".pdf": "pdf", ".xlsx": "spreadsheet", ".xlsm": "spreadsheet", ".xls": "spreadsheet",
    ".csv": "csv", ".tsv": "csv", ".docx": "document", ".doc": "document",
    ".ifc": "ifc", ".ifcxml": "ifc", ".rvt": "bim", ".dwg": "cad", ".dxf": "cad",
    ".zip": "archive", ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".svg": "image", ".tif": "image", ".tiff": "image", ".gif": "image",
    ".py": "code", ".js": "code", ".m": "code", ".ipynb": "notebook",
    ".xlsb": "spreadsheet", ".numbers": "spreadsheet", ".eml": "email", ".msg": "email",
}
CACHE_ROOT = Path(os.environ.get("VFH_CACHE", "/tmp/vfh-cache"))
MAX_INDEX_BYTES = 64_000


def classify(path: str | Path) -> str:
    return KIND_BY_EXT.get(Path(path).suffix.lower(), "text" if Path(path).suffix.lower() in TEXT_EXT else "other")


@dataclasses.dataclass
class FileEntry:
    rel: str
    abs: str
    size: int
    kind: str

    @property
    def name(self) -> str:
        return Path(self.rel).name


def _walk(root: Path, max_files: int) -> Iterator[FileEntry]:
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name in SKIP_NAMES:
                continue
            full = Path(dirpath) / name
            try:
                if not full.is_file() or full.is_symlink():
                    continue
                size = full.stat().st_size
            except OSError:
                continue
            count += 1
            if count > max_files:
                return
            yield FileEntry(
                rel=str(full.relative_to(root)).replace(os.sep, "/"),
                abs=str(full),
                size=size,
                kind=classify(full),
            )


def scan(root: str | Path, max_files: int = 4000) -> list[FileEntry]:
    rootp = Path(root)
    if not rootp.exists():
        return []
    return list(_walk(rootp, max_files))


# --------------------------------------------------------------------------
# deterministic per-file summaries
# --------------------------------------------------------------------------
def _key(path: Path, size: int) -> str:
    h = hashlib.sha256()
    h.update(str(path).encode())
    h.update(str(size).encode())
    try:
        h.update(str(int(path.stat().st_mtime)).encode())
        with open(path, "rb") as fh:
            h.update(fh.read(4096))
    except OSError:
        pass
    return h.hexdigest()[:32]


def _text_preview(path: Path, limit: int = 1200) -> str:
    try:
        raw = path.read_bytes()[: limit * 4]
    except OSError:
        return ""
    for enc in ("utf-8", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return ""
    text = text.replace("\x00", "")
    return text[:limit]


def _pdf_summary(path: Path) -> dict:
    try:
        from pypdf import PdfReader  # local import: only pay for it when a PDF shows up
        reader = PdfReader(str(path))
        pages = len(reader.pages)
        head = ""
        for page in reader.pages[:3]:
            try:
                head += (page.extract_text() or "") + "\n"
            except Exception:  # noqa: BLE001 - a broken page must not stop the scan
                continue
        outline: list[str] = []
        try:
            def walk(items, depth=0):
                for item in items:
                    if isinstance(item, list):
                        walk(item, depth + 1)
                    elif len(outline) < 40:
                        outline.append("  " * depth + str(getattr(item, "title", item)))
            walk(reader.outline or [])
        except Exception:  # noqa: BLE001
            pass
        return {"pages": pages, "text_head": _squash(head, 1400), "outline": outline}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"pdf read failed: {type(exc).__name__}"}


def _squash(text: str, limit: int) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text).strip()
    return text[:limit]


def _xlsx_summary(path: Path) -> dict:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(str(path), read_only=True, data_only=True)
        sheets = {}
        for ws in wb.worksheets[:8]:
            rows: list[list[str]] = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 4:
                    break
                rows.append(["" if v is None else str(v)[:40] for v in row[:14]])
            sheets[ws.title] = {
                "dims": f"{ws.max_row or 0}x{ws.max_column or 0}",
                "head": rows,
            }
        names = [ws.title for ws in wb.worksheets]
        wb.close()
        return {"sheets": names, "preview": sheets}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"xlsx read failed: {type(exc).__name__}"}


def _docx_summary(path: Path) -> dict:
    try:
        import docx
        d = docx.Document(str(path))
        heads = [p.text.strip() for p in d.paragraphs if p.style.name.lower().startswith("heading") and p.text.strip()]
        body = [p.text.strip() for p in d.paragraphs if p.text.strip()][:12]
        tables = len(d.tables)
        return {"headings": heads[:40], "paragraphs": body, "tables": tables}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"docx read failed: {type(exc).__name__}"}


def _csv_summary(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
            sample = fh.read(8192)
        rows = list(csv.reader(io.StringIO(sample)))
        return {"rows_in_sample": len(rows), "header": rows[0][:20] if rows else [],
                "first_rows": rows[1:4]}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"csv read failed: {type(exc).__name__}"}


def _ifc_summary(path: Path) -> dict:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4000)
        if "ISO-10303-21" not in head:
            return {"error": "no ISO-10303-21 header (not an IFC STEP file)"}
        counts: dict[str, int] = {}
        total = 0
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("#") and "=" in line:
                    total += 1
                    m = re.match(r"#\d+\s*=\s*([A-Z0-9_]+)\(", line)
                    if m:
                        counts[m.group(1)] = counts.get(m.group(1), 0) + 1
        top = sorted(counts.items(), key=lambda kv: -kv[1])[:18]
        return {"entities": total, "top_classes": top}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"ifc read failed: {type(exc).__name__}"}


def _zip_summary(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        return {"entries": len(names), "names": names[:40]}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"zip read failed: {type(exc).__name__}"}


def summarize(path: str | Path, use_cache: bool = True) -> dict:
    """A deterministic summary of one file. Cached under VFH_CACHE."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return {"error": "missing"}
    key = _key(p, size)
    cache_file = CACHE_ROOT / f"{key}.json"
    if use_cache:
        try:
            cached = json.loads(cache_file.read_text())
            cached["cache"] = str(cache_file)
            return cached
        except (OSError, json.JSONDecodeError):
            pass
    kind = classify(p)
    summary: dict[str, Any] = {"kind": kind, "size": size}
    if kind == "pdf":
        summary.update(_pdf_summary(p))
    elif kind == "spreadsheet":
        summary.update(_xlsx_summary(p))
    elif kind == "document":
        summary.update(_docx_summary(p))
    elif kind == "csv":
        summary.update(_csv_summary(p))
    elif kind == "ifc":
        summary.update(_ifc_summary(p))
    elif kind == "archive":
        summary.update(_zip_summary(p))
    elif kind in {"text", "code", "notebook"}:
        summary["text_head"] = _squash(_text_preview(p), 1200)
    else:
        summary["note"] = "binary or unsupported preview"
    if use_cache:
        try:
            CACHE_ROOT.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(summary))
            summary["cache"] = str(cache_file)
        except OSError:
            pass
    return summary


def clear_cache() -> None:
    shutil.rmtree(CACHE_ROOT, ignore_errors=True)


# --------------------------------------------------------------------------
# index rendering + deliverable checklist
# --------------------------------------------------------------------------
def render_index(entries: list[FileEntry], summaries: dict[str, dict], max_bytes: int = MAX_INDEX_BYTES) -> str:
    """Compact, tree-shaped listing with a one-or-two line summary per file."""
    lines: list[str] = []
    shown = 0
    for e in entries:
        s = summaries.get(e.rel, {})
        bits = [f"{e.kind}, {e.size}B"]
        if "pages" in s:
            bits.append(f"{s['pages']}p")
        if "sheets" in s:
            bits.append("sheets=" + ",".join(map(str, s["sheets"][:6])))
        if "header" in s and s["header"]:
            bits.append("cols=" + ",".join(s["header"][:8]))
        if "entities" in s:
            bits.append(f"{s['entities']} entities")
        if "entries" in s and isinstance(s.get("entries"), int):
            bits.append(f"{s['entries']} entries")
        if "headings" in s and s["headings"]:
            bits.append("headings=" + " | ".join(s["headings"][:5])[:120])
        line = f"- {e.rel} ({'; '.join(bits)})"
        lines.append(line)
        preview = s.get("text_head")
        if preview and e.kind in {"text", "code"} and len(preview) > 40:
            first = _squash(preview, 220).replace("\n", " ⏎ ")
            lines.append(f"    ↳ {first}")
        shown += len(line)
        if shown > max_bytes:
            lines.append(f"- … {len(entries)} files total, index truncated")
            break
    return "\n".join(lines)


EXT = r"(?:py|csv|xlsx|xlsm|docx|pdf|md|json|jsonl|ifc|zip|txt|png|svg|yaml|yml)"
DELIVERABLE_SECTION = re.compile(
    r"^\s*#*\s*(?:deliverables?|outputs?|submission|files? to (?:write|produce)|what to (?:submit|deliver))\b",
    re.I,
)
DELIVERABLE_PATTERNS = [
    re.compile(r"(?:save|write|store|place|put|output|deliver|submit|export|produce|create)[^.\n]{0,80}?(?<![\w])((?:/|\./)[\w./\-*]+\.(?:py|csv|xlsx|docx|pdf|md|json|ifc|zip|txt|png|svg|yaml))", re.I),
    re.compile(r"(?<![\w])((?:/|\./)[\w./\-*]+\.(?:py|csv|xlsx|docx|pdf|md|json|ifc|zip|txt|png|svg|yaml))", re.I),
]
REQUIREMENT_START = re.compile(
    r"^\s*(?:[-*•]|\d+[.)]|[A-Z][a-z]+ \d+[.)])\s+", re.M
)


BARE_NAME = re.compile(rf"[\w.\-]+/{EXT}\b|\b[\w\-]+\." + EXT + r"\b", re.I)
TICKED = re.compile(rf"`([\w./\-]+\.{EXT})`", re.I)
WRITTEN = re.compile(
    rf"(?:save|write|store|place|put|output|deliver|submit|export|produce|create|return)"
    rf"[^.\n]{{0,40}}?\b([\w\-]+\.{EXT})\b",
    re.I,
)


def _deliverable_sections(text: str) -> list[str]:
    """Lines inside a heading that announces the deliverables.

    Bare filenames in the body of the instruction are ambiguous - `spec.docx` may
    be an input - but inside a "Deliverables" section they are exactly what the
    grader will open, and getting one wrong is a zero.
    """
    out: list[str] = []
    inside = False
    level = 0
    for line in (text or "").splitlines():
        heading = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if heading:
            if DELIVERABLE_SECTION.match(line.strip()):
                inside, level = True, len(heading.group(1))
                continue
            if inside and len(heading.group(1)) <= level:
                inside = False
            continue
        if inside:
            out.append(line)
    return out


def declared_deliverables(text: str) -> set[str]:
    """Paths the task names inside a deliverables section: those it must produce."""
    out: set[str] = set()
    for line in _deliverable_sections(text or ""):
        for m in BARE_NAME.finditer(line):
            out.add(m.group(0))
        for m in TICKED.finditer(line):
            out.add(m.group(1))
    return {p[2:] if p.startswith("./") else p for p in out}


def extract_paths(text: str, limit: int = 40) -> list[str]:
    text = text or ""
    seen: list[str] = []

    def add(value: str) -> None:
        value = value.strip().rstrip(".,;)")
        if value.startswith("./"):
            value = value[2:]
        if not value or value in seen or len(seen) >= limit:
            return
        # a bare name that is the tail of a path we already have is the same file
        if "/" not in value and any(existing.endswith("/" + value) for existing in seen):
            return
        seen.append(value)

    for pattern in DELIVERABLE_PATTERNS:
        for m in pattern.finditer(text):
            add(m.group(1))
    for m in TICKED.finditer(text):
        add(m.group(1))
    for m in WRITTEN.finditer(text):
        add(m.group(1))
    for line in _deliverable_sections(text):
        for m in BARE_NAME.finditer(line):
            add(m.group(0))
    return seen


def extract_requirements(instruction: str, limit: int = 60) -> list[str]:
    """Bullet/numbered lines of the instruction, deduplicated, trimmed.

    These become the checklist the agent must tick off before it may send
    `done`; the same list drives the deterministic `checklist` verifier.
    """
    out: list[str] = []
    for line in (instruction or "").splitlines():
        if not REQUIREMENT_START.match(line):
            continue
        item = REQUIREMENT_START.sub("", line).strip()
        if 8 <= len(item) <= 400 and item not in out:
            out.append(item)
        if len(out) >= limit:
            break
    return out


def extract_constraints(instruction: str, limit: int = 30) -> list[str]:
    """Lines that read like hard constraints (shall / must / never / maximum)."""
    keys = ("shall", "must", "do not", "don't", "never", "at least", "at most", "not exceed",
            "maximum", "minimum", "required", "required to", "prohibited", "within")
    out: list[str] = []
    for line in (instruction or "").splitlines():
        low = line.lower()
        if len(line) < 15 or len(line) > 400:
            continue
        if any(k in low for k in keys) and line.strip() not in out:
            out.append(line.strip())
        if len(out) >= limit:
            break
    return out
