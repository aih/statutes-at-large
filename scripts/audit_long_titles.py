"""Audit every law's long title in one or more volume files.

    uv run python scripts/audit_long_titles.py data/statute/STATUTE-105.xml … [--json OUT]

For each law the loader keeps, this reads the law's own XML (`LawRecord.xml`,
what the database stores) and compares four things:

- the title the loader stored (`official_title`);
- every `longTitle/officialTitle` inside the `pLaw`, in document order, and
  and its path inside the `pLaw` (GPO writes it under `main` or `preface`);
- `meta/dc:title`, GPO's catalogue title, with its "Public Law N:" prefix removed;
- the stored titles of the law before and after it in the volume.

A law is flagged when

- `no-long-title`: the `pLaw` has no `longTitle/officialTitle` and the title
  came from `dc:title` or nowhere;
- `several-long-titles`: more than one `officialTitle` outside `quotedContent`;
- `dc-title-differs`: `dc:title` and the stored title share less than 80% of
  their characters (`difflib` ratio on lower-cased, whitespace-squashed text);
- `neighbour-title`: the stored title equals, or is closer to, the next or the
  previous law's `dc:title` than its own;
- `bill-congress`: a bill reference in the long title's marginal note
  (`/us/bill/{congress}/…`) names a Congress other than the law's.

None of these catches a title GPO swapped together with its `dc:title`, as in
volume 105 (Public Laws 102-166 and 102-167): that needs the page image, which
`docs/review/long-titles-and-ocr.md` describes.

Output: one line per flagged law, and with `--json` every law's record.
No database, no network.
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ingest.statute import DC, N, LawRecord, iter_volume  # noqa: E402
from uslmtext import local_name, plain_text  # noqa: E402

_LEADING_LAW = re.compile(r"^(?:Public|Private)\s+Law\s+[\d–-]+:\s*", re.IGNORECASE)


def norm(text: str | None) -> str:
    return " ".join((text or "").split()).lower().rstrip(".")


def ratio(a: str | None, b: str | None) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _in_quoted(el: etree._Element) -> bool:
    p = el.getparent()
    while p is not None:
        if local_name(p) == "quotedContent":
            return True
        p = p.getparent()
    return False


def inspect(law: LawRecord) -> dict:
    root = etree.fromstring(law.xml.encode())
    meta = root.find(f"{N}meta")
    dc_title = meta.findtext(f"{DC}title") if meta is not None else None
    dc_title = _LEADING_LAW.sub("", " ".join(dc_title.split())) if dc_title else None
    titles = []
    for ot in root.iter(f"{N}officialTitle"):
        if _in_quoted(ot):
            continue
        anc = [local_name(a) for a in ot.iterancestors()]
        titles.append({"text": plain_text(ot), "in_preface": "preface" in anc, "path": "/".join(reversed(anc))})
    return {
        "identifier": law.identifier,
        "seq": law.seq_in_volume,
        "citation": law.citation,
        "stored": law.official_title,
        "dc_title": dc_title,
        "official_titles": titles,
        "congress": law.congress,
        "bill_refs": sorted({r.get("href", "") for lt in root.iter(f"{N}longTitle") for r in lt.iter(f"{N}ref")
                             if r.get("href", "").startswith("/us/bill/")}),
    }


def flags(rec: dict, prev: dict | None, nxt: dict | None) -> list[str]:
    out = []
    ots = rec["official_titles"]
    if not ots:
        out.append("no-long-title")
    if len(ots) > 1:
        out.append("several-long-titles")
    own = ratio(rec["stored"], rec["dc_title"])
    if rec["dc_title"] and rec["stored"] and own < 0.8:
        out.append("dc-title-differs")
    for other in (prev, nxt):
        if other and other["dc_title"] and rec["stored"]:
            r = ratio(rec["stored"], other["dc_title"])
            if r > 0.9 and r > own:
                out.append("neighbour-title")
                break
    for href in rec.get("bill_refs", []):
        parts = href.split("/")
        if len(parts) > 3 and parts[3].isdigit() and rec.get("congress") and int(parts[3]) != rec["congress"]:
            out.append("bill-congress")
            break
    return out


def audit(path: Path) -> list[dict]:
    recs = [inspect(item) for item in iter_volume(path) if isinstance(item, LawRecord)]
    for i, rec in enumerate(recs):
        rec["flags"] = flags(rec, recs[i - 1] if i else None, recs[i + 1] if i + 1 < len(recs) else None)
    return recs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    every: list[dict] = []
    for path in args.paths:
        recs = audit(path)
        every.extend(recs)
        flagged = [r for r in recs if r["flags"]]
        print(f"{path.name}: {len(recs)} laws, {len(flagged)} flagged")
        for r in flagged:
            print(f"  {r['identifier']} ({r['citation']}): {', '.join(r['flags'])}")
            print(f"    stored:   {r['stored']}")
            print(f"    dc:title: {r['dc_title']}")
            if "bill-congress" in r["flags"]:
                print(f"    bill refs: {' '.join(r['bill_refs'])} (the law's Congress: {r['congress']})")
            for t in r["official_titles"][:3]:
                print(f"    officialTitle [{t['path']}]: {t['text'][:160]}")
    if args.json:
        args.json.write_text(json.dumps(every, ensure_ascii=False, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
