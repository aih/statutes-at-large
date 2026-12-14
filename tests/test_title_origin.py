"""`title-origins` (ADR-0045): whether a law's long title is the one its bill
was introduced with, over a text that replaced the bill's own.

H.R. 2347 of the 119th Congress as introduced is a committed fixture
(`tests/fixtures/bills/BILLS-119hr2347ih.xml`). Public Law 119-155 is built
here through the models in its shape: a long title equal to the introduced
bill's, two divisions of other text, and the introduced text as division C.
Public Law 116-20 is loaded from the committed enrolled H.R. 2157."""

from __future__ import annotations

import datetime
import shutil

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db import models  # noqa: F401
from db.base import Base, make_engine
from db.models import Law, LawAlias, LawTitleOrigin, Unit
from ingest.load import _write_law
from ingest.plaw_text import parse_enrolled_bill
from ingest.title_origin import (
    NO_BILL,
    NO_VERSION,
    ORIGINAL_BILL,
    ORIGINAL_SHARE_LIMIT,
    SAME_TITLE,
    TITLE_CHANGED,
    Bill,
    DirectoryBills,
    GovInfoBills,
    bill_of_package,
    bill_of_xml,
    parse_bill_xml,
    run,
    xml_url,
)
from params import share_label, title_origin_sentence
from tests.conftest import FIXTURES, PLAW_FIXTURES

INTRODUCED = FIXTURES / "bills" / "BILLS-119hr2347ih.xml"
ENROLLED_2157 = FIXTURES / "bills" / "BILLS-116hr2157enr.xml"
NOW = datetime.datetime(2026, 12, 9, tzinfo=datetime.UTC)
TITLE_2347 = (
    "To amend the Internal Revenue Code of 1986 to exclude from gross income any damages, other than punitive "
    "damages, received on account of any sexual acts or sexual contact."
)


def _introduced():
    return parse_bill_xml(INTRODUCED.read_bytes(), "BILLS-119hr2347ih", "ih")


def _bill_xml(title: str, body_text: str) -> str:
    """A bill.dtd file with a title and one section of text."""
    return (
        '<?xml version="1.0"?>\n<bill bill-stage="Introduced-in-House"><form>'
        f"<official-title>{title}</official-title></form>"
        f'<legis-body><section><enum>1.</enum><text>{body_text}</text></section></legis-body></bill>\n'
    )


@pytest.fixture()
def factory():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    engine.dispose()


def _filler(session) -> list[str]:
    """Section texts of Public Law 116-20, loaded from the enrolled bill, to
    stand in for the enacted text that replaced H.R. 2347's."""
    record = parse_enrolled_bill(
        ENROLLED_2157.read_text(encoding="utf-8"), congress=116, number=20, bill_type="HR", bill_number="2157",
        enacted=datetime.date(2019, 6, 6),
    )
    _write_law(session, record, NOW)
    session.commit()
    law = session.scalars(select(Law).where(Law.identifier == "/us/pl/116/20")).one()
    return [u.text for u in law.units if u.level == "section" and u.text]


def _law_119_155(session, filler: list[str]) -> Law:
    """Public Law 119-155 in the shape GovInfo's enrolled H.R. 2347 has:
    divisions A and B of other text and the introduced bill's text as
    division C, under the introduced bill's long title."""
    base = "/us/pl/119/155"
    law = Law(
        identifier=base, kind="pl", congress=119, number=155, public_private="public",
        enacted=datetime.date(2026, 12, 3), doc_type="An Act", official_title=TITLE_2347,
        short_titles=["Bipartisan American Affordability and Jobs Act of 2026"], stat_volume=140,
        source_collection="BILLS", source_package="BILLS-119hr2347enr", seq_in_volume=155,
        provenance_text="gpo-uslm", provenance_identifiers="gpo-uslm", xml="<bill/>", content_hash="h1", loaded_at=NOW,
    )
    law.aliases.append(LawAlias(identifier=base, is_primary=True))
    seq = 0

    def add(identifier, level, num, heading, ancestors, text=None):
        nonlocal seq
        seq += 1
        law.units.append(
            Unit(
                identifier=identifier, parent_identifier=ancestors[-1]["identifier"] if ancestors else None,
                level=level, num=num, heading=heading, section_num=num if level == "section" else None,
                seq=seq, depth=len(ancestors) + 1, ancestors=ancestors, xml="<section/>" if text else None,
                text=text, content_hash=f"u{seq}" if text else None,
            )
        )

    half = len(filler) // 2
    for letter, texts in (("A", filler[:half]), ("B", filler[half:])):
        division = {"identifier": f"{base}/d{letter}", "level": "division", "num": letter, "heading": f"Division {letter}"}
        add(division["identifier"], "division", letter, division["heading"], [])
        for i, text in enumerate(texts, start=1):
            add(f"{base}/d{letter}/s{i}", "section", str(i), None, [division], text)
    division = {"identifier": f"{base}/dC", "level": "division", "num": "C", "heading": "Survivor Justice Tax Prevention Act"}
    add(division["identifier"], "division", "C", division["heading"], [])
    add(f"{base}/dC/s3001", "section", "3001", None, [division], _introduced().text)
    session.add(law)
    session.commit()
    return law


