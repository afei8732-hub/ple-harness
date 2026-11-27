"""Unit hygiene in the written deliverable.

Two failure modes that a judge model never catches but an engineer does:

1. a unit that does not exist (`Kpa`, `kNm`, `MM`, `ft^2/sec` written as prose) -
   the number is right, the deliverable is not;
2. an imperial/metric mix inside one statement (`1850 psi ... 12.8 MPa`), which in
   a US-practice package reads as two different quantities.

Both are checked with pint against the same registry the calculator uses, so the
check sees exactly the unit vocabulary the harness produced its numbers with.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from .base import STATUS_FAIL, STATUS_PASS, STATUS_SKIP, STATUS_WARN, CheckItem
from .checklist import document_text, resolve

UNIT_TOKEN = re.compile(
    r"(?<![\w.])(-?\d[\d,]*(?:\.\d+)?)\s*(?:°|deg)?\s*"
    r"([A-Za-zµμ°][A-Za-z0-9µμ°^*/·.*\-]{0,18})"
)
STRIP_TRAILING = re.compile(r"[.,;:)*_`\"']+$")
# Codes that are legitimate in an A/E package but are not pint units
KNOWN_CODES = {
    "AWG", "VDC", "VAC", "MBH", "EER", "SEER", "HSPF", "COP", "RH", "KCMIL",
    "PSF", "PSI", "LF", "SF", "SY", "CF", "CY", "PLF", "KLF", "PCF", "GPM",
    "CFM", "FPM", "RPM",
}
# LaTeX wrappers are common in agent output and would otherwise hide units
LATEX = re.compile(r"\\(?:text|mathrm|mathbf|mathit)\s*\{([^{}]*)\}")
LATEX_MARKS = re.compile(r"\\(?:,|;|!|quad|qquad|left|right|cdot|times)|\$\$?")
PROSE = {
    "section", "sections", "case", "table", "figure", "article", "clause", "part", "step", "steps",
    "phase", "note", "item", "row", "column", "page", "percent", "year", "years", "month", "week",
    "day", "hour", "minute", "second", "times", "each", "per", "and", "for", "the", "value",
    "values", "total", "ratio", "number", "count", "units", "unit", "level", "grade", "type",
    "to", "of", "in", "at", "is", "be", "as", "by", "or", "on", "no", "if", "so", "we", "it",
    "were", "was", "are", "may", "per", "all", "any", "not", "and", "the", "shall", "must",
}
SUGGEST = {
    "Kpa": "kPa", "kpa": "kPa", "KPa": "kPa", "Mpa": "MPa", "mpa": "MPa",
    "kn": "kN", "KN": "kN", "Nm": "N*m", "kNm": "kN*m", "Knm": "kN*m",
    "mm2": "mm**2", "m2": "m**2", "m3": "m**3", "cm2": "cm**2",
    "MPa2": "MPa**2", "fpm": "ft/min", "gpm": "gal/min", "cfm": "ft**3/min",
    "MM": "mm", "IN": "in", "FT": "ft", "PSI": "psi", "PSF": "psf",
}
METRIC = {"Pa", "kPa", "MPa", "GPa", "N", "kN", "MN", "mm", "m", "cm", "km", "kg", "g"}
IMPERIAL = {
    "psi", "psf", "ksf", "ksi", "ft", "in", "inch", "yd", "mi", "lbf", "kip", "lb", "gal", "BTU",
    "plf", "klf", "pcf", "gpm", "cfm", "fpm", "mph", "hp", "sf", "lf", "cy", "sy", "cf",
}
TEXT_EXT = {".md", ".txt", ".csv", ".py", ".json", ".tsv", ".html"}


def _clean_line(line: str) -> str:
    line = LATEX.sub(r"\1", line or "")
    return LATEX_MARKS.sub(" ", line)


SHAPE = re.compile(r"^[xX]\d")  # "2x4", "4x8": dimensions, not units


def _suspicious(token: str) -> bool:
    """Only unit-shaped tokens are treated as units, so prose is not flagged."""
    low = token.lower()
    if low in PROSE or len(token) > 8 or SHAPE.match(token):
        return False
    return len(token) <= 4 or any(ch in token for ch in "^*/\u00b7") or low in {k.lower() for k in SUGGEST}


def _unit_ok(token: str) -> tuple[bool, str]:
    from ..tools import ureg
    u = ureg()
    cleaned = STRIP_TRAILING.sub("", token).replace("·", "*").replace("^", "**").replace("μ", "u")
    cleaned = cleaned.strip(" .;:)")
    if not cleaned or cleaned.lower() in {"x", "ea", "nos", "no", "qty", "total", "each", "off"}:
        return True, ""
    if cleaned.upper() in KNOWN_CODES:
        return True, ""
    try:
        u.Unit(cleaned)
        return True, ""
    except Exception:  # noqa: BLE001 - unknown unit is the finding
        pass
    suggestion = SUGGEST.get(cleaned) or SUGGEST.get(cleaned.lower())
    if suggestion:
        try:
            u.Unit(suggestion)
            return False, f"{cleaned!r} should be {suggestion!r}"
        except Exception:  # noqa: BLE001
            return False, f"{cleaned!r} is not a unit"
    return False, f"{cleaned!r} is not a unit"


def _texts(root: Path, deliverables: Iterable[str], budget: int = 300_000) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    used = 0
    for path in deliverables:
        target = resolve(root, path)
        if target is None:
            continue
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for f in files[:200]:
            if f.suffix.lower() not in TEXT_EXT | {".docx", ".xlsx", ".pdf"}:
                continue
            text = document_text(f)
            if not text:
                continue
            out.append((str(f), text))
            used += len(text)
            if used > budget:
                return out
    return out


def check_units(root: Path, deliverables: Iterable[str]) -> list[CheckItem]:
    texts = _texts(root, deliverables)
    if not texts:
        return [CheckItem("units.parseable", STATUS_SKIP, "no text deliverable to scan")]

    bad: dict[str, str] = {}
    mixed: list[str] = []
    checked = 0
    for path, text in texts:
        for line_no, line in enumerate(text.splitlines(), start=1):
            line = _clean_line(line)
            toks = UNIT_TOKEN.findall(line)
            line_units: set[str] = set()
            for _, raw in toks:
                token = STRIP_TRAILING.sub("", raw)
                if not token or not re.search(r"[A-Za-z]", token):
                    continue
                if not _suspicious(token):
                    continue
                checked += 1
                ok, why = _unit_ok(token)
                if not ok:
                    bad.setdefault(why, f"{Path(path).name}:{line_no}")
                    continue
                base = token.replace("·", "*").split("*")[0].split("/")[0].split("^")[0]
                if base in METRIC:
                    line_units.add("metric")
                elif base in IMPERIAL:
                    line_units.add("imperial")
            if {"metric", "imperial"} <= line_units:
                # a parenthesised or `=`-joined second unit is a conversion, not a mix
                if any(mark in line for mark in ("=", "\u2248", "~", "(")):
                    continue
                mixed.append(f"{Path(path).name}:{line_no}: {line.strip()[:110]}")

    items: list[CheckItem] = []
    if bad:
        detail = "; ".join(f"{k} (first at {v})" for k, v in list(bad.items())[:6])
        items.append(CheckItem("units.parseable", STATUS_FAIL, detail, hard=False))
    else:
        items.append(CheckItem("units.parseable", STATUS_PASS,
                               f"{checked} unit-shaped tokens recognised, none misspelled"))
    if mixed:
        items.append(CheckItem(
            "units.imperial_metric_mix", STATUS_WARN,
            f"{len(mixed)} lines mix metric and imperial outside a conversion, e.g. {mixed[0]}",
        ))
    else:
        items.append(CheckItem("units.imperial_metric_mix", STATUS_PASS, "no mixed-unit statement"))
    return items
