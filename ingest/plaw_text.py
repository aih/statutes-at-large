"""The text of an enacted public law that GovInfo has outside PLAW bulk data
(ADR-0043).

`plaw poll` reads bulk data, which lists a public law some days after GovInfo
publishes its package, and GPO publishes the package some days or weeks after
the law is signed. `plaw pending` asks Congress.gov which laws were enacted;
for each listed law that is not loaded, and each one served from its enrolled
bill, `fill` looks on GovInfo in this order:

1. The public law's package USLM,
   `https://www.govinfo.gov/content/pkg/PLAW-{c}publ{n}/uslm/PLAW-{c}publ{n}.xml`.
   Parsed with `ingest.plaw.parse_plaw` and loaded as any PLAW file. A file
   that does not parse is noted and the enrolled bill is tried.
2. For a law not loaded at all, the enrolled bill's USLM,
   `…/content/pkg/BILLS-{c}{type}{n}enr/uslm/BILLS-{c}{type}{n}enr.xml`: the
   text both Houses passed and the President signed, which GPO converts to
   USLM (its bulk data calls the folder "xml uslm beta"). GPO's identifiers
   there name the bill (`/us/bill/119/hr/10167/tI/s101`) and are moved to the
   law (`/us/pl/119/143/tI/s101`), `@identifier` and `@href` alike; a level
   with none is filled in by rule, as in a PLAW file. The law is stored with
   `source_collection` `BILLS` and `source_package` `BILLS-…enr`, no
   Statutes at Large citation or pages, the volume its year prints
   (`expected_volume`), and Congress.gov's latest action date as its
   enactment date. A PLAW or a volume load replaces it
   (`ingest.load.SOURCE_PRECEDENCE`).
3. Otherwise the forms GovInfo has that this site does not read: the public
   law's PDF, and the enrolled bill's PDF and text (HTML). The caller writes
   them on the law's `pending_laws` row.

GovInfo answers a missing file under `/content/pkg/` with HTTP 200 and its
"Page Not Found" HTML page, so a file counts only when its body is what its
name says: XML with the expected root element, a PDF, an HTML page other than
that one. `/content/pkg/` needs no key.

`DirectoryContent` reads `{package}.xml` files and a `forms.json` list of
URLs from a directory in place of the network (`plaw pending --govinfo-dir`).
"""

from __future__ import annotations

import collections
import datetime
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

import httpx
from lxml import etree
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from db.models import Law, LawAlias
from ingest.hub import USER_AGENT
from ingest.plaw import IDENTIFIER_PROVENANCE, MIXED_PROVENANCE, _walk_units, load_plaw, package_id, parse_plaw
from ingest.statute import DC, N, LawRecord, _doc_kind, _short_titles
from uslmtext import content_hash, local_name, plain_text, serialize

COLLECTION = "BILLS"
"""`laws.source_collection` of a law served from its enrolled bill."""
CONTENT = "https://www.govinfo.gov/content/pkg"
TIMEOUT = 60.0
_LEADING_BILL = re.compile(r"^\d+\s+[A-Z.\s]+\d+\s+ENR:\s*", re.IGNORECASE)


# ---------------------------------------------------------------------- names


def enrolled_package(congress: int, bill_type: str, bill_number: str | int) -> str:
    """`BILLS-119hr10167enr`: the enrolled bill's GovInfo package."""
    return f"BILLS-{congress}{bill_type.lower()}{bill_number}enr"


def bill_identifier(congress: int, bill_type: str, bill_number: str | int) -> str:
    """`/us/bill/119/hr/10167`: the form GPO's bill USLM uses."""
    return f"/us/bill/{congress}/{bill_type.lower()}/{bill_number}"


def uslm_url(package: str) -> str:
    return f"{CONTENT}/{package}/uslm/{package}.xml"


def pdf_url(package: str) -> str:
    return f"{CONTENT}/{package}/pdf/{package}.pdf"


def html_url(package: str) -> str:
    return f"{CONTENT}/{package}/html/{package}.htm"


def expected_volume(enacted: datetime.date | None, congress: int) -> int:
    """The Statutes at Large volume a law of this date prints in: one volume
    a year since 1950 (64 Stat. is 1950, 140 Stat. is 2026). Without a date,
    the volume of the Congress's first year."""
    year = enacted.year if enacted is not None else 1787 + 2 * congress
    return year - 1886


@dataclass(frozen=True, slots=True)
class TextForm:
    label: str
    """`public law PDF`, `enrolled bill PDF`, `enrolled bill text (HTML)`."""
    url: str