# ------------------------------------------------------------------ reading


def test_the_bill_comes_from_a_bills_package_or_a_plaw_files_marginal_note():
    assert bill_of_package("BILLS-119hr2347enr") == Bill(119, "hr", "2347")
    assert bill_of_package("PLAW-118publ22") is None
    xml = (PLAW_FIXTURES / "PLAW-118publ22.xml").read_text(encoding="utf-8")
    assert bill_of_xml(xml) == Bill(118, "hr", "6363")
    assert Bill(119, "hr", "2347").label == "H.R. 2347" and Bill(118, "hjres", "26").label == "H.J.Res. 26"
    assert xml_url("BILLS-119hr2347ih") == (
        "https://www.govinfo.gov/content/pkg/BILLS-119hr2347ih/xml/BILLS-119hr2347ih.xml"
    )


def test_the_introduced_bill_is_read_from_gpos_bill_xml():
    introduced = _introduced()
    assert introduced.title == TITLE_2347
    assert introduced.text.startswith("1. Short title This Act may be cited as the Survivor Justice Tax Prevention Act .")
    assert parse_bill_xml("<html><body>Page Not Found</body></html>", "x", "ih") is None


def test_govinfo_is_asked_for_each_version_in_turn_and_a_not_found_page_is_no_version():
    import httpx

    asked = []

    def handler(request):
        asked.append(request.url.path.rsplit("/", 1)[-1])
        if "2347is" in request.url.path:
            return httpx.Response(200, content=INTRODUCED.read_bytes())
        if "2347ih" in request.url.path:
            return httpx.Response(200, text="<html><body>Page Not Found</body></html>")
        return httpx.Response(404)

    with GovInfoBills(httpx.Client(transport=httpx.MockTransport(handler)), pause=0) as source:
        found = source.first_version(Bill(119, "hr", "2347"))
        assert found is not None and found.version == "is" and found.title == TITLE_2347
        assert asked == ["BILLS-119hr2347ih.xml", "BILLS-119hr2347is.xml"]
        assert source.first_version(Bill(119, "hr", "1")) is None


# ---------------------------------------------------------------- finding


def test_public_law_119_155_has_its_long_title_from_the_original_bill(factory, tmp_path):
    shutil.copy(INTRODUCED, tmp_path / INTRODUCED.name)
    with factory() as session:
        law = _law_119_155(session, _filler(session))
        report = run(session, DirectoryBills(tmp_path), identifiers=[law.identifier], now=NOW, echo=lambda *_: None)
        row = session.get(LawTitleOrigin, "/us/pl/119/155")
    assert report.statuses == {ORIGINAL_BILL: 1}
    assert row.status == ORIGINAL_BILL and row.bill == "/us/bill/119/hr/2347"
    assert row.package == "BILLS-119hr2347ih" and row.version == "ih"
    assert row.introduced_title == TITLE_2347 == row.enacted_title
    assert row.kept_share == 1.0 and 0 < row.original_share < ORIGINAL_SHARE_LIMIT
    assert [u["identifier"] for u in row.located_in] == ["/us/pl/119/155/dC"]
    assert report.original_bill[0]["located_in"] == ["/us/pl/119/155/dC"]


def test_a_bill_enacted_as_introduced_keeps_its_title_without_a_note(factory, tmp_path):
    with factory() as session:
        filler = _filler(session)
        law = session.scalars(select(Law).where(Law.identifier == "/us/pl/116/20")).one()
        (tmp_path / "BILLS-116hr2157ih.xml").write_text(_bill_xml(law.official_title, " ".join(filler)))
        report = run(session, DirectoryBills(tmp_path), congresses=[116], now=NOW, echo=lambda *_: None)
        row = session.get(LawTitleOrigin, "/us/pl/116/20")
    assert report.statuses == {SAME_TITLE: 1}
    assert row.original_share > 0.9 and row.located_in == []


def test_a_replaced_text_under_the_same_title_is_flagged_and_a_changed_title_is_not(factory, tmp_path):
    other = "Section 104(a)(2) of the Internal Revenue Code of 1986 is amended by striking the words named in this bill and inserting other words."
    with factory() as session:
        _filler(session)
        law = session.scalars(select(Law).where(Law.identifier == "/us/pl/116/20")).one()
        (tmp_path / "BILLS-116hr2157ih.xml").write_text(_bill_xml(law.official_title.upper() + "  ", other))
        run(session, DirectoryBills(tmp_path), congresses=[116], now=NOW, echo=lambda *_: None)
        row = session.get(LawTitleOrigin, "/us/pl/116/20")
        assert row.status == ORIGINAL_BILL and row.original_share == 0.0 and row.located_in == []
        (tmp_path / "BILLS-116hr2157ih.xml").write_text(_bill_xml("To amend the Internal Revenue Code of 1986.", other))
        run(session, DirectoryBills(tmp_path), congresses=[116], force=True, now=NOW, echo=lambda *_: None)
        session.refresh(row)
        assert row.status == TITLE_CHANGED and row.located_in == []


