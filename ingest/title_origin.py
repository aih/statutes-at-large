"""`title-origins`: whether a law's long title is the one its bill was
introduced with, over a text that replaced the bill's own (ADR-0045).

The House or the Senate can pass another measure under a bill's number: an
amendment strikes the text after the enacting clause and inserts the new
text, and the title is amended only when a separate amendment says so. Where
none does, the law carries the bill's original long title. H.R. 2347 of the
119th Congress was introduced as the Survivor Justice Tax Prevention Act,
"To amend the Internal Revenue Code of 1986 to exclude from gross income any
damages, …"; Public Law 119-155, enacted from it, is the Bipartisan American
Affordability and Jobs Act of 2026, 67,841 words of environmental and energy
permitting law in which the introduced bill's 447 words are division C, and
its long title is that same sentence.

For each law this reads:

1. The bill it was enacted from: a `BILLS` law's `source_package`
   (`BILLS-119hr2347enr`), otherwise the `/us/bill/{c}/{type}/{n}` reference
   in the law's `longTitle` (the PLAW file's marginal note).
2. The bill's first version GovInfo has, in the order of `VERSIONS`
   (`ih` introduced in the House, `is` in the Senate, then reported and
   placed-on-calendar versions for a measure that starts there), from
   `/content/pkg/BILLS-{c}{type}{n}{version}/xml/…`, GPO's bill XML.
3. The introduced long title against the law's, after case, punctuation and
   whitespace are dropped. A different title is `title_changed`.
4. Eight-word shingles of the introduced text against the enacted text (the
   law's sections). `original_share` is the share of the enacted text's
   shingles that are in the introduced text; `kept_share` the share of the
   introduced text's shingles that are in the enacted text. A law whose title
   is unchanged and whose `original_share` is below `ORIGINAL_SHARE_LIMIT` is
   `original_bill`, and the law page says the long title is from the original
   bill. Otherwise it is `same_title`.
5. When at least `LOCATE_KEPT` of the introduced text is kept, the top-level
   units of the law that hold it (`located_in`): division C for 119-155.

One row per law in `law_title_origins`, keyed by the law's identifier, so a
PLAW load that replaces a law served from its enrolled bill keeps the row.
The row records the law's `content_hash`; a law whose stored text changed
is read again.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

import httpx
from lxml import etree
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Law, LawTitleOrigin, Unit
from ingest.hub import USER_AGENT
from uslmtext import local_name

CONTENT = "https://www.govinfo.gov/content/pkg"
TIMEOUT = 120.0
FIRST_CONGRESS = 113
"""The first Congress whose laws `title-origins` reads by default: the laws
served from PLAW files (ADR-0011) and enrolled bills (ADR-0043)."""

VERSIONS = ("ih", "is", "rh", "rs", "pcs", "pch")
"""GPO's bill version codes, the first version a measure can have: introduced
in the House or the Senate, reported in either (a committee's original bill
starts there), placed on the Senate or House calendar."""

VERSION_LABELS = {
    "ih": "as introduced",
    "is": "as introduced",
    "rh": "as reported",
    "rs": "as reported",
    "pcs": "as placed on the calendar",
    "pch": "as placed on the calendar",
}

BILL_LABELS = {
    "hr": "H.R.",
    "s": "S.",
    "hjres": "H.J.Res.",
    "sjres": "S.J.Res.",
    "hconres": "H.Con.Res.",
    "sconres": "S.Con.Res.",
    "hres": "H.Res.",
    "sres": "S.Res.",
}

SHINGLE = 8
ORIGINAL_SHARE_LIMIT = 0.2
"""Below this share of the enacted text, the introduced text is not what the
law is. Measured on 2026-12-09 (ADR-0045): 0.0002 for H.R. 748 of the 116th
(the CARES Act), 0.0001 for S. 3373 of the 117th, 0.0038 for 119-155, 0.056
for H.R. 3684 of the 117th; 0.24 for H.R. 5376 of the 117th, 0.77 to 1.0 for
bills enacted much as introduced."""
LOCATE_KEPT = 0.5
"""The share of the introduced text the enacted text must keep before
`located_in` names where it is."""
LOCATE_COVER = 0.8
"""`located_in` names the fewest top-level units that hold this share of the
shingles the two texts share, and at most three."""

ORIGINAL_BILL = "original_bill"
SAME_TITLE = "same_title"
TITLE_CHANGED = "title_changed"
NO_VERSION = "no_version"
NO_BILL = "no_bill"

_BILL_PACKAGE = re.compile(r"^BILLS-(\d+)([a-z]+)(\d+)enr$")
_BILL_HREF = re.compile(r"^/us/bill/(\d+)/([a-z]+)/(\d+)")
_WORD = re.compile(r"[a-z0-9]+")
_TITLE_KEY = re.compile(r"[^a-z0-9]+")


# ---------------------------------------------------------------------- names


@dataclass(frozen=True, slots=True)
class Bill:
    congress: int
    type: str
    """GPO's lower-case bill type: `hr`, `s`, `hjres`, `sjres`."""
    number: str

    @property
    def identifier(self) -> str:
        return f"/us/bill/{self.congress}/{self.type}/{self.number}"

    @property
    def label(self) -> str:
        """`H.R. 2347`."""
        return f"{BILL_LABELS.get(self.type, self.type.upper())} {self.number}"

    def package(self, version: str) -> str:
        return f"BILLS-{self.congress}{self.type}{self.number}{version}"