def candidate_forms(congress: int, number: int, bill_type: str, bill_number: str) -> list[tuple[TextForm, str]]:
    """The forms looked for when there is no USLM, with the kind each must be."""
    plaw = package_id(congress, number)
    bill = enrolled_package(congress, bill_type, bill_number)
    return [
        (TextForm("public law PDF", pdf_url(plaw)), "pdf"),
        (TextForm("enrolled bill PDF", pdf_url(bill)), "pdf"),
        (TextForm("enrolled bill text (HTML)", html_url(bill)), "html"),
    ]


# -------------------------------------------------------------------- sources


class ContentSource(Protocol):
    def uslm(self, package: str, root: str) -> str | None: ...

    def has(self, url: str, kind: str) -> bool: ...


def _xml_root(text: str) -> str | None:
    try:
        return local_name(etree.fromstring(text.encode("utf-8")))
    except (etree.XMLSyntaxError, ValueError):
        return None


class GovInfoContent:
    """`/content/pkg/` over HTTP."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client
        self._own = client is None

    def __enter__(self) -> GovInfoContent:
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

    def uslm(self, package: str, root: str) -> str | None:
        """The package's USLM file when GovInfo has it and its root is `root`."""
        response = self.client.get(uslm_url(package))
        if response.status_code == 404:
            return None
        response.raise_for_status()
        text = response.text
        return text if _xml_root(text) == root else None

    def has(self, url: str, kind: str) -> bool:
        """Whether `url` answers with a PDF (`kind` `pdf`) or with an HTML page
        that is not GovInfo's "Page Not Found" (`kind` `html`)."""
        with self.client.stream("GET", url) as response:
            if response.status_code == 404:
                return False
            response.raise_for_status()
            head = b""
            for chunk in response.iter_bytes():
                head += chunk
                if len(head) >= 4096:
                    break
            content_type = response.headers.get("content-type", "")
        if kind == "pdf":
            return head.startswith(b"%PDF") or "application/pdf" in content_type
        text = head.decode("utf-8", errors="replace")
        return "text/html" in content_type and "Page Not Found" not in text and "govinfo.gov/error" not in text


class DirectoryContent:
    """The same answers from a directory: `{package}.xml`, and `forms.json`,
    a list of the URLs that exist."""

    def __init__(self, directory: Path | str) -> None:
        self.directory = Path(directory)
        forms = self.directory / "forms.json"
        self._urls = set(json.loads(forms.read_text(encoding="utf-8"))) if forms.exists() else set()

    def __enter__(self) -> DirectoryContent:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def uslm(self, package: str, root: str) -> str | None:
        path = self.directory / f"{package}.xml"
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        return text if _xml_root(text) == root else None

    def has(self, url: str, kind: str) -> bool:
        return url in self._urls


# -------------------------------------------------------------------- parsing


def parse_enrolled_bill(
    xml_text: str,
    *,
    congress: int,
    number: int,
    bill_type: str,
    bill_number: str,
    enacted: datetime.date | None,
) -> LawRecord:
    """An enrolled bill's USLM → the `LawRecord` of the public law it became.

    The law's number and date are not in the bill; they come from Congress.gov
    (`plaw pending`)."""
    root = etree.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    if local_name(root) != "bill":
        raise ValueError(f"not a bill document: root is {local_name(root)}")
    meta = root.find(f"{N}meta")
    warnings: list[str] = []
    package = enrolled_package(congress, bill_type, bill_number)
    identifier = f"/us/pl/{congress}/{number}"
    bill = bill_identifier(congress, bill_type, bill_number)
    if meta is not None:
        stage = (meta.findtext(f"{N}docStage") or "").strip()
        if stage and "enrolled" not in stage.lower():
            warnings.append(f"docStage is {stage!r}, not an enrolled bill")
        doc_number = (meta.findtext(f"{N}docNumber") or "").strip()
        if doc_number and doc_number != str(bill_number):
            warnings.append(f"meta docNumber is {doc_number}; the bill is {bill_number}")

    moved = 0
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        for attribute in ("identifier", "href"):
            value = element.get(attribute)
            if value and (value == bill or value.startswith(bill + "/")):
                element.set(attribute, identifier + value[len(bill):])
                moved += 1
    if moved == 0:
        warnings.append(f"no identifier under {bill}")

    long_title = root.find(f".//{N}longTitle")
    official_title = None
    if long_title is not None:
        ot = long_title.find(f"{N}officialTitle")
        if ot is not None:
            official_title = plain_text(ot)
    if not official_title and meta is not None:
        title = meta.findtext(f"{DC}title")
        official_title = _LEADING_BILL.sub("", " ".join(title.split())) if title else None
    doc_title = root.find(f".//{N}docTitle")
    doc_kind = _doc_kind(plain_text(doc_title) if doc_title is not None else None)

    main = root.find(f"{N}main")
    units = []
    assigned: collections.Counter[str] = collections.Counter()
    quoted = 0
    if main is None:
        warnings.append("no main element")
    else:
        units, _pages, quoted, assigned = _walk_units(root, main, identifier, warnings, None)
    short_titles = _short_titles(main) if main is not None else []

    xml = serialize(root)
    return LawRecord(
        identifier=identifier,
        kind="pl",
        congress=congress,
        number=number,
        chapter=None,
        enacted=enacted,
        doc_type=doc_kind,
        official_title=official_title,
        short_titles=short_titles,
        stat_volume=expected_volume(enacted, congress),
        stat_page_first=None,
        stat_page_last=None,
        citation=None,
        source_package=package,
        seq_in_volume=number,
        xml=xml,
        content_hash=content_hash(xml),
        aliases=[identifier],
        units=units,
        page_units={},
        warnings=warnings,
        source_collection=COLLECTION,
        provenance_identifiers=MIXED_PROVENANCE if assigned else IDENTIFIER_PROVENANCE,
        identifiers_assigned=dict(assigned),
        sections_in_quoted_content=quoted,
        public_private="public",
    )


