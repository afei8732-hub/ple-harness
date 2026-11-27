"""Numeric self-checking: every logged calculation is recomputed by a second,
independent route.

Route A is pint: it parses units, does dimensional analysis, returns a Quantity.
Route B shares nothing with pint - it is a hand-written SI factor table plus
`sympy.Rational` arithmetic, so a result can only agree if the arithmetic *and*
the unit factors are both right. That is what "recompute the key numbers twice by
independent routes" means concretely, and it catches the two mistakes small models
actually make: a slip in the arithmetic, and a factor-of-1000 unit error.

`check_reported_numbers` closes the loop in the other direction: a number that was
computed but never written into a deliverable is worth nothing to the grader.
"""

from __future__ import annotations

import json
import math
import re
from fractions import Fraction
from pathlib import Path
from typing import Iterable

from .base import STATUS_FAIL, STATUS_PASS, STATUS_SKIP, STATUS_WARN, CheckItem
from .checklist import resolve

# SI factors, written out by hand on purpose: route B must not borrow pint's tables.
SI_FACTOR = {
    "m": 1, "mm": Fraction(1, 1000), "cm": Fraction(1, 100), "km": 1000,
    "inch": Fraction(254, 10000), "ft": Fraction(3048, 10000), "yd": Fraction(9144, 10000),
    "mi": Fraction(1609344, 1000), "micron": Fraction(1, 1000000),
    "N": 1, "kN": 1000, "MN": 1000000, "lbf": Fraction(44482216152605, 10 ** 13),
    "kip": Fraction(44482216152605, 10 ** 10), "kgf": Fraction(980665, 100000),
    "kg": 1, "g": Fraction(1, 1000), "tonne": 1000, "lb": Fraction(45359237, 10 ** 8),
    "s": 1, "min": 60, "hr": 3600, "h": 3600, "day": 86400, "ms": Fraction(1, 1000),
    "Pa": 1, "kPa": 1000, "MPa": 1000000, "GPa": 10 ** 9,
    "psi": Fraction(6894757293168361, 10 ** 12), "psf": Fraction(47880258980, 10 ** 9),
    "ksf": Fraction(47880258980336, 10 ** 9), "bar": 100000, "atm": 101325,
    "J": 1, "kJ": 1000, "MJ": 1000000, "kWh": 3600000, "BTU": Fraction(1055055852620, 10 ** 9),
    "W": 1, "kW": 1000, "MW": 1000000, "hp": Fraction(745699871582, 10 ** 9),
    "L": Fraction(1, 1000), "gal": Fraction(3785411784, 10 ** 12),
    "A": 1, "mA": Fraction(1, 1000), "V": 1, "kV": 1000, "ohm": 1, "C": 1, "Ah": 3600,
    "kg_per_m3": 1, "deg": math.pi / 180, "rad": 1,
    "lf": Fraction(3048, 10000), "sf": Fraction(3048 ** 2, 10 ** 8),
    "sy": Fraction(9144 ** 2, 10 ** 8), "cf": Fraction(3048 ** 3, 10 ** 12),
    "cy": Fraction(9144 ** 3, 10 ** 12), "ksi": Fraction(6894757293168361, 10 ** 9),
    "plf": Fraction(44482216152605, 10 ** 13) / Fraction(3048, 10000),
    "klf": 1000 * Fraction(44482216152605, 10 ** 13) / Fraction(3048, 10000),
    "pcf": Fraction(44482216152605, 10 ** 13) / Fraction(3048 ** 3, 10 ** 12),
    "gpm": Fraction(3785411784, 10 ** 12) / 60,
    "cfm": Fraction(3048 ** 3, 10 ** 12) / 60,
    "fpm": Fraction(3048, 10000) / 60,
    "rpm": 2 * math.pi / 60,
}
_FUNCS = {
    "sqrt": lambda x: Fraction(float(x) ** 0.5).limit_denominator(10 ** 12),
    "abs": abs, "min": min, "max": max, "round": round,
}
FUNCS = _FUNCS
NUMBER_START = re.compile(r"\d")


def _tokens(expr: str) -> list[str]:
    return re.findall(r"[A-Za-z_][A-Za-z_0-9]*|\d+\.\d*(?:[eE][-+]?\d+)?|\d*\.\d+(?:[eE][-+]?\d+)?|\d+(?:[eE][-+]?\d+)?|\*\*|[-+*/(),]", expr)


def evaluate_si(expr: str) -> Fraction:
    """Route B: exact rational evaluation with hand-written SI factors.

    The expression is rebuilt as Python source in which every literal and every
    unit factor is written as ``Fraction(n, d)``, so ``/`` stays exact division
    rather than float division. Nothing from pint is involved.
    """
    from ..tools import normalize_expr

    toks = _tokens(normalize_expr(expr))
    if not toks:
        raise ValueError("nothing to evaluate")
    out: list[str] = []
    for tok in toks:
        if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", tok):
            if tok in SI_FACTOR:
                factor = SI_FACTOR[tok]
                if not isinstance(factor, Fraction):
                    factor = Fraction(factor).limit_denominator(10 ** 15)
                out.append(f"Fraction({factor.numerator}, {factor.denominator})")
            elif tok in _FUNCS:
                out.append(tok)
            elif tok in {"pi", "PI"}:
                p = Fraction(math.pi).limit_denominator(10 ** 12)
                out.append(f"Fraction({p.numerator}, {p.denominator})")
            elif tok in {"e", "E"}:
                e = Fraction(math.e).limit_denominator(10 ** 12)
                out.append(f"Fraction({e.numerator}, {e.denominator})")
            else:
                raise ValueError(f"unknown unit or symbol {tok!r} in route B")
        elif tok in {"**", "(", ")", ",", "+", "-", "*", "/"}:
            out.append(tok)
        else:
            try:
                frac = Fraction(tok)
            except (ValueError, ZeroDivisionError) as exc:
                raise ValueError(f"bad number {tok!r}: {exc}") from exc
            out.append(f"Fraction({frac.numerator}, {frac.denominator})")
    ns = {"__builtins__": {}, "Fraction": Fraction, **_FUNCS}
    try:
        value = eval(" ".join(out), ns)  # noqa: S307 - tokens are whitelisted
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"route B could not evaluate: {type(exc).__name__}: {exc}") from exc
    if isinstance(value, bool) or not isinstance(value, (int, Fraction)):
        raise ValueError(f"route B did not produce an exact number (got {type(value).__name__})")
    return Fraction(value)


