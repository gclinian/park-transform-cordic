"""Markdown table rendering shared by the cycle, waveform and workload tables."""
from __future__ import annotations

from typing import Sequence


def table(headers: Sequence[str], rows: Sequence[Sequence[str]],
          right: Sequence[bool] | None = None) -> str:
    """A GitHub Markdown table; ``right`` marks right-aligned (numeric) columns."""
    right = list(right) if right is not None else [False] * len(headers)
    if len(right) != len(headers) or any(len(r) != len(headers) for r in rows):
        raise ValueError("every row needs one cell per header")
    rule = ["---:" if r else "---" for r in right]
    lines = [headers, rule, *rows]
    return "\n".join("| " + " | ".join(str(c).replace("|", "\\|") for c in line) + " |"
                     for line in lines) + "\n"


def spread(lo: str, hi: str) -> str:
    """``"4"`` for a constant, ``"4..6"`` for a range, ``"–"`` when empty."""
    if lo == "" and hi == "":
        return "–"
    return lo if lo == hi else f"{lo}..{hi}"


def thousands(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}"
