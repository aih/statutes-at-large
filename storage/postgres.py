"""The SQLAlchemy `Repository` implementation — where all the SQL lives.

Resolution follows design section 3:

  1. Exact identifier match on a stored unit, or on the law.
  2. Otherwise the longest stored prefix; when that is a section, the rest of
     the path is cut from the section's XML by `@identifier`.
  3. Otherwise the section-number index under the law.
  4. A law answers to every alias in `law_aliases`.

The class is named for the deployment database; the SQL is portable and the
test suite runs it over SQLite.
"""

from __future__ import annotations

import contextvars
import dataclasses
import datetime
import functools
import hashlib
import itertools
import re
import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Text, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from db.models import (
    Citation,
    ClassificationCheck,
    ClassificationEntry,
    ClassificationFile,
    Comp,
    CompUnit,
    CompVersion,
    CongressSummaryRow,
    DataVersion,
    Law,
    LawAlias,
    LawTitleOrigin,
    PendingLaw as PendingLawRow,
    SourceCheck,
    StatPage,
    Unit,
)
from storage.identifiers import (
    ParsedIdentifier,
    act_title,
    congress_ordinal,
    congress_term,
    congress_years,
    history_ref_label,
    law_label,
    parse_identifier,
    parse_lettered_page,
    parse_stat_page,
    title_order,
)
from storage.repository import (
    ActMatch,
    CanonicalUscHistoryItem,
    CanonicalUscRef,
    CitationIndexStatus,
    CitationRef,
    CitedBy,
    CitingSection,
    ClassificationCheckInfo,
    ClassificationFileRef,
    ClassificationRow,
    ClassificationStatus,
    CollectionStatus,
    CongressDetail,
    CongressesOverview,
    CongressLawItem,
    CongressSummary,
    IndexCoverage,
    LawCite,
    LawSources,
    SourceCreditEvidence,
    CompCounterpart,
    CompRef,
    CompTitle,
    CompToc,
    CompUnitResult,
    CompVersionRef,
    LabelInfo,
    LatestLaw,
    PendingLaw,
    TextForm,
    TitleOrigin,
    LawRef,
    LawSummary,
    PageRef,
    Provision,
    SourceCheckInfo,
    StatPageDocument,
    StatPageResult,
    UnitRef,
    UnitResult,
    VolumeStart,
)
from uslmtext import PageSlice, fragment_by_identifier, page_slice, plain_text, serialize


_slice_source: contextvars.ContextVar[Law] = contextvars.ContextVar("law_of_the_slice")
"""The law `_page_slice` reads its XML from: the cache is keyed on the law and
the page and holds the slice's strings, never a row."""


@functools.lru_cache(maxsize=256)
def _page_slice(law_id: int, content_hash: str, page: str) -> PageSlice:
    """The slice, cached on the law and the page (ADR-0020). The law itself is
    not an argument, so the cache holds no row and reads the XML on a miss
    only."""
    law = _slice_source.get()
    return page_slice(law.xml, page, first_page=law.stat_page_first)


def _law_page_slice(law: Law, page: str) -> PageSlice:
    """The page's slice of the law, computed once per (law, hash, page)."""
    token = _slice_source.set(law)
    try:
        return _page_slice(law.id, law.content_hash, page)
    finally:
        _slice_source.reset(token)


DataStamp = tuple[int, str]
"""`data_version`'s (`version`, `changed_at`): what a stored or a remembered
set of Congress summaries was computed at (ADR-0037)."""

_summaries_held: tuple[DataStamp, tuple[CongressSummary, ...]] | None = None
"""The last set of summaries this process read or computed, and its stamp."""
_summaries_computing = threading.Lock()


def summary_to_json(summary: CongressSummary) -> dict[str, Any]:
    """A `CongressSummary` as a `congress_summaries.summary` value."""
    out = dataclasses.asdict(summary)
    for name in ("first_enacted", "last_enacted"):
        out[name] = out[name].isoformat() if out[name] is not None else None
    return out


def summary_from_json(value: dict[str, Any]) -> CongressSummary:
    fields = dict(value)
    for name in ("first_enacted", "last_enacted"):
        fields[name] = datetime.date.fromisoformat(fields[name]) if fields[name] is not None else None
    for name in ("volumes", "classification_sessions"):
        fields[name] = tuple(fields[name])
    return CongressSummary(**fields)


FIRST_PLAW_CONGRESS = 104
"""GovInfo's PLAW collection starts with the 104th Congress."""
FIRST_PLAW_USLM_CONGRESS = 113
"""Bulk-data USLM starts with the 113th."""

GENERIC_TITLE_WORDS = frozenset({"a", "act", "acts", "an", "and", "for", "in", "law", "laws", "of", "on", "the", "to"})
"""Words in nearly every act's name. A query made only of these and numbers
names no act (`act_matches`)."""


def _title_query(q: str) -> str:
    """`"Atomic energy act of 1954"` → `Atomic energy act of 1954`."""
    return q.strip().strip("'\"").strip()


def _title_match(needle: str, titles: Iterable[str | None]) -> int:
    """How the lower-case `needle` meets the closest of `titles`: 0 is a whole
    title, 1 whole words at the start of one, 2 whole words inside one, 3 a
    substring that cuts a word, 4 none."""
    words = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)")
    best = 4
    for title in titles:
        text = title.strip().lower() if isinstance(title, str) else ""
        if not text:
            continue
        if text == needle:
            return 0
        found = words.search(text)
        if found is not None:
            best = min(best, 1 if found.start() == 0 else 2)
        elif needle in text:
            best = min(best, 3)
    return best


def _popular_names(comp: Comp) -> list[str | None]:
    """A compilation's names, without its long title (`To amend …`), which
    names the acts it amends."""
    return [comp.display_title, act_title(comp.display_title, comp.partial_of), *(comp.short_titles or ())]


def _comp_order(score: int, comp: Comp) -> tuple:
    """Best match first, a whole-act file before a per-title one, then by title."""
    return (score, 1 if comp.partial_of else 0, (comp.display_title or "").lower(), comp.file_id)


def _runs(rows: Sequence[Citation]) -> list[list[Citation]]:
    """`rows` (one section's, in `seq` order) split where `seq` skips: each
    run is one note's refs, or several adjacent notes' of the same topic."""
    runs: list[list[Citation]] = []
    for row in rows:
        if runs and row.seq == runs[-1][-1].seq + 1:
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def _names_the_enactment(refs: Sequence[Citation], aliases: set[str]) -> bool:
    """True when an alias is cited before the first Statutes at Large page.
    A source credit or a Short Title note cites the enacting law first, with
    the law that added the provision after `as added` (`Aug. 1, 1946, ch. 724,
    title I, § 291, as added Aug. 30, 1954, ch. 1073, § 1, 68 Stat. 960`), and
    the amending laws after that page."""
    for ref in refs:
        if ref.to_kind == "stat":
            return False
        if ref.to_law in aliases:
            return True
    return False



def _usc_title_order(title: str) -> tuple[int, str]:
    """`5` before `5a` before `42`; a title without a number last."""
    digits = re.match(r"\d+", title)
    return (int(digits.group()) if digits else 10**6, title)


