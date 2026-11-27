"""Checklist and completeness checks.

The failure this prevents is the expensive one: an agent that does good work and
delivers half of it. Every dev task lists what it wants, and a judge-model rubric
reads the deliverable for the sections it asked about, so completeness is worth
real points.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from .base import STATUS_FAIL, STATUS_PASS, STATUS_SKIP, STATUS_WARN, CheckItem

PLACEHOLDERS = (
    "TODO", "TBD", "FIXME", "XXX", "LOREM IPSUM", "PLACEHOLDER", "[INSERT", "<INSERT",
    "…TBD", "N/A - not computed", "TO BE DETERMINED", "TO BE COMPLETED",
)
STOPWORDS = set(
    """a an the and or of to in for on with by as at from is are be been being must shall should
    will would can may not no than that this these those it its if then when where which per each
    any all into within under over using use used provide include includes including such other
    also more most less least same both either neither neither do does did done has have had
    file files document documents task project please make sure ensure clearly""".split()
)
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{2,}")
READABLE = {".txt", ".md", ".csv", ".json", ".py", ".tsv", ".yaml", ".yml", ".xml", ".tex"}


def resolve(root: Path, path: str) -> Path | None:
    """Resolves a deliverable path from the task text against the workspace."""
    p = Path(str(path).strip())
    if p.exists():
        return p
    if p.is_absolute():
        rel = str(p).lstrip("/")
        for prefix in ("app/", "files/", "app/files/", "filesystem/", "workspace/"):
            if rel.startswith(prefix):
                cand = root / rel[len(prefix):]
                if cand.exists():
                    return cand
        cand = root / rel
        return cand if cand.exists() else None
    cand = root / rel if (rel := str(p)) else None
    return cand if cand and cand.exists() else None


def _readable_texts(root: Path, paths: list[str], budget: int = 400_000) -> str:
    chunks: list[str] = []
    used = 0
    for path in paths:
        target = resolve(root, path)
        if target is None:
            continue
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for f in files[:400]:
            text = document_text(f)
            if text is None:
                continue
            chunks.append(text[:120_000])
            used += len(chunks[-1])
            if used > budget:
                return "\n".join(chunks)
    return "\n".join(chunks)


def document_text(path: Path) -> str | None:
    """Text of a deliverable, including the binary office formats.

    Reading only plain text would make every check blind to `.docx` and `.xlsx`
    deliverables, which is half the dev set, so those are unwrapped too.
    """
    suffix = path.suffix.lower()
    if suffix in READABLE:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    try:
        if suffix == ".docx":
            import docx
            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            parts += [c.text for t in d.tables for row in t.rows for c in row.cells]
            return "\n".join(parts)
        if suffix in {".xlsx", ".xlsm"}:
            from openpyxl import load_workbook
            wb = load_workbook(str(path), data_only=True, read_only=True)
            parts = []
            for ws in wb.worksheets:
                for row in ws.iter_rows(values_only=True):
                    parts.append(" ".join("" if v is None else str(v) for v in row))
            wb.close()
            return "\n".join(parts)
        if suffix == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            return "\n".join((pg.extract_text() or "") for pg in reader.pages[:30])
    except Exception:  # noqa: BLE001 - an unreadable deliverable is caught by check_format
        return None
    return None


FILE_TOKEN = re.compile(r"[\w./-]+\.(?:xlsx|docx|pdf|csv|md|txt|json|ifc|py|zip|png|tsv)", re.I)


def content_words(text: str) -> set[str]:
    """Content words only: paths and file names are not requirements, they are targets."""
    text = FILE_TOKEN.sub(" ", text or "")
    return {w.lower() for w in WORD.findall(text) if w.lower() not in STOPWORDS}


def check_checklist(
    root: Path,
    instruction: str,
    deliverables: list[str],
    final_message: str,
    requirements: list[str],
) -> list[CheckItem]:
    items: list[CheckItem] = []

    # 1. deliverables exist and are non-empty -- a hard failure
    if not deliverables:
        items.append(CheckItem(
            "checklist.deliverables_declared", STATUS_WARN,
            "the task text did not yield an explicit deliverable path; "
            "the harness will fall back to the working directory",
        ))
    missing: list[str] = []
    empty: list[str] = []
    found: list[str] = []
    for path in deliverables:
        target = resolve(root, path)
        if target is None:
            missing.append(str(path))
            continue
        if target.is_file():
            if target.stat().st_size == 0:
                empty.append(str(path))
            else:
                found.append(str(path))
        else:
            files = [p for p in target.rglob("*") if p.is_file() and p.stat().st_size > 0]
            if files:
                found.append(f"{path} ({len(files)} files)")
            else:
                empty.append(str(path))
    if deliverables:
        if missing or empty:
            items.append(CheckItem(
                "checklist.deliverables_exist", STATUS_FAIL,
                "missing: " + ", ".join(missing + empty) + "; present: " + (", ".join(found) or "none"),
                hard=True,
            ))
        else:
            items.append(CheckItem("checklist.deliverables_exist", STATUS_PASS, ", ".join(found)))
    else:
        any_file = [p for p in root.rglob("*") if p.is_file() and p.stat().st_size > 0]
        items.append(CheckItem(
            "checklist.workspace_not_empty",
            STATUS_PASS if any_file else STATUS_FAIL,
            f"{len(any_file)} non-empty files in the workspace", hard=not any_file,
        ))

    # 2. no placeholders left behind
    blob = _readable_texts(root, deliverables) + "\n" + (final_message or "")
    hits = sorted({m for m in PLACEHOLDERS if m.lower() in blob.lower()})
    items.append(CheckItem(
        "checklist.no_placeholders",
        STATUS_FAIL if hits else STATUS_PASS,
        ("unfinished markers found: " + ", ".join(hits)) if hits else "no placeholder markers",
        hard=bool(hits),
    ))

    # 3. the final message has to carry the answer, not just "done"
    msg = (final_message or "").strip()
    if len(msg) < 40:
        items.append(CheckItem("checklist.final_message", STATUS_FAIL,
                               f"final message is {len(msg)} chars; the grader reads it", hard=False))
    else:
        named = [p for p in deliverables if Path(str(p).rstrip("/")).name and
                 Path(str(p).rstrip("/")).name.lower() in msg.lower()]
        items.append(CheckItem(
            "checklist.final_message", STATUS_PASS,
            f"{len(msg)} chars" + (f", names {len(named)} deliverable(s)" if named else
                                   ", names no deliverable path"),
        ))

    # 4. coverage of the instruction's bullet requirements
    if requirements:
        asked = content_words(" ".join(requirements))
        have = content_words(blob)
        covered = {w for w in asked if w in have}
        ratio = len(covered) / max(1, len(asked))
        uncovered = sorted(asked - covered)[:12]
        status = STATUS_PASS if ratio >= 0.55 else STATUS_WARN
        items.append(CheckItem(
            "checklist.requirement_coverage", status,
            f"{ratio:.0%} of requirement terms appear in the deliverables"
            + (f"; missing terms: {', '.join(uncovered)}" if uncovered else ""),
        ))
    else:
        items.append(CheckItem("checklist.requirement_coverage", STATUS_SKIP,
                               "the instruction has no bullet/numbered requirements"))
    return items


def check_numeric_constraints(deliverables_text: str, constraints: list[str]) -> list[CheckItem]:
    """Every numeric limit stated in the task must be echoed somewhere.

    Cheap proxy for "did you actually respect the limit": if the task says
    `not exceed 2500 psf` and neither the deliverable nor the final message
    contains that number, the design most likely never checked it.
    """
    items: list[CheckItem] = []
    number = re.compile(r"(\d[\d,]*\.?\d*)")
    text = deliverables_text or ""
    absent: list[str] = []
    for line in constraints or []:
        nums = [n.replace(",", "") for n in number.findall(line)]
        if not nums:
            continue
        if not any(n in text for n in nums):
            absent.append(line[:120])
    if constraints:
        items.append(CheckItem(
            "checklist.numeric_constraints",
            STATUS_FAIL if absent else STATUS_PASS,
            ("evidence missing for: " + " | ".join(absent[:4])) if absent else "all numeric limits echoed",
            hard=False,
        ))
    return items


def matches_any(name: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in patterns)