def xml_url(package: str) -> str:
    return f"{CONTENT}/{package}/xml/{package}.xml"


def bill_of_package(package: str) -> Bill | None:
    """`BILLS-119hr2347enr` → H.R. 2347 of the 119th Congress."""
    match = _BILL_PACKAGE.match(package)
    return Bill(int(match.group(1)), match.group(2), match.group(3)) if match else None


def bill_of_xml(xml: str) -> Bill | None:
    """The `/us/bill/…` reference in a law's `longTitle`, where a PLAW file's
    marginal note names the bill (`/us/bill/118/hr/6363`)."""
    root = etree.fromstring(xml.encode("utf-8"))
    for element in root.iter():
        if not isinstance(element.tag, str) or local_name(element) != "longTitle":
            continue
        for ref in element.iter():
            match = _BILL_HREF.match(ref.get("href") or "") if isinstance(ref.tag, str) else None
            if match:
                return Bill(int(match.group(1)), match.group(2), match.group(3))
        return None
    return None


def bill_of_law(law: Law) -> Bill | None:
    if law.source_collection == "BILLS":
        return bill_of_package(law.source_package)
    return bill_of_xml(law.xml)


# ---------------------------------------------------------------- bill text


@dataclass(frozen=True, slots=True)
class BillVersion:
    package: str
    version: str
    title: str | None
    text: str


def parse_bill_xml(xml: str | bytes, package: str, version: str) -> BillVersion | None:
    """GPO's bill XML (`bill` or `resolution` root, bill.dtd): the
    `official-title` and the text of the `legis-body` or `resolution-body`.
    None when the file is not a bill."""
    data = xml.encode("utf-8") if isinstance(xml, str) else xml
    try:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    except etree.XMLSyntaxError:
        return None
    if root.tag not in ("bill", "resolution"):
        return None
    title_element = root.find(".//official-title")
    title = " ".join(" ".join(title_element.itertext()).split()) if title_element is not None else None
    body = root.find("legis-body")
    if body is None:
        body = root.find("resolution-body")
    text = " ".join(" ".join(body.itertext()).split()) if body is not None else ""
    return BillVersion(package, version, title or None, text)


class BillSource(Protocol):
    def first_version(self, bill: Bill) -> BillVersion | None: ...


class GovInfoBills:
    """GPO's bill XML from `/content/pkg/` (no key). GovInfo answers a missing
    file with HTTP 200 and an HTML page, so a version counts only when it
    parses as a bill."""

    def __init__(self, client: httpx.Client | None = None, *, pause: float = 0.5) -> None:
        self._client = client
        self._own = client is None
        self.pause = pause

    def __enter__(self) -> GovInfoBills:
        return self

    def __exit__(self, *exc: object) -> None:
        if self._own and self._client is not None:
            self._client.close()
            self._client = None

    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=TIMEOUT)
        return self._client

    def first_version(self, bill: Bill) -> BillVersion | None:
        for version in VERSIONS:
            package = bill.package(version)
            response = self.client.get(xml_url(package))
            if self.pause:
                time.sleep(self.pause)
            if response.status_code == 404:
                continue
            response.raise_for_status()
            found = parse_bill_xml(response.content, package, version)
            if found is not None:
                return found
        return None


class DirectoryBills:
    """The same answers from `{package}.xml` files in a directory."""

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)

    def __enter__(self) -> DirectoryBills:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def first_version(self, bill: Bill) -> BillVersion | None:
        for version in VERSIONS:
            package = bill.package(version)
            path = self.directory / f"{package}.xml"
            if path.exists():
                found = parse_bill_xml(path.read_bytes(), package, version)
                if found is not None:
                    return found
        return None


# ---------------------------------------------------------------- comparing