class PostgresRepository:
    """`Repository` over the stage-1 schema."""

    def __init__(self, session: Session):
        self._session = session

    # ---------------------------------------------------------------- enacted

    def get_unit(self, identifier: str, *, wanted: str = "json") -> UnitResult | None:
        parsed = parse_identifier(identifier)
        if parsed is None or parsed.kind == "sComp":
            return None
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return None
        base = "exact" if parsed.law_identifier == law.identifier else "alias"
        if not parsed.path:
            return self._law_result(law, parsed.law_identifier + parsed.path, base)
        return self._resolve_under(law, parsed, base)

    def get_law(self, identifier: str) -> LawSummary | None:
        parsed = parse_identifier(identifier)
        if parsed is None or parsed.kind == "sComp":
            return None
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return None
        units = self._session.scalars(
            select(Unit).where(Unit.law_id == law.id, Unit.occurrence == 1).order_by(Unit.seq)
        ).all()
        return LawSummary(
            law=self._law_ref(law),
            toc=tuple(self._unit_ref(u) for u in units),
            section_count=sum(1 for u in units if u.level == "section"),
        )

    def get_section_by_number(self, law_identifier: str, section_num: str) -> UnitResult | None:
        parsed = parse_identifier(law_identifier)
        if parsed is None:
            return None
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return None
        unit = self._section_by_number(law, section_num)
        if unit is None:
            return None
        requested = f"{parsed.law_identifier}/s{section_num}"
        resolution = "exact" if unit.identifier == requested else "section_number"
        return self._unit_result(law, unit, requested, resolution, provision_path=None)

    def stat_page(self, volume: int, page: str, *, with_slices: bool = False) -> StatPageResult | None:
        rows = self._session.execute(
            select(StatPage, Law)
            .join(Law, Law.id == StatPage.law_id)
            .where(StatPage.volume == volume, StatPage.page == page)
            .order_by(StatPage.starts_here.desc(), Law.seq_in_volume)
        ).all()
        if not rows:
            return None
        documents = []
        for sp, law in rows:
            cut = _law_page_slice(law, page) if with_slices else None
            documents.append(
                StatPageDocument(
                    law=self._law_ref(law),
                    starts_here=sp.starts_here,
                    unit_identifier=sp.unit_identifier,
                    units=self._units_on_page(law, page, sp.unit_identifier) if with_slices else (),
                    xml=cut.xml if cut is not None else None,
                    text=cut.text if cut is not None else None,
                    to_identifier=cut.to if cut is not None else None,
                )
            )
        return StatPageResult(volume=volume, page=page, documents=tuple(documents))

    def _units_on_page(self, law: Law, page: str, unit_identifier: str | None) -> tuple[UnitRef, ...]:
        """The unit the page marker falls in, then the units that start on the
        page, in reading order."""
        starting = self._session.scalars(
            select(Unit)
            .where(Unit.law_id == law.id, Unit.occurrence == 1, Unit.first_page == page)
            .order_by(Unit.seq)
        ).all()
        units = list(starting)
        if unit_identifier is not None:
            if any(u.identifier == unit_identifier for u in units):
                units.sort(key=lambda u: (u.identifier != unit_identifier, u.seq))
            else:
                head = self._session.scalars(
                    select(Unit).where(
                        Unit.law_id == law.id, Unit.occurrence == 1, Unit.identifier == unit_identifier
                    )
                ).first()
                if head is not None:
                    units.insert(0, head)
        return tuple(self._unit_ref(u) for u in units)

    def labels(self, identifiers: Sequence[str]) -> dict[str, LabelInfo]:
        """`get_unit`'s resolution for each identifier, in at most six queries:
        the laws by alias, their aliases, the units each path could name, the
        sections by number, and the XML of the sections a path goes below.
        Children, pages and occurrences are not read."""
        parsed = {
            identifier: p
            for identifier in dict.fromkeys(identifiers)
            if (p := parse_identifier(identifier)) is not None and p.kind != "sComp"
        }
        law_by_alias: dict[str, Law] = {
            alias: law
            for alias, law in self._session.execute(
                select(LawAlias.identifier, Law)
                .join(Law, Law.id == LawAlias.law_id)
                .where(LawAlias.identifier.in_({p.law_identifier for p in parsed.values()}))
            ).tuples()
        } if parsed else {}
        laws = {law.id: law for law in law_by_alias.values()}
        if not laws:
            return {}
        aliases: dict[int, list[str]] = defaultdict(list)
        for law_id, alias in self._session.execute(
            select(LawAlias.law_id, LawAlias.identifier)
            .where(LawAlias.law_id.in_(laws))
            .order_by(LawAlias.is_primary.desc(), LawAlias.identifier)
        ).tuples():
            aliases[law_id].append(alias)
        refs = {law_id: self._law_ref(law, aliases[law_id]) for law_id, law in laws.items()}

        # Every unit a path could name: each of its prefixes, longest first.
        candidates: set[str] = set()
        section_nums: set[str] = set()
        for p in parsed.values():
            law = law_by_alias.get(p.law_identifier)
            if law is None or not p.path:
                continue
            segments = p.segments
            candidates.update(law.identifier + "/" + "/".join(segments[:cut]) for cut in range(1, len(segments) + 1))
            if p.section_num is not None:
                section_nums.add(p.section_num)
        columns = (Unit.law_id, Unit.identifier, Unit.level, Unit.num, Unit.heading, Unit.section_num)
        units = {
            (row.law_id, row.identifier): row
            for row in self._session.execute(
                select(*columns).where(Unit.law_id.in_(laws), Unit.identifier.in_(candidates), Unit.occurrence == 1)
            )
        } if candidates else {}
        sections: dict[tuple[int, str], Any] = {}
        if section_nums:
            for row in self._session.execute(
                select(*columns)
                .where(Unit.law_id.in_(laws), Unit.level == "section", Unit.section_num.in_(section_nums), Unit.occurrence == 1)
                .order_by(Unit.seq)
            ):
                sections.setdefault((row.law_id, row.section_num), row)

        # Each identifier's unit and resolution; a provision below a section
        # waits for the section's XML, read in one query below.
        answers: dict[str, tuple[Law, Any, str]] = {}
        below: dict[str, str] = {}
        for identifier, p in parsed.items():
            law = law_by_alias.get(p.law_identifier)
            if law is None:
                continue
            base = "exact" if p.law_identifier == law.identifier else "alias"
            if not p.path:
                answers[identifier] = (law, None, base)
                continue
            segments = p.segments
            for cut in range(len(segments), 0, -1):
                unit = units.get((law.id, law.identifier + "/" + "/".join(segments[:cut])))
                if unit is None:
                    continue
                if cut == len(segments):
                    answers[identifier] = (law, unit, base)
                elif unit.level == "section":
                    answers[identifier] = (law, unit, base)
                    # Only an exact answer turns `prefix` when the provision is
                    # not in the section's XML.
                    if base == "exact":
                        below[identifier] = p.law_identifier + p.path
                else:
                    answers[identifier] = (law, unit, "prefix")
                break
            else:
                unit = sections.get((law.id, p.section_num)) if p.section_num is not None else None
                answers[identifier] = (law, unit, "section_number") if unit is not None else (law, None, "prefix")

        if below:
            xml = {
                (law_id, unit_identifier): text or ""
                for law_id, unit_identifier, text in self._session.execute(
                    select(Unit.law_id, Unit.identifier, Unit.xml).where(
                        Unit.law_id.in_({answers[i][0].id for i in below}),
                        Unit.identifier.in_({answers[i][1].identifier for i in below}),
                        Unit.occurrence == 1,
                    )
                ).tuples()
            }
            for identifier, provision_path in below.items():
                law, unit, _ = answers[identifier]
                if fragment_by_identifier(xml.get((law.id, unit.identifier), ""), provision_path) is None:
                    answers[identifier] = (law, unit, "prefix")

        # A provision that was not found is a prefix answer, and the label
        # says so through `resolution`; the caller decides what to make of it.
        return {
            identifier: LabelInfo(
                identifier=identifier,
                served_identifier=unit.identifier if unit is not None else law.identifier,
                resolution=resolution,
                law=refs[law.id],
                level=unit.level if unit is not None else "law",
                num=unit.num if unit is not None else None,
                heading=unit.heading if unit is not None else law.official_title,
            )
            for identifier, (law, unit, resolution) in answers.items()
        }

    def law_sources(self, law_identifier: str) -> LawSources | None:
        parsed = parse_identifier(law_identifier)
        if parsed is None or parsed.kind == "sComp":
            return None
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return None
        volume_package = f"STATUTE-{law.stat_volume}"
        volume_loaded = law.source_collection == "STATUTE" or self._session.scalar(
            select(Law.id).where(Law.source_collection == "STATUTE", Law.stat_volume == law.stat_volume).limit(1)
        ) is not None or self._session.scalar(
            select(SourceCheck.id).where(SourceCheck.collection == "STATUTE", SourceCheck.newest_package == volume_package).limit(1)
        ) is not None
        plaw_package = None
        plaw_uslm = False
        if law.kind in ("pl", "pvtl") and law.congress is not None and law.number is not None and law.congress >= FIRST_PLAW_CONGRESS:
            plaw_package = f"PLAW-{law.congress}{'publ' if law.kind == 'pl' else 'pvtl'}{law.number}"
            plaw_uslm = law.kind == "pl" and law.congress >= FIRST_PLAW_USLM_CONGRESS
        return LawSources(
            law_identifier=law.identifier,
            served_from=law.source_collection,
            package=law.source_package,
            provenance_identifiers=law.provenance_identifiers,
            volume=law.stat_volume,
            volume_package=volume_package,
            volume_loaded=volume_loaded,
            plaw_package=plaw_package,
            plaw_uslm=plaw_uslm,
        )

    # -- helpers

    def _law_by_alias(self, law_identifier: str) -> Law | None:
        return self._session.scalars(
            select(Law).join(LawAlias, LawAlias.law_id == Law.id).where(LawAlias.identifier == law_identifier)
        ).first()

    def _law_by_congress_number(self, congress: int, number: int) -> Law | None:
        """`/us/sComp/{c}/{n}` names a public law, or a chapter before 1901."""
        law = self._law_by_alias(f"/us/pl/{congress}/{number}")
        if law is not None:
            return law
        return self._session.scalars(
            select(Law).where(Law.congress == congress, Law.chapter == number, Law.kind == "act")
            .order_by(Law.id)
        ).first()

    def _resolve_under(self, law: Law, parsed: ParsedIdentifier, base: str) -> UnitResult | None:
        requested = parsed.law_identifier + parsed.path
        segments = list(parsed.segments)
        # 1. exact
        for cut in range(len(segments), 0, -1):
            candidate = law.identifier + "/" + "/".join(segments[:cut])
            unit = self._unit(law, candidate)
            if unit is None:
                continue
            rest = segments[cut:]
            if not rest:
                return self._unit_result(law, unit, requested, base, provision_path=None)
            # 2. a stored prefix; below a section the rest is cut from the XML.
            if unit.level == "section":
                return self._unit_result(
                    law, unit, requested, base,
                    provision_path=requested if base == "exact" else candidate + "/" + "/".join(rest),
                )
            return self._unit_result(law, unit, requested, "prefix", provision_path=None)
        # 3. the section-number index
        if parsed.section_num is not None:
            unit = self._section_by_number(law, parsed.section_num)
            if unit is not None:
                below = "/".join(parsed.below_section)
                provision_path = f"{unit.identifier}/{below}" if below else None
                return self._unit_result(law, unit, requested, "section_number", provision_path=provision_path)
        # 2 again: the law itself is the longest stored prefix.
        return self._law_result(law, requested, "prefix")

    def _unit(self, law: Law, identifier: str) -> Unit | None:
        return self._session.scalars(
            select(Unit).where(Unit.law_id == law.id, Unit.identifier == identifier, Unit.occurrence == 1)
        ).first()

    def _section_by_number(self, law: Law, section_num: str) -> Unit | None:
        return self._session.scalars(
            select(Unit)
            .where(Unit.law_id == law.id, Unit.level == "section", Unit.section_num == section_num, Unit.occurrence == 1)
            .order_by(Unit.seq)
        ).first()

    def _children(self, law: Law, parent_identifier: str | None) -> tuple[UnitRef, ...]:
        rows = self._session.scalars(
            select(Unit)
            .where(Unit.law_id == law.id, Unit.parent_identifier.is_(None) if parent_identifier is None else Unit.parent_identifier == parent_identifier, Unit.occurrence == 1)
            .order_by(Unit.seq)
        ).all()
        return tuple(self._unit_ref(u) for u in rows)

    def _occurrences(self, law: Law, identifier: str) -> int:
        return int(
            self._session.scalar(
                select(func.count()).select_from(Unit).where(Unit.law_id == law.id, Unit.identifier == identifier)
            )
            or 0
        )

    def _law_result(self, law: Law, requested: str, resolution: str) -> UnitResult:
        """`text` and `xml` are always empty for a law: the answer is its
        table of contents in every format, and `Law.xml` (a deferred column)
        is not read (ADR-0019)."""
        ref = self._law_ref(law, title_origin=True)
        pages = self._session.scalars(
            select(StatPage.page).where(StatPage.law_id == law.id).order_by(StatPage.starts_here.desc(), StatPage.id)
        ).all()
        return UnitResult(
            requested_identifier=requested,
            served_identifier=law.identifier,
            resolution=resolution,
            law=ref,
            level="law",
            num=None,
            heading=law.official_title,
            xml="",
            text="",
            content_hash=law.content_hash,
            ancestors=(),
            children=self._children(law, None),
            pages=tuple(PageRef(law.stat_volume, p) for p in pages),
            provision=None,
        )

    def _unit_result(
        self, law: Law, unit: Unit, requested: str, resolution: str, *, provision_path: str | None
    ) -> UnitResult:
        provision = None
        if unit.level == "section":
            xml = unit.xml or ""
            text = unit.text or ""
            digest = unit.content_hash or law.content_hash
            if provision_path and provision_path != unit.identifier:
                fragment = fragment_by_identifier(xml, provision_path)
                if fragment is not None:
                    provision = Provision(provision_path, True, serialize(fragment), plain_text(fragment))
                else:
                    provision = Provision(provision_path, False)
                    if resolution == "exact":
                        resolution = "prefix"
            children: tuple[UnitRef, ...] = ()
        else:
            # A hierarchy node: its table of contents in every format; `xml`
            # and `text` are always empty and `Law.xml` is not read (ADR-0019).
            xml = ""
            text = ""
            digest = unit.content_hash or law.content_hash
            children = self._children(law, unit.identifier)
        pages = [unit.first_page] if unit.first_page else []
        pages += [p for p in unit.pages if p not in pages]
        return UnitResult(
            requested_identifier=requested,
            served_identifier=unit.identifier,
            resolution=resolution,
            law=self._law_ref(law, title_origin=True),
            level=unit.level,
            num=unit.num,
            heading=unit.heading,
            xml=xml,
            text=text,
            content_hash=digest,
            ancestors=tuple(
                UnitRef(a["identifier"], a["level"], a.get("num"), a.get("heading"), False)
                for a in (unit.ancestors or [])
            ),
            children=children,
            pages=tuple(PageRef(law.stat_volume, p) for p in pages),
            provision=provision,
            occurrences=self._occurrences(law, unit.identifier),
        )

    def _law_ref(self, law: Law, aliases: Sequence[str] | None = None, *, title_origin: bool = False) -> LawRef:
        """`aliases`, when the caller has read them, in the order this reads them.
        `title_origin` reads the law's `law_title_origins` row (ADR-0045)."""
        if aliases is None:
            aliases = self._session.scalars(
                select(LawAlias.identifier).where(LawAlias.law_id == law.id).order_by(LawAlias.is_primary.desc(), LawAlias.identifier)
            ).all()
        return LawRef(
            identifier=law.identifier,
            kind=law.kind,
            congress=law.congress,
            number=law.number,
            chapter=law.chapter,
            enacted=law.enacted,
            doc_type=law.doc_type,
            official_title=law.official_title,
            short_titles=tuple(law.short_titles or ()),
            stat_volume=law.stat_volume,
            stat_page_first=law.stat_page_first,
            stat_page_last=law.stat_page_last,
            citation=law.citation,
            source_collection=law.source_collection,
            source_package=law.source_package,
            source_granule=law.source_granule,
            provenance_text=law.provenance_text,
            provenance_identifiers=law.provenance_identifiers,
            content_hash=law.content_hash,
            aliases=tuple(aliases),
            title_origin=self._title_origin(law) if title_origin else None,
        )

    def _title_origin(self, law: Law) -> TitleOrigin | None:
        """The law's `original_bill` finding, while the stored law is the one
        it was made for (same `content_hash`) and its long title is unchanged."""
        row = self._session.get(LawTitleOrigin, law.identifier)
        if (
            row is None
            or row.status != "original_bill"
            or row.content_hash != law.content_hash
            or row.enacted_title != law.official_title
            or row.package is None
        ):
            return None
        return TitleOrigin(
            bill=row.bill or "",
            package=row.package,
            version=row.version or "",
            introduced_words=row.introduced_words or 0,
            enacted_words=row.enacted_words or 0,
            original_share=row.original_share or 0.0,
            kept_share=row.kept_share or 0.0,
            located_in=tuple(
                UnitRef(u["identifier"], u["level"], u.get("num"), u.get("heading"), u["level"] == "section")
                for u in (row.located_in or [])
            ),
        )

    @staticmethod
    def _unit_ref(unit: Unit) -> UnitRef:
        return UnitRef(unit.identifier, unit.level, unit.num, unit.heading, unit.level == "section", unit.occurrence)

    # --------------------------------------------------------------- compiled

    def compilations_for_law(self, law_identifier: str) -> list[CompRef]:
        parsed = parse_identifier(law_identifier)
        if parsed is None:
            return []
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return []
        return [self._comp_ref(c) for c in self._comps_of(law)]

    def _comps_of(self, law: Law) -> list[Comp]:
        clauses = [Comp.law_id == law.id]
        if law.congress is not None:
            if law.kind == "pl" and law.number is not None:
                clauses.append((Comp.law_congress == law.congress) & (Comp.law_number == law.number))
            if law.kind == "act" and law.chapter is not None:
                clauses.append((Comp.law_congress == law.congress) & (Comp.law_number == law.chapter))
        return list(self._session.scalars(select(Comp).where(or_(*clauses)).order_by(Comp.file_id)).all())

    def get_comp(self, file_id: str) -> CompRef | None:
        comp = self._session.scalars(
            select(Comp).where(or_(Comp.file_id == file_id, Comp.package_id == file_id))
        ).first()
        return self._comp_ref(comp, with_versions=True) if comp is not None else None

    def list_comps(self, *, law_identifier: str | None = None, q: str | None = None, limit: int = 50) -> list[CompRef]:
        if law_identifier:
            return self.compilations_for_law(law_identifier)[:limit]
        stmt = select(Comp)
        if q:
            needle = _title_query(q)
            if not needle:
                return []
            like = f"%{needle}%"
            comps = self._session.scalars(
                stmt.where(
                    or_(
                        Comp.title.ilike(like),
                        Comp.display_title.ilike(like),
                        cast(Comp.short_titles, Text).ilike(like),
                    )
                )
            ).all()
            lowered = needle.lower()
            ranked = sorted(comps, key=lambda c: _comp_order(_title_match(lowered, [c.title, *_popular_names(c)]), c))
            return [self._comp_ref(c) for c in ranked[:limit]]
        stmt = stmt.order_by(Comp.display_title, Comp.file_id).limit(limit)
        return [self._comp_ref(c) for c in self._session.scalars(stmt).all()]

    def act_matches(self, query: str, *, limit: int = 5) -> list[ActMatch]:
        needle = _title_query(query)
        words = re.findall(r"\w+", needle.lower())
        if all(word in GENERIC_TITLE_WORDS or word.isdigit() for word in words):
            return []
        lowered = needle.lower()
        like = f"%{needle}%"

        comps = self._session.scalars(
            select(Comp).where(or_(Comp.display_title.ilike(like), cast(Comp.short_titles, Text).ilike(like)))
        ).all()
        scored = sorted(((_title_match(lowered, _popular_names(c)), c) for c in comps), key=lambda pair: _comp_order(*pair))
        # (score, laws after compilations on a tie, compilation, law)
        candidates: list[tuple[int, int, Comp | None, Law | None]] = []
        prefixes: set[str] = set()
        for score, comp in scored:
            if score > 2 or comp.identifier_prefix in prefixes:
                continue
            prefixes.add(comp.identifier_prefix)
            candidates.append((score, 0, comp, self._law_of_comp(comp)))
            if len(candidates) == limit:
                break
        laws_with_comps = {law.id for _, _, _, law in candidates if law is not None}

        # Ids and titles only: a common word is in thousands of short titles.
        rows = self._session.execute(
            select(Law.id, Law.short_titles).where(cast(Law.short_titles, Text).ilike(like)).order_by(Law.id)
        ).all()
        law_scores = sorted(
            (score, law_id)
            for law_id, titles in rows
            if law_id not in laws_with_comps and (score := _title_match(lowered, titles or ())) <= 2
        )
        for score, law_id in law_scores[:limit]:
            candidates.append((score, 1, None, self._session.get(Law, law_id)))

        candidates.sort(key=lambda c: (c[0], c[1]))
        return [self._act_match(comp, law) for _, _, comp, law in candidates[:limit]]

    def _law_of_comp(self, comp: Comp) -> Law | None:
        if comp.law_id is not None:
            return self._session.get(Law, comp.law_id)
        if comp.law_congress is not None and comp.law_number is not None:
            return self._law_by_congress_number(comp.law_congress, comp.law_number)
        return None

    def _act_match(self, comp: Comp | None, law: Law | None) -> ActMatch:
        """One card's worth: `comp`, `law`, or both."""
        law_ref = self._law_ref(law) if law is not None else None
        if comp is not None:
            short_titles = tuple(comp.short_titles or ()) or (law_ref.short_titles if law_ref else ())
            title = act_title(comp.display_title, comp.partial_of) or (short_titles[0] if short_titles else comp.identifier_prefix)
        elif law_ref is not None:
            short_titles = law_ref.short_titles
            title = short_titles[0] if short_titles else law_ref.label
        else:
            raise ValueError("an act match needs a compilation or a law")
        return ActMatch(
            title=title,
            short_titles=short_titles,
            compilation=self._comp_ref(comp) if comp is not None else None,
            law=law_ref,
            canonical_usc=self._canonical_usc(law_ref.aliases) if law_ref is not None else None,
        )

    def _canonical_usc(self, aliases: Sequence[str]) -> CanonicalUscRef | None:
        """The section whose Short Title note names the act as enacting the
        short title, else the first section (in identifier order) whose source
        credit names it as enacting the section."""
        aliases = list(aliases)
        if not aliases:
            return None
        refs = self._short_title_note(aliases) or self._enacting_source_credit(aliases)
        if not refs:
            return None
        first = refs[0]
        citing = self._session.scalar(
            select(func.count(func.distinct(Citation.from_identifier))).where(Citation.to_law.in_(aliases))
        )
        return CanonicalUscRef(
            identifier=first.from_identifier,
            citation=first.from_citation,
            heading=first.from_heading,
            context=first.context,
            note_topic=first.note_topic,
            history=tuple(
                CanonicalUscHistoryItem(identifier=r.to_identifier, label=history_ref_label(r.to_identifier), date=r.to_date)
                for r in refs
            ),
            citing_sections_count=int(citing or 0),
        )

    def _short_title_note(self, aliases: list[str]) -> list[Citation] | None:
        """The refs of the first Short Title note that names one of `aliases`
        before its first Statutes at Large page."""
        short_title = and_(Citation.context == "note", Citation.note_topic == "shortTitle")
        cited_in = select(Citation.from_identifier).where(short_title, Citation.to_law.in_(aliases))
        rows = self._session.scalars(
            select(Citation)
            .where(short_title, Citation.from_identifier.in_(cited_in))
            .order_by(Citation.from_identifier, Citation.seq)
        ).all()
        wanted = set(aliases)
        for _, section_rows in itertools.groupby(rows, key=lambda r: r.from_identifier):
            for run in _runs(list(section_rows)):
                if _names_the_enactment(run, wanted):
                    return run
        return None

    def _enacting_source_credit(self, aliases: list[str]) -> list[Citation] | None:
        """The whole source credit of the first section whose credit names
        one of `aliases` before its first Statutes at Large page."""
        source_credit = Citation.context == "sourceCredit"
        cited_in = select(Citation.from_identifier).where(source_credit, Citation.to_law.in_(aliases))
        first_page = (
            select(Citation.from_identifier.label("section"), func.min(Citation.seq).label("seq"))
            .where(source_credit, Citation.to_kind == "stat", Citation.from_identifier.in_(cited_in))
            .group_by(Citation.from_identifier)
            .subquery()
        )
        section = self._session.scalar(
            select(Citation.from_identifier)
            .outerjoin(first_page, first_page.c.section == Citation.from_identifier)
            .where(
                source_credit,
                Citation.to_law.in_(aliases),
                or_(first_page.c.seq.is_(None), Citation.seq < first_page.c.seq),
            )
            .order_by(Citation.from_identifier)
            .limit(1)
        )
        if section is None:
            return None
        return list(
            self._session.scalars(
                select(Citation).where(source_credit, Citation.from_identifier == section).order_by(Citation.seq)
            ).all()
        )

    def get_comp_unit(self, identifier: str, *, through: str | None = None, wanted: str = "json") -> CompUnitResult | None:
        parsed = parse_identifier(identifier)
        if parsed is None or parsed.kind != "sComp":
            return None
        comps = list(
            self._session.scalars(
                select(Comp).where(Comp.identifier_prefix == parsed.law_identifier).order_by(Comp.file_id)
            ).all()
        )
        if not comps:
            return None
        versions: list[CompVersion] = []
        for comp in comps:
            version = self._version_of(comp, through)
            if version is not None:
                versions.append(version)
        if not versions:
            return None
        pinned = through is not None
        requested = parsed.law_identifier + parsed.path
        if not parsed.path:
            return self._comp_root(versions, requested, "exact", pinned)
        version_ids = [v.id for v in versions]
        segments = list(parsed.segments)
        for cut in range(len(segments), 0, -1):
            candidate = parsed.law_identifier + "/" + "/".join(segments[:cut])
            unit = self._session.scalars(
                select(CompUnit).where(CompUnit.comp_version_id.in_(version_ids), CompUnit.identifier == candidate)
                .order_by(CompUnit.comp_version_id)
            ).first()
            if unit is None:
                continue
            rest = segments[cut:]
            if not rest:
                return self._comp_unit_result(unit, requested, "exact", pinned, provision_path=None)
            if unit.level == "section":
                return self._comp_unit_result(unit, requested, "exact", pinned, provision_path=requested)
            return self._comp_unit_result(unit, requested, "prefix", pinned, provision_path=None)
        if parsed.section_num is not None:
            unit = self._session.scalars(
                select(CompUnit)
                .where(CompUnit.comp_version_id.in_(version_ids), CompUnit.level == "section", CompUnit.section_num == parsed.section_num)
                .order_by(CompUnit.comp_version_id, CompUnit.seq)
            ).first()
            if unit is not None:
                below = "/".join(parsed.below_section)
                path = f"{unit.identifier}/{below}" if below else None
                return self._comp_unit_result(unit, requested, "section_number", pinned, provision_path=path)
        return self._comp_root(versions, requested, "prefix", pinned)

    def compiled_counterparts(self, law_identifier: str, section_num: str | None) -> list[CompCounterpart]:
        parsed = parse_identifier(law_identifier)
        if parsed is None:
            return []
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return []
        out: list[CompCounterpart] = []
        for comp in self._comps_of(law):
            version = self._version_of(comp, None)
            if version is None:
                continue
            ref = self._comp_ref(comp)
            vref = self._version_ref(version)
            if section_num is None:
                out.append(CompCounterpart(ref, vref, comp.identifier_prefix, "compilation", None, comp.display_title, (), None))
                continue
            for unit in self._session.scalars(
                select(CompUnit)
                .where(CompUnit.comp_version_id == version.id, CompUnit.level == "section", CompUnit.section_num == section_num)
                .order_by(CompUnit.seq)
            ).all():
                out.append(CompCounterpart(ref, vref, unit.identifier, unit.level, unit.num, unit.heading, tuple(unit.usc_refs or ()), unit.content_hash))
        return out

    def enacted_counterpart(self, comp_prefix: str, section_num: str | None) -> UnitResult | None:
        parsed = parse_identifier(comp_prefix)
        if parsed is None or parsed.kind != "sComp" or parsed.congress is None or parsed.number is None:
            return None
        law = self._law_by_congress_number(parsed.congress, parsed.number)
        if law is None:
            return None
        if section_num is None:
            return self._law_result(law, law.identifier, "exact")
        unit = self._section_by_number(law, section_num)
        if unit is None:
            return None
        return self._unit_result(law, unit, unit.identifier, "exact", provision_path=None)

    def comp_toc(self, identifier_prefix: str, *, through: str | None = None) -> CompToc | None:
        comps = self._session.scalars(
            select(Comp).where(Comp.identifier_prefix == identifier_prefix).order_by(Comp.file_id)
        ).all()
        versions = [v for v in (self._version_of(c, through) for c in comps) if v is not None]
        if not versions:
            return None
        whole = next((v for v in versions if v.comp.partial_of is None), None)
        ordered = [whole] if whole is not None else sorted(
            versions, key=lambda v: (title_order(v.comp.partial_of), v.comp.file_id)
        )
        position = {v.id: index for index, v in enumerate(ordered)}
        rows = self._session.execute(
            select(CompUnit.comp_version_id, CompUnit.seq, CompUnit.identifier, CompUnit.level, CompUnit.num, CompUnit.heading)
            .where(CompUnit.comp_version_id.in_(list(position)))
        ).all()
        rows = sorted(rows, key=lambda r: (position[r.comp_version_id], r.seq))
        return CompToc(
            identifier_prefix=identifier_prefix,
            current_through_pl=ordered[0].current_through_pl,
            units=tuple(UnitRef(r.identifier, r.level, r.num, r.heading, r.level == "section") for r in rows),
        )

    def comp_titles(self) -> list[CompTitle]:
        rows = self._session.execute(
            select(
                Comp.file_id, Comp.package_id, Comp.identifier_prefix, Comp.display_title, Comp.title,
                Comp.partial_of, CompVersion.current_through_pl,
            )
            .outerjoin(CompVersion, (CompVersion.comp_id == Comp.id) & CompVersion.is_current.is_(True))
            .order_by(Comp.display_title, Comp.file_id, CompVersion.id.desc())
        ).all()
        seen: set[str] = set()
        out: list[CompTitle] = []
        for r in rows:
            if r.file_id in seen:
                continue
            seen.add(r.file_id)
            out.append(CompTitle(r.file_id, r.package_id, r.identifier_prefix, r.display_title, r.title, r.partial_of, r.current_through_pl))
        return out

    # -- helpers

    def _version_of(self, comp: Comp, through: str | None) -> CompVersion | None:
        stmt = select(CompVersion).where(CompVersion.comp_id == comp.id)
        if through is None:
            stmt = stmt.where(CompVersion.is_current.is_(True)).order_by(CompVersion.id.desc())
        else:
            stmt = stmt.where(CompVersion.current_through_pl == through.replace("–", "-")).order_by(CompVersion.id.desc())
        return self._session.scalars(stmt).first()

    def _comp_children(self, version_id: int, parent_identifier: str | None) -> tuple[UnitRef, ...]:
        rows = self._session.scalars(
            select(CompUnit)
            .where(CompUnit.comp_version_id == version_id, CompUnit.parent_identifier.is_(None) if parent_identifier is None else CompUnit.parent_identifier == parent_identifier)
            .order_by(CompUnit.seq)
        ).all()
        return tuple(UnitRef(u.identifier, u.level, u.num, u.heading, u.level == "section") for u in rows)

    def _comp_root(self, versions: list[CompVersion], requested: str, resolution: str, pinned: bool) -> CompUnitResult:
        """The compilation itself: the whole-act file when one exists, else
        every per-title file gathered in title order (ADR-0007, decision 8)."""
        whole = next((v for v in versions if v.comp.partial_of is None), None)
        if whole is not None:
            return self._comp_root_result(whole, requested, resolution, pinned)
        return self._gathered_root_result(versions, requested, resolution, pinned)

    def _comp_root_result(self, version: CompVersion, requested: str, resolution: str, pinned: bool) -> CompUnitResult:
        """`text` and `xml` are always empty for the compilation: the answer
        is its table of contents in every format, and `CompVersion.xml` (a
        deferred column) is not read (ADR-0019)."""
        comp = version.comp
        return CompUnitResult(
            requested_identifier=requested,
            served_identifier=comp.identifier_prefix,
            resolution=resolution,
            comp=self._comp_ref(comp),
            version=self._version_ref(version),
            pinned=pinned,
            level="compilation",
            num=None,
            heading=comp.display_title,
            xml="",
            text="",
            content_hash=version.content_hash,
            ancestors=(),
            children=self._comp_children(version.id, None),
            usc_refs=(),
            provision=None,
        )

    def _gathered_root_result(self, versions: list[CompVersion], requested: str, resolution: str, pinned: bool) -> CompUnitResult:
        """An act served title by title and having no whole-act file: the root
        is the files gathered in title order. `comp` is the first file with
        the act's title in place of its own and no `partial_of`; `version` is
        that file's; `children` are every file's top-level units; the hash
        is over the files' hashes. Nothing here reads a version's `xml`."""
        ordered = sorted(versions, key=lambda v: (title_order(v.comp.partial_of), v.comp.file_id))
        first = ordered[0].comp
        files = tuple(self._comp_ref(v.comp) for v in ordered)
        position = {v.id: index for index, v in enumerate(ordered)}
        rows = list(
            self._session.scalars(
                select(CompUnit).where(CompUnit.comp_version_id.in_(list(position)), CompUnit.parent_identifier.is_(None))
            ).all()
        )
        rows.sort(key=lambda u: (position[u.comp_version_id], u.seq))
        short_titles: list[str] = []
        for text in first.short_titles or ():
            trimmed = act_title(text, first.partial_of) or text
            if trimmed not in short_titles:
                short_titles.append(trimmed)
        comp = dataclasses.replace(
            files[0],
            display_title=act_title(first.display_title, first.partial_of),
            short_titles=tuple(short_titles),
            partial_of=None,
        )
        digest = hashlib.sha256(":".join(v.content_hash for v in ordered).encode("utf-8")).hexdigest()
        return CompUnitResult(
            requested_identifier=requested,
            served_identifier=first.identifier_prefix,
            resolution=resolution,
            comp=comp,
            version=self._version_ref(ordered[0]),
            pinned=pinned,
            level="compilation",
            num=None,
            heading=comp.display_title,
            xml="",
            text="",
            content_hash=digest,
            ancestors=(),
            children=tuple(UnitRef(u.identifier, u.level, u.num, u.heading, u.level == "section") for u in rows),
            usc_refs=(),
            provision=None,
            files=files,
        )

    def _comp_unit_result(
        self, unit: CompUnit, requested: str, resolution: str, pinned: bool, *, provision_path: str | None
    ) -> CompUnitResult:
        version = unit.version
        comp = version.comp
        provision = None
        if unit.level == "section":
            xml = unit.xml or ""
            text = unit.text or ""
            if provision_path and provision_path != unit.identifier:
                fragment = fragment_by_identifier(xml, provision_path)
                if fragment is not None:
                    provision = Provision(provision_path, True, serialize(fragment), plain_text(fragment))
                else:
                    provision = Provision(provision_path, False)
                    if resolution == "exact":
                        resolution = "prefix"
            children: tuple[UnitRef, ...] = ()
        else:
            # A hierarchy node: its table of contents in every format; `xml`
            # and `text` are always empty and `CompVersion.xml` is not read
            # (ADR-0019).
            xml = ""
            text = ""
            children = self._comp_children(version.id, unit.identifier)
        return CompUnitResult(
            requested_identifier=requested,
            served_identifier=unit.identifier,
            resolution=resolution,
            comp=self._comp_ref(comp),
            version=self._version_ref(version),
            pinned=pinned,
            level=unit.level,
            num=unit.num,
            heading=unit.heading,
            xml=xml,
            text=text,
            content_hash=unit.content_hash or version.content_hash,
            ancestors=tuple(
                UnitRef(a["identifier"], a["level"], a.get("num"), a.get("heading"), False)
                for a in (unit.ancestors or [])
            ),
            children=children,
            usc_refs=tuple(unit.usc_refs or ()),
            provision=provision,
            section_num=unit.section_num,
        )

    def _comp_ref(self, comp: Comp, *, with_versions: bool = False) -> CompRef:
        current = self._version_of(comp, None)
        versions: tuple[CompVersionRef, ...] = ()
        if with_versions:
            versions = tuple(
                self._version_ref(v)
                for v in self._session.scalars(
                    select(CompVersion).where(CompVersion.comp_id == comp.id).order_by(CompVersion.id)
                ).all()
            )
        law_identifier = None
        if comp.law_id is not None:
            law_identifier = self._session.scalar(select(Law.identifier).where(Law.id == comp.law_id))
        elif comp.law_congress is not None and comp.law_number is not None:
            law = self._law_by_congress_number(comp.law_congress, comp.law_number)
            law_identifier = law.identifier if law is not None else None
        return CompRef(
            file_id=comp.file_id,
            package_id=comp.package_id,
            identifier_prefix=comp.identifier_prefix,
            law_congress=comp.law_congress,
            law_number=comp.law_number,
            law_identifier=law_identifier,
            title=comp.title,
            display_title=comp.display_title,
            short_titles=tuple(comp.short_titles or ()),
            approved_date=comp.approved_date,
            partial_of=comp.partial_of,
            current=self._version_ref(current) if current is not None else None,
            versions=versions,
        )

    @staticmethod
    def _version_ref(version: CompVersion) -> CompVersionRef:
        return CompVersionRef(
            id=version.id,
            current_through_pl=version.current_through_pl,
            current_through_date=version.current_through_date,
            govinfo_last_modified=version.govinfo_last_modified,
            fetched_at=version.fetched_at,
            content_hash=version.content_hash,
            is_current=version.is_current,
        )

    # ---------------------------------------------------------------- indexes

    def cited_by(self, identifier: str, *, contexts: Sequence[str] | None = None,
                 limit: int = 50, offset: int = 0) -> CitedBy | None:
        stat = parse_stat_page(identifier)
        if stat is not None:
            target = and_(Citation.to_volume == stat.volume, Citation.to_page == stat.page)
            return self._cited_by(identifier, identifier, None, (identifier,), None, None, target, contexts, limit, offset)
        lettered = parse_lettered_page(identifier)
        if lettered is not None:
            target = and_(Citation.to_kind == "stat", Citation.to_identifier == lettered.identifier)
            requested = lettered.identifier
            return self._cited_by(requested, requested, None, (requested,), None, None, target, contexts, limit, offset)
        parsed = parse_identifier(identifier)
        if parsed is None or parsed.kind == "sComp":
            return None
        law = self._law_by_alias(parsed.law_identifier)
        law_ref = self._law_ref(law) if law is not None else None
        aliases = law_ref.aliases if law_ref is not None else (parsed.law_identifier,)
        section_num = parsed.section_num
        below = "/".join(parsed.below_section) or None
        clauses = [Citation.to_law.in_(list(aliases))]
        if section_num is not None:
            clauses.append(Citation.to_section_num == section_num)
            if below:
                tail = f"/s{section_num}/{below}"
                clauses.append(or_(Citation.to_path.like(f"%{tail}"), Citation.to_path.like(f"%{tail}/%")))
        elif parsed.path:
            # A hierarchy node: refs written with that hierarchy, at it or under it.
            clauses.append(or_(Citation.to_path == parsed.path, Citation.to_path.like(f"{parsed.path}/%")))
        requested = parsed.law_identifier + parsed.path
        law_identifier = law_ref.identifier if law_ref is not None else parsed.law_identifier
        return self._cited_by(requested, law_identifier, law_ref, tuple(aliases), section_num, below, and_(*clauses), contexts, limit, offset)

    def _cited_by(self, requested, law_identifier, law_ref, aliases, section_num, below, target, contexts, limit, offset) -> CitedBy:
        where = [target]
        if contexts:
            where.append(Citation.context.in_(list(contexts)))
        total = int(self._session.scalar(select(func.count(func.distinct(Citation.from_identifier))).where(*where)) or 0)
        context_rows = self._session.execute(
            select(Citation.context, func.count()).where(*where).group_by(Citation.context)
        ).all()
        labels = self._session.scalars(
            select(Citation.release_label).where(*where).distinct().order_by(Citation.release_label)
        ).all()
        page = self._session.scalars(
            select(Citation.from_identifier).where(*where).distinct().order_by(Citation.from_identifier).limit(limit).offset(offset)
        ).all()
        sections: list[CitingSection] = []
        if page:
            rows = self._session.scalars(
                select(Citation).where(*where, Citation.from_identifier.in_(page)).order_by(Citation.from_identifier, Citation.seq)
            ).all()
            by_section: dict[str, list[Citation]] = {}
            for row in rows:
                by_section.setdefault(row.from_identifier, []).append(row)
            for from_identifier in page:
                group = by_section.get(from_identifier, [])
                if not group:
                    continue
                first = group[0]
                sections.append(
                    CitingSection(
                        identifier=from_identifier,
                        citation=first.from_citation,
                        heading=first.from_heading,
                        release_label=first.release_label,
                        refs=tuple(self._citation_ref(r) for r in group),
                    )
                )
        return CitedBy(
            requested_identifier=requested,
            law_identifier=law_identifier,
            law=law_ref,
            aliases=aliases,
            section_num=section_num,
            below=below,
            sections=tuple(sections),
            total=total,
            contexts={c: int(n) for c, n in sorted(context_rows)},
            release_labels=tuple(labels),
        )

    @staticmethod
    def _citation_ref(row: Citation) -> CitationRef:
        return CitationRef(
            from_identifier=row.from_identifier,
            release_label=row.release_label,
            context=row.context,
            note_topic=row.note_topic,
            seq=row.seq,
            to_identifier=row.to_identifier,
            to_kind=row.to_kind,
            to_law=row.to_law,
            to_section_num=row.to_section_num,
            to_congress=row.to_congress,
            to_number=row.to_number,
            to_chapter=row.to_chapter,
            to_date=row.to_date,
        )

    def _law_aliases_for(self, law_identifier: str) -> tuple[Law | None, tuple[str, ...]]:
        parsed = parse_identifier(law_identifier)
        if parsed is None or parsed.kind == "sComp":
            return None, ()
        law = self._law_by_alias(parsed.law_identifier)
        if law is None:
            return None, (parsed.law_identifier,)
        aliases = self._session.scalars(select(LawAlias.identifier).where(LawAlias.law_id == law.id)).all()
        return law, tuple(aliases)

    def source_credit_evidence(self, law_identifier: str, section_num: str | None) -> tuple[SourceCreditEvidence, ...]:
        _, aliases = self._law_aliases_for(law_identifier)
        if not aliases:
            return ()
        clauses = [Citation.context == "sourceCredit", Citation.to_law.in_(list(aliases))]
        if section_num is not None:
            clauses.append(Citation.to_section_num == section_num)
        citing = self._session.execute(
            select(Citation.from_identifier, Citation.release_label, Citation.to_identifier)
            .where(*clauses).order_by(Citation.from_identifier, Citation.seq)
        ).all()
        if not citing:
            return ()
        cites: dict[tuple[str, str], list[str]] = {}
        for from_identifier, label, to_identifier in citing:
            cites.setdefault((from_identifier, label), []).append(to_identifier)
        credit_rows = self._session.scalars(
            select(Citation)
            .where(
                Citation.context == "sourceCredit",
                Citation.to_kind.in_(["pl", "pvtl", "act"]),
                Citation.from_identifier.in_(sorted({k[0] for k in cites})),
            )
            .order_by(Citation.from_identifier, Citation.seq)
        ).all()
        laws: dict[tuple[str, str], list[LawCite]] = {}
        for row in credit_rows:
            key = (row.from_identifier, row.release_label)
            if key not in cites:
                continue
            laws.setdefault(key, []).append(
                LawCite(row.to_law or row.to_identifier, row.to_kind, row.to_congress, row.to_number, row.to_chapter, row.to_date, row.seq)
            )
        return tuple(
            SourceCreditEvidence(from_identifier=key[0], release_label=key[1], cites=tuple(hrefs), laws=tuple(laws.get(key, ())))
            for key, hrefs in cites.items()
        )

    def _pl_of(self, law_identifier: str) -> tuple[int, int] | None:
        """The (congress, number) a classification table would write for the law."""
        law, aliases = self._law_aliases_for(law_identifier)
        if law is not None:
            if law.kind == "pl" and law.congress is not None and law.number is not None:
                return law.congress, law.number
            return None
        parsed = parse_identifier(law_identifier)
        if parsed is not None and parsed.kind == "pl" and parsed.congress is not None and parsed.number is not None:
            return parsed.congress, parsed.number
        return None

    def classification_rows(self, law_identifier: str, section_num: str | None = None) -> tuple[ClassificationRow, ...]:
        pl = self._pl_of(law_identifier)
        if pl is None:
            return ()
        clauses = [ClassificationEntry.pl_congress == pl[0], ClassificationEntry.pl_num == pl[1]]
        if section_num is not None:
            clauses.append(ClassificationEntry.pl_section_num == section_num)
        rows = self._session.scalars(
            select(ClassificationEntry).where(*clauses)
            .order_by(ClassificationEntry.congress, ClassificationEntry.session, ClassificationEntry.row_seq)
        ).all()
        return tuple(self._classification_row(r) for r in rows)

    def classification_amendments(self, law_identifier: str, section_num: str | None) -> tuple[ClassificationRow, ...]:
        pl = self._pl_of(law_identifier)
        if pl is None:
            return ()
        own = [ClassificationEntry.pl_congress == pl[0], ClassificationEntry.pl_num == pl[1], ClassificationEntry.usc_identifier.is_not(None)]
        if section_num is not None:
            own.append(ClassificationEntry.pl_section_num == section_num)
        targets = select(ClassificationEntry.usc_identifier).where(*own).distinct()
        later = or_(
            ClassificationEntry.pl_congress > pl[0],
            and_(ClassificationEntry.pl_congress == pl[0], ClassificationEntry.pl_num > pl[1]),
        )
        rows = self._session.scalars(
            select(ClassificationEntry)
            .where(ClassificationEntry.usc_identifier.in_(targets), later)
            .order_by(ClassificationEntry.pl_congress, ClassificationEntry.pl_num, ClassificationEntry.row_seq)
        ).all()
        return tuple(self._classification_row(r) for r in rows)

    @staticmethod
    def _classification_row(row: ClassificationEntry) -> ClassificationRow:
        return ClassificationRow(
            congress=row.congress,
            session=row.session,
            row_seq=row.row_seq,
            usc_identifier=row.usc_identifier,
            title_num=row.title_num,
            section_raw=row.section_raw,
            is_note=row.is_note,
            action=row.action,
            description_raw=row.description_raw,
            act_name=row.act_name,
            pl_congress=row.pl_congress,
            pl_num=row.pl_num,
            pl_section_raw=row.pl_section_raw or "",
            pl_section_num=row.pl_section_num,
            stat_volume=row.stat_volume,
            stat_page_labels=tuple(row.stat_page_labels or ()),
        )

    def index_coverage(self, law_identifier: str) -> IndexCoverage:
        law, aliases = self._law_aliases_for(law_identifier)
        primary = law.identifier if law is not None else law_identifier
        cited = False
        if aliases:
            cited = self._session.scalar(select(Citation.id).where(Citation.to_law.in_(list(aliases))).limit(1)) is not None
        classified = tables_cover = False
        pl = self._pl_of(law_identifier)
        if pl is not None:
            classified = self._session.scalar(
                select(ClassificationEntry.id).where(ClassificationEntry.pl_congress == pl[0], ClassificationEntry.pl_num == pl[1]).limit(1)
            ) is not None
            tables_cover = any(
                self._classification_file_ref(f).covers(pl[1])
                for f in self._session.scalars(select(ClassificationFile).where(ClassificationFile.congress == pl[0], ClassificationFile.kind == "pl")).all()
            )
        return IndexCoverage(law_identifier=primary, cited=cited, classified=classified, tables_cover=tables_cover)

    def enacted_dates(self, law_identifiers: Sequence[str]) -> dict[str, datetime.date]:
        wanted = [i for i in dict.fromkeys(law_identifiers) if i]
        if not wanted:
            return {}
        rows = self._session.execute(
            select(LawAlias.identifier, Law.enacted).join(Law, Law.id == LawAlias.law_id)
            .where(LawAlias.identifier.in_(wanted), Law.enacted.is_not(None))
        ).all()
        return {identifier: enacted for identifier, enacted in rows}

    def citation_index_status(self) -> CitationIndexStatus:
        rows = int(self._session.scalar(select(func.count()).select_from(Citation)) or 0)
        sections = int(self._session.scalar(select(func.count(func.distinct(Citation.from_identifier)))) or 0)
        titles = int(self._session.scalar(select(func.count(func.distinct(Citation.from_title)))) or 0)
        labels = self._session.execute(
            select(Citation.release_label, func.count()).group_by(Citation.release_label).order_by(func.count().desc(), Citation.release_label)
        ).all()
        # A check that loaded nothing (`--if-changed`, the revision unchanged)
        # has `packages_seen` 0; the load's row is the one with shards.
        newest = select(SourceCheck).where(SourceCheck.collection == "USCODE").order_by(SourceCheck.checked_at.desc(), SourceCheck.id.desc())
        check = self._session.scalars(newest).first()
        load = self._session.scalars(newest.where(SourceCheck.packages_seen > 0)).first()
        return CitationIndexStatus(
            rows=rows,
            citing_sections=sections,
            titles=titles,
            release_labels=tuple((label, int(n)) for label, n in labels),
            loaded_at=load.checked_at if load is not None else None,
            checked_at=check.checked_at if check is not None else None,
            dataset_revision=load.newest_package if load is not None else None,
        )

    @staticmethod
    def _classification_file_ref(f: ClassificationFile) -> ClassificationFileRef:
        return ClassificationFileRef(
            congress=f.congress,
            session=f.session,
            session_label=f.session_label,
            kind=f.kind,
            source_url=f.source_url,
            covered_laws_text=f.covered_laws_text,
            covered_ranges=tuple(f.covered_ranges or ()),
            first_law=f.first_law,
            last_law=f.last_law,
            prepared_date=f.prepared_date,
            stat_volume=f.stat_volume,
            row_count=f.row_count,
            upstream_fetched_at=f.upstream_fetched_at,
            mirrored_at=f.mirrored_at,
        )

    def classification_status(self) -> ClassificationStatus:
        files = self._session.scalars(
            select(ClassificationFile).order_by(ClassificationFile.congress.desc(), ClassificationFile.session.desc())
        ).all()
        rows = int(self._session.scalar(select(func.count()).select_from(ClassificationEntry)) or 0)
        return ClassificationStatus(
            files=tuple(self._classification_file_ref(f) for f in files),
            rows=rows,
            congresses=tuple(sorted({f.congress for f in files})),
            last_check=self.last_classification_check(),
        )

    def last_classification_check(self) -> ClassificationCheckInfo | None:
        row = self._session.scalars(
            select(ClassificationCheck).order_by(ClassificationCheck.checked_at.desc(), ClassificationCheck.id.desc())
        ).first()
        if row is None:
            return None
        return ClassificationCheckInfo(
            checked_at=row.checked_at,
            ok=row.ok,
            source_url=row.source_url,
            congress=row.congress,
            files_seen=row.files_seen,
            files_loaded=row.files_loaded,
            files_unchanged=row.files_unchanged,
            rows_loaded=row.rows_loaded,
            upstream_checked_at=row.upstream_checked_at,
            upstream_covered_text=row.upstream_covered_text,
            error=row.error,
        )

    # ----------------------------------------------------------------- status

    def collection_status(self, collection: str) -> CollectionStatus:
        if collection == "COMPS":
            packages = int(self._session.scalar(select(func.count()).select_from(Comp)) or 0)
            latest = self._session.execute(
                select(Comp.package_id, CompVersion.fetched_at)
                .join(CompVersion, CompVersion.comp_id == Comp.id)
                .order_by(CompVersion.govinfo_last_modified.desc().nullslast(), CompVersion.id.desc())
            ).first()
            units = int(self._session.scalar(select(func.count()).select_from(CompUnit)) or 0)
            return CollectionStatus(
                collection="COMPS",
                packages_loaded=packages,
                latest_package=latest[0] if latest else None,
                latest_loaded_at=latest[1] if latest else None,
                laws=0,
                units=units,
            )
        if collection == "PLAW":
            return self._plaw_status()
        rows = self._session.execute(
            select(Law.source_package, Law.stat_volume, func.count(Law.id), func.max(Law.loaded_at))
            .where(Law.source_collection == collection)
            .group_by(Law.source_package, Law.stat_volume)
            .order_by(Law.stat_volume.desc())
        ).all()
        units = int(
            self._session.scalar(
                select(func.count()).select_from(Unit).join(Law, Law.id == Unit.law_id).where(Law.source_collection == collection)
            )
            or 0
        )
        return CollectionStatus(
            collection=collection,
            packages_loaded=len(rows),
            latest_package=rows[0][0] if rows else None,
            latest_loaded_at=rows[0][3] if rows else None,
            laws=sum(r[2] for r in rows),
            units=units,
            volumes=tuple(sorted(r[1] for r in rows)),
        )

    def _plaw_status(self) -> CollectionStatus:
        """One package per law: the count per congress, the newest law by
        (congress, number), and the volumes the laws print in."""
        by_congress = self._session.execute(
            select(Law.congress, func.count(Law.id))
            .where(Law.source_collection == "PLAW")
            .group_by(Law.congress)
            .order_by(Law.congress)
        ).all()
        latest = self._session.execute(
            select(Law.source_package, Law.loaded_at)
            .where(Law.source_collection == "PLAW")
            .order_by(Law.congress.desc(), Law.number.desc())
            .limit(1)
        ).first()
        units = int(
            self._session.scalar(
                select(func.count()).select_from(Unit).join(Law, Law.id == Unit.law_id).where(Law.source_collection == "PLAW")
            )
            or 0
        )
        volumes = self._session.scalars(
            select(Law.stat_volume).where(Law.source_collection == "PLAW").distinct().order_by(Law.stat_volume)
        ).all()
        laws = sum(int(n) for _, n in by_congress)
        return CollectionStatus(
            collection="PLAW",
            packages_loaded=laws,
            latest_package=latest[0] if latest else None,
            latest_loaded_at=latest[1] if latest else None,
            laws=laws,
            units=units,
            volumes=tuple(int(v) for v in volumes),
            laws_by_congress=tuple((int(c), int(n)) for c, n in by_congress if c is not None),
        )

    def last_source_check(self, collection: str) -> SourceCheckInfo | None:
        row = self._session.scalars(
            select(SourceCheck).where(SourceCheck.collection == collection).order_by(SourceCheck.checked_at.desc(), SourceCheck.id.desc())
        ).first()
        if row is None:
            return None
        return SourceCheckInfo(
            collection=row.collection,
            checked_at=row.checked_at,
            ok=row.ok,
            newest_last_modified=row.newest_last_modified,
            newest_package=row.newest_package,
            packages_seen=row.packages_seen,
            new_packages=tuple(row.new_packages or ()),
            error=row.error,
        )

    def latest_law(self, kind: str) -> LatestLaw | None:
        row = self._session.execute(
            select(
                Law.identifier, Law.kind, Law.congress, Law.number, Law.chapter, Law.enacted,
                Law.citation, Law.short_titles, Law.official_title, Law.source_collection,
            )
            .where(Law.kind == kind, Law.congress.is_not(None), Law.number.is_not(None))
            .order_by(Law.congress.desc(), Law.number.desc())
            .limit(1)
        ).first()
        if row is None:
            return None
        short_titles = row.short_titles or []
        return LatestLaw(
            identifier=row.identifier,
            label=law_label(row.kind, row.congress, row.number, row.chapter, row.enacted),
            enacted=row.enacted,
            citation=row.citation,
            title=(short_titles[0] if short_titles else None) or row.official_title,
            source_collection=row.source_collection,
            congress=row.congress,
            number=row.number,
        )

    def pending_law(self, identifier: str) -> PendingLaw | None:
        row = self._session.get(PendingLawRow, identifier)
        return self._pending_of(row) if row is not None else None

    def pending_laws_after(self, congress: int, number: int) -> list[PendingLaw]:
        rows = self._session.scalars(
            select(PendingLawRow)
            .where(
                or_(
                    PendingLawRow.congress > congress,
                    and_(PendingLawRow.congress == congress, PendingLawRow.number > number),
                )
            )
            .order_by(PendingLawRow.congress, PendingLawRow.number)
        ).all()
        return [self._pending_of(row) for row in rows]

    @staticmethod
    def _pending_of(row: PendingLawRow) -> PendingLaw:
        return PendingLaw(
            identifier=row.identifier,
            congress=row.congress,
            number=row.number,
            bill_type=row.bill_type,
            bill_number=row.bill_number,
            title=row.title,
            action_date=row.action_date,
            congress_gov_url=row.congress_gov_url,
            checked_at=row.checked_at,
            forms=tuple(
                TextForm(label=form["label"], url=form["url"])
                for form in (row.forms or [])
                if isinstance(form, dict) and form.get("label") and form.get("url")
            ),
        )

    # --------------------------------------------------------------- congresses

    def congresses_overview(self) -> CongressesOverview:
        summaries = self.congress_summaries()
        return CongressesOverview(
            total_congresses=len(summaries),
            total_laws=sum(s.total_laws for s in summaries),
            total_public_laws=sum(s.public_laws for s in summaries),
            total_private_laws=sum(s.private_laws for s in summaries),
            total_chapter_acts=sum(s.chapter_acts for s in summaries),
            total_sections=sum(s.section_count for s in summaries),
            total_compilations=sum(s.compilations_count for s in summaries),
            congresses=tuple(summaries),
        )

    def data_stamp(self) -> DataStamp | None:
        row = self._session.get(DataVersion, 1)
        return (row.version, row.changed_at) if row is not None else None

    def congress_summaries(self) -> tuple[CongressSummary, ...]:
        """Every Congress from the 1st to the latest, at the current stamp:
        the set this process holds, else the stored rows, else computed.
        While another request computes, the held set is served, older or not."""
        global _summaries_held
        stamp = self.data_stamp()
        held = _summaries_held
        if held is not None and stamp is not None and held[0] == stamp:
            return held[1]
        stored = self.stored_summaries(stamp) if stamp is not None else None
        if stored is not None:
            _summaries_held = (stamp, stored)
            return stored
        if not _summaries_computing.acquire(blocking=False):
            if held is not None:
                return held[1]
            _summaries_computing.acquire()
        try:
            held = _summaries_held
            if held is not None and held[0] == stamp:
                return held[1]
            summaries = self.compute_congress_summaries()
            if stamp is not None:
                _summaries_held = (stamp, summaries)
            return summaries
        finally:
            _summaries_computing.release()

    def compute_congress_summaries(self) -> tuple[CongressSummary, ...]:
        return tuple(self._congress_summaries(None, self._latest_congress()))

    def stored_summaries(self, stamp: DataStamp) -> tuple[CongressSummary, ...] | None:
        rows = self._session.scalars(select(CongressSummaryRow).order_by(CongressSummaryRow.congress)).all()
        if not rows or any((r.version, r.changed_at) != stamp for r in rows):
            return None
        return tuple(summary_from_json(r.summary) for r in rows)

    def _latest_congress(self) -> int:
        """The latest Congress with a loaded or a pending law; 0 for none."""
        return max(
            self._session.scalar(select(func.max(Law.congress))) or 0,
            self._session.scalar(select(func.max(PendingLawRow.congress))) or 0,
        )

    def _congress_summaries(self, only: int | None, latest: int) -> list[CongressSummary]:
        """Every Congress from the 1st to `latest`, or only `only` (none when
        it is past `latest`), in a fixed number of queries whatever the number
        of Congresses."""
        wanted = range(1, latest + 1) if only is None else [only] if 1 <= only <= latest else []
        if not wanted:
            return []

        def of(stmt, column):
            return stmt.where(column == only) if only is not None else stmt

        laws = {
            row[0]: row[1:]
            for row in self._session.execute(
                of(
                    select(
                        Law.congress,
                        func.count(Law.id),
                        func.count(case((Law.kind == "pl", 1))),
                        func.count(case((Law.kind == "pvtl", 1))),
                        func.count(case((Law.kind == "act", 1))),
                        func.count(case((and_(Law.kind == "act", Law.public_private == "public"), 1))),
                        func.count(case((and_(Law.kind == "act", Law.public_private == "private"), 1))),
                    )
                    .where(Law.congress.is_not(None))
                    .group_by(Law.congress),
                    Law.congress,
                )
            ).tuples()
        }
        # The first and last approval date within the Congress's term; an OCR
        # date (32 Stat. 1337 reads 1110-04-16) or a placeholder (0001-01-01)
        # is left out.
        enacted: dict[int, list[datetime.date]] = defaultdict(list)
        for c, day in self._session.execute(
            of(select(Law.congress, Law.enacted).where(Law.congress.is_not(None), Law.enacted.is_not(None)).distinct(), Law.congress)
        ).tuples():
            start, end = congress_term(c)
            if start <= day <= end:
                enacted[c].append(day)
        volumes: dict[int, set[int]] = defaultdict(set)
        for c, volume in self._session.execute(
            of(select(Law.congress, Law.stat_volume).where(Law.congress.is_not(None)).distinct(), Law.congress)
        ).tuples():
            volumes[c].add(volume)
        sections = {
            c: n
            for c, n in self._session.execute(
                of(
                    select(Law.congress, func.count(Unit.id))
                    .join(Unit, Unit.law_id == Law.id)
                    .where(Law.congress.is_not(None), Unit.level == "section")
                    .group_by(Law.congress),
                    Law.congress,
                )
            ).tuples()
        }
        comp_files: dict[int, int] = defaultdict(int)
        compiled: dict[int, set[int]] = defaultdict(set)
        for comp, law_id in self._comp_laws(only).items():
            comp_files[comp.law_congress] += 1
            if law_id is not None:
                compiled[comp.law_congress].add(law_id)
        classified = {
            c: n
            for c, n in self._session.execute(
                of(
                    select(Law.congress, func.count(func.distinct(Law.id)))
                    .join(ClassificationEntry, and_(ClassificationEntry.pl_congress == Law.congress, ClassificationEntry.pl_num == Law.number))
                    .where(Law.kind == "pl")
                    .group_by(Law.congress),
                    Law.congress,
                )
            ).tuples()
        }
        sessions: dict[int, list[int]] = defaultdict(list)
        for c, session in self._session.execute(
            of(select(ClassificationFile.congress, ClassificationFile.session), ClassificationFile.congress)
            .order_by(ClassificationFile.congress, ClassificationFile.session)
        ).tuples():
            sessions[c].append(session)
        cited = {
            row[0]: row[1:]
            for row in self._session.execute(
                of(
                    select(Law.congress, func.count(func.distinct(Law.id)), func.count(func.distinct(Citation.from_identifier)))
                    .select_from(Citation)
                    .join(LawAlias, LawAlias.identifier == Citation.to_law)
                    .join(Law, Law.id == LawAlias.law_id)
                    .where(Law.congress.is_not(None))
                    .group_by(Law.congress),
                    Law.congress,
                )
            ).tuples()
        }
        pending = {
            c: n
            for c, n in self._session.execute(
                of(select(PendingLawRow.congress, func.count()).group_by(PendingLawRow.congress), PendingLawRow.congress)
            ).tuples()
        }

        summaries = []
        for c in wanted:
            total, pl, pvtl, acts, public_acts, private_acts = laws.get(c, (0, 0, 0, 0, 0, 0))
            days = enacted.get(c)
            first, last = (min(days), max(days)) if days else (None, None)
            start_year, end_year = congress_years(c)
            cited_laws, citing_sections = cited.get(c, (0, 0))
            summaries.append(
                CongressSummary(
                    congress=c,
                    ordinal=congress_ordinal(c),
                    start_year=start_year,
                    end_year=end_year,
                    first_enacted=first,
                    last_enacted=last,
                    total_laws=total,
                    public_laws=pl,
                    private_laws=pvtl,
                    chapter_acts=acts,
                    public_acts=public_acts,
                    private_acts=private_acts,
                    volumes=tuple(sorted(volumes.get(c, ()))),
                    section_count=sections.get(c, 0),
                    compilations_count=comp_files.get(c, 0),
                    compiled_laws_count=len(compiled.get(c, ())),
                    classified_laws_count=classified.get(c, 0),
                    classification_sessions=tuple(sessions.get(c, ())),
                    cited_laws_count=cited_laws,
                    citing_sections_count=citing_sections,
                    pending_laws_count=pending.get(c, 0),
                )
            )
        return summaries

    def _comp_laws(self, congress: int | None) -> dict[Comp, int | None]:
        """Each compilation (of `congress`, or all) and the id of the law it
        compiles: `Comp.law_id`, else what `_law_by_congress_number` finds,
        read in at most three queries. A compilation loaded before its law has
        no `law_id`."""
        stmt = select(Comp)
        if congress is not None:
            stmt = stmt.where(Comp.law_congress == congress)
        comps = self._session.scalars(stmt.where(Comp.law_congress.is_not(None))).all()
        unlinked = [c for c in comps if c.law_id is None and c.law_number is not None]
        by_alias: dict[str, int] = {}
        by_chapter: dict[tuple[int, int], int] = {}
        if unlinked:
            by_alias = {
                alias: law_id
                for alias, law_id in self._session.execute(
                    select(LawAlias.identifier, LawAlias.law_id).where(
                        LawAlias.identifier.in_({f"/us/pl/{c.law_congress}/{c.law_number}" for c in unlinked})
                    )
                ).tuples()
            }
            for law_id, c, chapter in self._session.execute(
                select(Law.id, Law.congress, Law.chapter)
                .where(
                    Law.kind == "act",
                    Law.congress.in_({c.law_congress for c in unlinked}),
                    Law.chapter.in_({c.law_number for c in unlinked}),
                )
                .order_by(Law.id)
            ).tuples():
                by_chapter.setdefault((c, chapter), law_id)
        found: dict[Comp, int | None] = {}
        for comp in comps:
            if comp.law_id is not None or comp.law_number is None:
                found[comp] = comp.law_id
            else:
                found[comp] = by_alias.get(f"/us/pl/{comp.law_congress}/{comp.law_number}") or by_chapter.get(
                    (comp.law_congress, comp.law_number)
                )
        return found

    def congress_detail(
        self,
        congress: int,
        *,
        kind: str | None = None,
        public_private: str | None = None,
        has_comp: bool = False,
        cited: bool = False,
        classified: bool = False,
        q: str | None = None,
        sort: str = "sequence",
        limit: int = 100,
        offset: int = 0,
    ) -> CongressDetail | None:
        summaries = self.congress_summaries()
        latest = len(summaries)
        if not 1 <= congress <= latest:
            return None
        pending = tuple(
            self._pending_of(row)
            for row in self._session.scalars(
                select(PendingLawRow).where(PendingLawRow.congress == congress).order_by(PendingLawRow.number)
            )
        )
        comps_of_law: dict[int, list[Comp]] = defaultdict(list)
        for comp, law_id in sorted(self._comp_laws(congress).items(), key=lambda item: item[0].file_id):
            if law_id is not None:
                comps_of_law[law_id].append(comp)

        stmt = select(Law).where(Law.congress == congress)
        if kind in ("pl", "pvtl", "act"):
            stmt = stmt.where(Law.kind == kind)
        if public_private in ("public", "private"):
            numbered = "pl" if public_private == "public" else "pvtl"
            stmt = stmt.where(or_(Law.kind == numbered, and_(Law.kind == "act", Law.public_private == public_private)))
        if has_comp:
            stmt = stmt.where(Law.id.in_(list(comps_of_law)))
        if cited:
            stmt = stmt.where(
                select(Citation.id).join(LawAlias, LawAlias.identifier == Citation.to_law).where(LawAlias.law_id == Law.id).exists()
            )
        if classified:
            stmt = stmt.where(
                Law.kind == "pl",
                select(ClassificationEntry.id)
                .where(ClassificationEntry.pl_congress == Law.congress, ClassificationEntry.pl_num == Law.number)
                .exists(),
            )
        if q and q.strip():
            needle = f"%{q.strip()}%"
            stmt = stmt.where(
                or_(
                    Law.official_title.ilike(needle),
                    cast(Law.short_titles, Text).ilike(needle),
                    Law.citation.ilike(needle),
                    Law.identifier.ilike(needle),
                )
            )
        if sort == "date":
            stmt = stmt.order_by(Law.enacted.asc().nullslast(), Law.stat_volume, Law.seq_in_volume, Law.id)
        elif sort == "sections":
            count = select(func.count(Unit.id)).where(Unit.law_id == Law.id, Unit.level == "section").scalar_subquery()
            stmt = stmt.order_by(count.desc(), Law.stat_volume, Law.seq_in_volume, Law.id)
        else:
            stmt = stmt.order_by(Law.stat_volume, Law.seq_in_volume, Law.number.asc().nullslast(), Law.chapter.asc().nullslast(), Law.id)
        total = int(self._session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = list(self._session.scalars(stmt.offset(offset).limit(limit)).all())

        return CongressDetail(
            summary=summaries[congress - 1],
            latest_congress=latest,
            volume_starts=self._volume_starts(congress),
            laws=self._congress_law_items(congress, rows, comps_of_law),
            pending_laws=pending,
            total=total,
            limit=limit,
            offset=offset,
        )

    def _volume_starts(self, congress: int) -> tuple[VolumeStart, ...]:
        """Per volume, the lowest numeric first page of the Congress's laws in
        it; a volume where none has a numeric first page has no page."""
        first: dict[int, int | None] = {}
        for volume, page in self._session.execute(
            select(Law.stat_volume, Law.stat_page_first).where(Law.congress == congress).distinct()
        ).tuples():
            number = int(page) if page and page.isdigit() else None
            held = first.get(volume)
            first[volume] = number if held is None else (held if number is None else min(held, number))
        return tuple(VolumeStart(volume, str(page) if page is not None else None) for volume, page in sorted(first.items()))

    def _congress_law_items(
        self, congress: int, rows: Sequence[Law], comps_of_law: dict[int, list[Comp]]
    ) -> tuple[CongressLawItem, ...]:
        """The page's laws with their counts, in six queries for the page."""
        if not rows:
            return ()
        ids = [law.id for law in rows]
        public_numbers = [law.number for law in rows if law.kind == "pl" and law.number is not None]
        sections = {
            law_id: n
            for law_id, n in self._session.execute(
                select(Unit.law_id, func.count(Unit.id)).where(Unit.law_id.in_(ids), Unit.level == "section").group_by(Unit.law_id)
            ).tuples()
        }
        entries: dict[int, tuple[int, int]] = {}
        titles: dict[tuple[str, int], set[str]] = defaultdict(set)
        if public_numbers:
            entries = {
                number: (n, session)
                for number, n, session in self._session.execute(
                    select(ClassificationEntry.pl_num, func.count(ClassificationEntry.id), func.min(ClassificationEntry.session))
                    .where(ClassificationEntry.pl_congress == congress, ClassificationEntry.pl_num.in_(public_numbers))
                    .group_by(ClassificationEntry.pl_num)
                ).tuples()
            }
            for number, title in self._session.execute(
                select(ClassificationEntry.pl_num, ClassificationEntry.title_num)
                .where(
                    ClassificationEntry.pl_congress == congress,
                    ClassificationEntry.pl_num.in_(public_numbers),
                    ClassificationEntry.title_num.is_not(None),
                )
                .distinct()
            ).tuples():
                titles[("pl", number)].add(title)
        citing = {
            law_id: n
            for law_id, n in self._session.execute(
                select(LawAlias.law_id, func.count(func.distinct(Citation.from_identifier)))
                .join(LawAlias, LawAlias.identifier == Citation.to_law)
                .where(LawAlias.law_id.in_(ids))
                .group_by(LawAlias.law_id)
            ).tuples()
        }
        for law_id, title in self._session.execute(
            select(LawAlias.law_id, Citation.from_title)
            .join(LawAlias, LawAlias.identifier == Citation.to_law)
            .where(LawAlias.law_id.in_(ids))
            .distinct()
        ).tuples():
            titles[("law", law_id)].add(title)

        items = []
        for law in rows:
            classification = entries.get(law.number) if law.kind == "pl" else None
            usc_titles = titles.get(("law", law.id), set())
            if law.kind == "pl":
                usc_titles = usc_titles | titles.get(("pl", law.number), set())
            items.append(
                CongressLawItem(
                    identifier=law.identifier,
                    kind=law.kind,
                    public_private=law.public_private,
                    congress=law.congress,
                    number=law.number,
                    chapter=law.chapter,
                    label=law_label(law.kind, law.congress, law.number, law.chapter, law.enacted),
                    citation=law.citation,
                    volume=law.stat_volume,
                    page_first=law.stat_page_first,
                    enacted=law.enacted,
                    official_title=law.official_title,
                    short_titles=tuple(law.short_titles or ()),
                    section_count=sections.get(law.id, 0),
                    compilations=tuple(self._comp_ref(comp) for comp in comps_of_law.get(law.id, ())),
                    usc_classifications_count=classification[0] if classification else 0,
                    classification_session=classification[1] if classification else None,
                    usc_titles=tuple(sorted(usc_titles, key=_usc_title_order)),
                    usc_citing_sections_count=citing.get(law.id, 0),
                )
            )
        return tuple(items)