# -------------------------------------------------------------------- filling


@dataclass(slots=True)
class FilledLaw:
    identifier: str
    action: str
    """`plaw_package` (loaded from the PLAW package), `enrolled_bill` (loaded
    from the enrolled bill), `kept_enrolled_bill` (served from the enrolled
    bill and still no PLAW package), `forms` (no USLM; other forms found),
    `none` (nothing on GovInfo), `failed`."""
    package: str | None = None
    forms: list[dict] = field(default_factory=list)
    sections: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def stored_collection(session: Session, identifier: str) -> str | None:
    """The `source_collection` of the law at `identifier` (or with it as an
    alias); None when it is not loaded."""
    return session.scalars(
        select(Law.source_collection)
        .outerjoin(LawAlias, LawAlias.law_id == Law.id)
        .where(or_(Law.identifier == identifier, LawAlias.identifier == identifier))
        .limit(1)
    ).first()


def fill_law(
    session: Session,
    source: ContentSource,
    *,
    congress: int,
    number: int,
    bill_type: str,
    bill_number: str,
    enacted: datetime.date | None,
    now: datetime.datetime,
) -> FilledLaw | None:
    """Look on GovInfo for one enacted public law and load what can be read.
    None when the law is already served from a PLAW file or a volume. Commits
    what it loads; a failure is rolled back and reported."""
    from ingest.load import _write_law

    identifier = f"/us/pl/{congress}/{number}"
    stored = stored_collection(session, identifier)
    if stored is not None and stored != COLLECTION:
        return None
    notes: list[str] = []
    try:
        plaw_package = package_id(congress, number)
        text = source.uslm(plaw_package, "pLaw")
        if text is not None:
            try:
                record = parse_plaw(text, package=plaw_package)
                report = load_plaw(session, record, now=now)
                session.commit()
                return FilledLaw(identifier, "plaw_package", plaw_package, sections=report.sections, warnings=report.warnings)
            except Exception as exc:  # a package that does not load leaves the enrolled bill to try
                session.rollback()
                notes.append(f"{plaw_package} did not load: {type(exc).__name__}: {exc}")
        if stored == COLLECTION:
            return FilledLaw(identifier, "kept_enrolled_bill", enrolled_package(congress, bill_type, bill_number), warnings=notes)
        bill_package = enrolled_package(congress, bill_type, bill_number)
        text = source.uslm(bill_package, "bill")
        if text is not None:
            record = parse_enrolled_bill(
                text, congress=congress, number=number, bill_type=bill_type, bill_number=bill_number, enacted=enacted
            )
            outcome = _write_law(session, record, now)
            if outcome.action == "kept":
                session.rollback()
                return None
            session.commit()
            return FilledLaw(
                identifier, "enrolled_bill", bill_package, sections=len(record.sections), warnings=notes + record.warnings
            )
        forms = [asdict(form) for form, kind in candidate_forms(congress, number, bill_type, bill_number) if source.has(form.url, kind)]
        return FilledLaw(identifier, "forms" if forms else "none", forms=forms, warnings=notes)
    except Exception as exc:  # one law must not end the run
        session.rollback()
        return FilledLaw(identifier, "failed", error=f"{type(exc).__name__}: {exc}", warnings=notes)