def test_a_law_is_read_again_only_when_its_stored_text_changes(factory, tmp_path):
    shutil.copy(INTRODUCED, tmp_path / INTRODUCED.name)
    with factory() as session:
        law = _law_119_155(session, _filler(session))
        source = DirectoryBills(tmp_path)
        quiet = {"now": NOW, "echo": lambda *_: None}
        assert run(session, source, congresses=[119], **quiet).laws_read == 1
        assert run(session, source, congresses=[119], **quiet).laws_read == 0
        law.content_hash = "h2"
        session.commit()
        assert run(session, source, congresses=[119], **quiet).laws_read == 1


def test_a_law_with_no_bill_or_no_early_version_is_recorded_as_such(factory, tmp_path):
    with factory() as session:
        _filler(session)
        run(session, DirectoryBills(tmp_path), congresses=[116], now=NOW, echo=lambda *_: None)
        assert session.get(LawTitleOrigin, "/us/pl/116/20").status == NO_VERSION
        law = session.scalars(select(Law).where(Law.identifier == "/us/pl/116/20")).one()
        law.source_collection, law.source_package, law.content_hash = "PLAW", "PLAW-116publ20", "other"
        law.xml = "<pLaw><main><longTitle><officialTitle>A title.</officialTitle></longTitle></main></pLaw>"
        session.commit()
        run(session, DirectoryBills(tmp_path), congresses=[116], now=NOW, echo=lambda *_: None)
        assert session.get(LawTitleOrigin, "/us/pl/116/20").status == NO_BILL


# ---------------------------------------------------------------- serving


def test_the_law_page_says_the_long_title_is_from_the_original_bill(factory, tmp_path):
    from fastapi.testclient import TestClient

    from main import app
    from storage import get_repository
    from storage.postgres import PostgresRepository

    shutil.copy(INTRODUCED, tmp_path / INTRODUCED.name)
    with factory() as session:
        law = _law_119_155(session, _filler(session))
        run(session, DirectoryBills(tmp_path), identifiers=[law.identifier], now=NOW, echo=lambda *_: None)

    def override():
        with factory() as session:
            yield PostgresRepository(session)

    previous = app.dependency_overrides.get(get_repository)
    app.dependency_overrides[get_repository] = override
    try:
        with TestClient(app) as client:
            body = client.get("/api/v1/us/pl/119/155").json()
            section = client.get("/api/v1/us/pl/119/155/dC/s3001").json()
            other = client.get("/api/v1/us/pl/116/20").json()
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_repository, None)
        else:
            app.dependency_overrides[get_repository] = previous
    origin = body["law"]["long_title_origin"]
    assert origin["bill"] == "/us/bill/119/hr/2347" and origin["package"] == "BILLS-119hr2347ih"
    assert origin["located_in"] == ["/us/pl/119/155/dC"]
    share = share_label(origin["original_share"])
    assert origin["note"] == (
        "The long title is from the original bill. H.R. 2347 as introduced (BILLS-119hr2347ih) has the same "
        f"long title; its text is {share} of the enacted text, in division C."
    )
    assert section["law"]["long_title_origin"]["note"] == origin["note"]
    assert other["law"]["long_title_origin"] is None


def test_a_changed_long_title_drops_the_note(factory, tmp_path):
    from storage.postgres import PostgresRepository

    shutil.copy(INTRODUCED, tmp_path / INTRODUCED.name)
    with factory() as session:
        law = _law_119_155(session, _filler(session))
        run(session, DirectoryBills(tmp_path), identifiers=[law.identifier], now=NOW, echo=lambda *_: None)
        repo = PostgresRepository(session)
        assert repo._law_ref(law, title_origin=True).title_origin is not None
        assert repo._law_ref(law).title_origin is None
        law.official_title = "A corrected title."
        session.commit()
        assert repo._law_ref(law, title_origin=True).title_origin is None


def test_the_share_is_written_for_a_reader():
    assert share_label(0.0038) == "0.4%"
    assert share_label(0.0002) == "less than 0.1%"
    assert share_label(0.12) == "12%"

    class Origin:
        bill, version, package, original_share, located_in = "/us/bill/117/s/3373", "is", "BILLS-117s3373is", 0.0001, ()

    assert title_origin_sentence(Origin) == (
        "The long title is from the original bill. S. 3373 as introduced (BILLS-117s3373is) has the same long "
        "title; its text is less than 0.1% of the enacted text."
    )