def title_key(title: str | None) -> str:
    return _TITLE_KEY.sub(" ", (title or "").lower()).strip()


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def shingles(tokens: list[str], size: int = SHINGLE) -> set[int]:
    """Each run of `size` words, as the first eight bytes of its BLAKE2b
    digest (a set of ints holds a 400,000-word law in tens of megabytes)."""
    out: set[int] = set()
    for i in range(len(tokens) - size + 1):
        digest = hashlib.blake2b(" ".join(tokens[i : i + size]).encode(), digest_size=8).digest()
        out.add(int.from_bytes(digest, "big"))
    return out


@dataclass(frozen=True, slots=True)
class EnactedPart:
    """A top-level unit of the law and the text of the sections under it."""

    identifier: str
    level: str
    num: str | None
    heading: str | None
    text: str


@dataclass(slots=True)
class Comparison:
    status: str
    introduced_words: int = 0
    enacted_words: int = 0
    kept_share: float | None = None
    original_share: float | None = None
    located_in: list[dict] = field(default_factory=list)


def compare(introduced: BillVersion, enacted_title: str | None, parts: list[EnactedPart]) -> Comparison:
    """Steps 3 to 5 of the module docstring."""
    intro_words = words(introduced.text)
    part_shingles = [shingles(words(p.text)) for p in parts]
    enacted: set[int] = set().union(*part_shingles) if part_shingles else set()
    intro = shingles(intro_words)
    shared = intro & enacted
    out = Comparison(
        status=SAME_TITLE,
        introduced_words=len(intro_words),
        enacted_words=sum(len(words(p.text)) for p in parts),
        kept_share=round(len(shared) / len(intro), 4) if intro else None,
        original_share=round(len(shared) / len(enacted), 4) if enacted else None,
    )
    if title_key(introduced.title) != title_key(enacted_title):
        out.status = TITLE_CHANGED
        return out
    if out.original_share is not None and out.original_share < ORIGINAL_SHARE_LIMIT:
        out.status = ORIGINAL_BILL
        if out.kept_share is not None and out.kept_share >= LOCATE_KEPT:
            out.located_in = _locate(parts, part_shingles, shared)
    return out


def _locate(parts: list[EnactedPart], part_shingles: list[set[int]], shared: set[int]) -> list[dict]:
    counts = sorted(((len(s & shared), i) for i, s in enumerate(part_shingles)), reverse=True)
    total = len(shared)
    held, chosen = 0, []
    for count, index in counts[:3]:
        if count == 0:
            break
        chosen.append(index)
        held += count
        if held >= LOCATE_COVER * total:
            break
    if not total or held < LOCATE_COVER * total:
        return []
    return [
        {"identifier": parts[i].identifier, "level": parts[i].level, "num": parts[i].num, "heading": parts[i].heading}
        for i in sorted(chosen)
    ]


def enacted_parts(session: Session, law: Law) -> list[EnactedPart]:
    """The law's sections grouped under their top-level unit, in reading order.
    A section with no unit above it is its own part."""
    units = session.scalars(select(Unit).where(Unit.law_id == law.id).order_by(Unit.seq)).all()
    tops = {u.identifier: u for u in units if u.parent_identifier is None}
    texts: dict[str, list[str]] = {}
    order: list[str] = []
    for unit in units:
        if unit.level != "section" or not unit.text:
            continue
        top = unit.ancestors[0]["identifier"] if unit.ancestors else unit.identifier
        if top not in texts:
            texts[top] = []
            order.append(top)
        texts[top].append(unit.text)
    parts = []
    for identifier in order:
        unit = tops.get(identifier)
        parts.append(
            EnactedPart(
                identifier=identifier,
                level=unit.level if unit is not None else "section",
                num=unit.num if unit is not None else None,
                heading=unit.heading if unit is not None else None,
                text=" ".join(texts[identifier]),
            )
        )
    return parts


# ------------------------------------------------------------------ running


@dataclass(slots=True)
class OriginReport:
    checked_at: str
    laws_read: int = 0
    statuses: dict[str, int] = field(default_factory=dict)
    original_bill: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)


def check_law(session: Session, law: Law, source: BillSource, *, now: datetime.datetime) -> LawTitleOrigin:
    """Read one law and write its `law_title_origins` row (not committed)."""
    row = session.get(LawTitleOrigin, law.identifier) or LawTitleOrigin(law_identifier=law.identifier)
    row.checked_at = now
    row.content_hash = law.content_hash
    row.enacted_title = law.official_title
    for name in ("bill", "package", "version", "introduced_title", "kept_share", "original_share"):
        setattr(row, name, None)
    row.introduced_words = row.enacted_words = None
    row.located_in = []
    bill = bill_of_law(law)
    if bill is None:
        row.status = NO_BILL
    else:
        row.bill = bill.identifier
        introduced = source.first_version(bill)
        if introduced is None:
            row.status = NO_VERSION
        else:
            result = compare(introduced, law.official_title, enacted_parts(session, law))
            row.status = result.status
            row.package = introduced.package
            row.version = introduced.version
            row.introduced_title = introduced.title
            row.introduced_words = result.introduced_words
            row.enacted_words = result.enacted_words
            row.kept_share = result.kept_share
            row.original_share = result.original_share
            row.located_in = result.located_in
    session.add(row)
    return row