def ledger_path(root: Path) -> Path:
    return root / "_vfh" / "ledger.jsonl"


def read_ledger(root: Path) -> list[dict]:
    p = ledger_path(root)
    if not p.exists():
        return []
    entries: list[dict] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("expr"):
            entries.append(obj)
    return entries


def _rel_diff(a: float, b: float) -> float:
    if a == b:
        return 0.0
    denom = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / denom


def check_ledger(root: Path, tol: float = 1e-6) -> list[CheckItem]:
    entries = read_ledger(root)
    if not entries:
        return [CheckItem(
            "numeric.ledger", STATUS_SKIP,
            "no calculation ledger: either the task needed no calculation or the "
            "agent skipped `calc`, which the plan phase asks for",
        )]
    from ..tools import calc_value

    bad: list[str] = []
    unknown: list[str] = []
    tampered: list[str] = []
    nonfinite: list[str] = []
    for e in entries:
        expr = str(e.get("expr") or "")
        try:
            q = calc_value(expr)
            a = float(q.to_base_units().magnitude)
            own = float(q.magnitude)
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{expr!r}: route A failed ({type(exc).__name__}: {exc})")
            continue
        if not math.isfinite(a):
            nonfinite.append(f"{expr!r} -> {a}")
            continue
        try:
            b = float(evaluate_si(expr))
        except ValueError as exc:
            if "unknown unit or symbol" in str(exc) or "route B could not" in str(exc):
                unknown.append(f"{expr!r} ({exc})")
                continue
            bad.append(f"{expr!r}: route B failed ({exc})")
            continue
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{expr!r}: route B failed ({exc})")
            continue
        try:
            logged = float(e.get("magnitude"))
        except (TypeError, ValueError):
            logged = own
        if _rel_diff(logged, own) > 1e-9:
            tampered.append(
                f"{expr!r}: the ledger stores {logged:.10g} but recomputes to {own:.10g} "
                f"in the expression's own unit"
            )
            continue
        if _rel_diff(a, b) > tol:
            bad.append(f"{expr!r}: route A {a:.10g} vs route B {b:.10g} (rel {_rel_diff(a, b):.2e})")
    if tampered:
        bad.extend(tampered)
    items = [CheckItem(
        "numeric.ledger_recompute",
        STATUS_FAIL if bad else STATUS_PASS,
        ("disagreements: " + " | ".join(bad[:5])) if bad else
        f"{len(entries)} logged calculations agree across pint and exact-rational routes",
        hard=bool(bad),
    )]
    if unknown and not bad:
        items.append(CheckItem("numeric.route_b_coverage", STATUS_WARN,
                               f"{len(unknown)} expression(s) outside the exact-rational table: "
                               + "; ".join(unknown[:3]), hard=False))
    if nonfinite:
        items.append(CheckItem("numeric.finite", STATUS_FAIL,
                               "non-finite results: " + ", ".join(nonfinite[:4]), hard=True))
    return items


def _numbers_in_text(text: str) -> set[str]:
    return set(re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text or ""))


def _formats(value: float) -> set[str]:
    out = set()
    for digits in (3, 4, 5, 6):
        out.add(f"{value:.{digits}g}")
        out.add(f"{value:.{max(0, digits - 1)}f}".rstrip("0").rstrip("."))
    out.add(str(int(value)) if float(value).is_integer() else "")
    return {o for o in out if o and o not in {"-", "0"}}


def check_reported_numbers(root: Path, deliverables: Iterable[str]) -> list[CheckItem]:
    entries = read_ledger(root)
    if not entries:
        return []
    blob_parts: list[str] = []
    for path in deliverables:
        target = resolve(root, path)
        if target is None:
            continue
        files = [target] if target.is_file() else [p for p in target.rglob("*") if p.is_file()]
        for f in files[:200]:
            if f.suffix.lower() in {".csv", ".md", ".txt", ".json", ".py", ".tsv", ".html"}:
                try:
                    blob_parts.append(f.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    blob = "\n".join(blob_parts)
    if not blob.strip():
        return []
    present = _numbers_in_text(blob)
    missing: list[str] = []
    for e in entries:
        try:
            mag = float(e.get("magnitude"))
        except (TypeError, ValueError):
            continue
        if mag == 0 or not math.isfinite(mag):
            continue
        if not (_formats(mag) & present):
            missing.append(f"{e.get('name') or e.get('expr')} = {mag:.6g} {e.get('units') or ''}".strip())
    ratio = 1 - len(missing) / max(1, len(entries))
    status = STATUS_PASS if ratio >= 0.8 else (STATUS_WARN if ratio >= 0.5 else STATUS_FAIL)
    return [CheckItem(
        "numeric.traceability", status,
        f"{ratio:.0%} of logged results appear in a deliverable"
        + (f"; not reported: {'; '.join(missing[:4])}" if missing else ""),
        hard=False,
    )]
