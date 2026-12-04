"""Corrections to GPO's source text that the loader applies (ADR-0044).

`long_titles.json` holds long titles that a volume file gets wrong, each with
the text the source carries (`source_says`), the page image that settles it
(`evidence`) and the package it applies to. A correction applies only while the
source still says what it recorded: once GPO fixes its file, the correction
stops applying and the loader warns that it is stale (`stale_long_title`).
"""
from __future__ import annotations

import functools
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORRECTED_TEXT_PROVENANCE = "gpo-uslm+corrected-title"


@functools.cache
def long_titles() -> dict[str, dict]:
    return json.loads((HERE / "long_titles.json").read_text())["corrections"]


def corrected_long_title(identifier: str, package: str, source_title: str | None) -> str | None:
    """The corrected long title for this law from this package, or None when
    there is no correction or the source no longer says what it recorded."""
    c = long_titles().get(identifier)
    if not c or c.get("package") != package:
        return None
    if _norm(source_title) != _norm(c.get("source_says")):
        return None
    return c["official_title"]


def stale_long_title(identifier: str, package: str, source_title: str | None) -> bool:
    """True when a correction is recorded for this law and package but the
    source no longer carries the title it recorded: GPO has changed its file,
    and the entry needs checking against the page image again."""
    c = long_titles().get(identifier)
    return bool(c) and c.get("package") == package and _norm(source_title) != _norm(c.get("source_says"))


def _norm(text: str | None) -> str:
    return " ".join((text or "").split())