def laws_to_check(
    session: Session, *, congresses: Iterable[int] | None, identifiers: Iterable[str] | None, force: bool, retry_missing: bool
) -> list[Law]:
    query = select(Law).where(Law.kind.in_(("pl", "pvtl")))
    if identifiers:
        query = query.where(Law.identifier.in_(list(identifiers)))
    elif congresses:
        query = query.where(Law.congress.in_(list(congresses)))
    else:
        query = query.where(Law.congress >= FIRST_CONGRESS)
    laws = session.scalars(query.order_by(Law.congress, Law.kind, Law.number)).all()
    if force or identifiers:
        return list(laws)
    rows = {r.law_identifier: r for r in session.scalars(select(LawTitleOrigin)).all()}
    out = []
    for law in laws:
        row = rows.get(law.identifier)
        if row is None or row.content_hash != law.content_hash or retry_missing and row.status == NO_VERSION:
            out.append(law)
    return out


def run(
    session: Session,
    source: BillSource,
    *,
    congresses: Iterable[int] | None = None,
    identifiers: Iterable[str] | None = None,
    force: bool = False,
    retry_missing: bool = False,
    limit: int | None = None,
    now: datetime.datetime | None = None,
    echo=print,
) -> OriginReport:
    now = now or datetime.datetime.now(datetime.UTC)
    report = OriginReport(checked_at=now.isoformat())
    laws = laws_to_check(session, congresses=congresses, identifiers=identifiers, force=force, retry_missing=retry_missing)
    if limit is not None:
        laws = laws[:limit]
    statuses: Counter[str] = Counter()
    for law in laws:
        try:
            row = check_law(session, law, source, now=now)
            session.commit()
        except Exception as exc:  # one law must not end the run
            session.rollback()
            report.failed.append({"identifier": law.identifier, "error": f"{type(exc).__name__}: {exc}"})
            echo(f"  failed {law.identifier}: {type(exc).__name__}: {exc}")
            continue
        report.laws_read += 1
        statuses[row.status] += 1
        if row.status == ORIGINAL_BILL:
            report.original_bill.append(
                {
                    "identifier": law.identifier,
                    "bill": row.bill,
                    "package": row.package,
                    "original_share": row.original_share,
                    "kept_share": row.kept_share,
                    "located_in": [u["identifier"] for u in row.located_in],
                }
            )
            echo(f"  {law.identifier}: long title from {row.package} (original share {row.original_share})")
    report.statuses = dict(sorted(statuses.items()))
    return report


def cmd_title_origins(args: argparse.Namespace) -> int:
    from db.base import SessionLocal

    source: GovInfoBills | DirectoryBills = DirectoryBills(args.govinfo_dir) if args.govinfo_dir else GovInfoBills()
    try:
        with SessionLocal() as session:
            report = run(
                session,
                source,
                congresses=args.congress,
                identifiers=args.law,
                force=args.force,
                retry_missing=args.retry_missing,
                limit=args.limit,
            )
    finally:
        source.__exit__(None, None, None)
    print(f"title-origins: {report.laws_read} laws read {json.dumps(report.statuses)}; {len(report.failed)} failed")
    if args.report:
        target = Path(args.report) / "title-origins.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(asdict(report), indent=2) + "\n")
        print(f"  report {target}")
    return 1 if report.failed and not report.laws_read else 0


def add_title_origins_command(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser(
        "title-origins",
        help="whether each law's long title is its bill's original title over a replaced text (ADR-0045)",
    )
    parser.add_argument("--congress", type=int, action="append", help=f"only this congress (repeatable); default {FIRST_CONGRESS} on")
    parser.add_argument("--law", action="append", help="only this law identifier (repeatable), read again whatever is stored")
    parser.add_argument("--force", action="store_true", help="read every selected law again")
    parser.add_argument("--retry-missing", action="store_true", help="read again the laws whose bill GovInfo had no version of")
    parser.add_argument("--limit", type=int, help="read at most this many laws")
    parser.add_argument("--govinfo-dir", help="read the bills' {package}.xml files from a directory instead of GovInfo")
    parser.add_argument("--report", help="directory for title-origins.json")
    parser.set_defaults(func=cmd_title_origins)
