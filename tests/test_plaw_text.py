"""A public law GovInfo has outside bulk data (ADR-0043): its PLAW package's
USLM, its enrolled bill's USLM, or only a PDF or HTML. Each test gets a fresh
database; the GovInfo files come from `tests/fixtures/bills` and
`tests/fixtures/plaw` through `DirectoryContent`."""

from __future__ import annotations

import datetime
import json
import shutil

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from db import models  # noqa: F401
from db.base import Base, make_engine
from db.models import Law, PendingLaw, Unit
from ingest.plaw import load_plaw, parse_plaw
from ingest.plaw_text import (
    DirectoryContent,
    GovInfoContent,
    candidate_forms,
    enrolled_package,
    expected_volume,
    fill_law,
    parse_enrolled_bill,
    pdf_url,
    uslm_url,
)
from tests.conftest import FIXTURES

BILL = FIXTURES / "bills" / "BILLS-116hr2157enr.xml"
PLAW_118_1 = FIXTURES / "plaw" / "PLAW-118publ1.xml"
NOW = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)


@pytest.fixture()
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, future=True)() as session:
        yield session
    engine.dispose()


def _bill_as(congress: int, bill_type: str, bill_number: str) -> str:
    """The fixture bill with its identifiers renamed to another bill, so one
    file can stand in for the enrolled bill of a law the fixtures hold."""
    return BILL.read_text(encoding="utf-8").replace("/us/bill/116/hr/2157", f"/us/bill/{congress}/{bill_type}/{bill_number}")


def _fill(session, source, congress=116, number=20, bill_type="HR", bill_number="2157", enacted=datetime.date(2019, 6, 6)):
    return fill_law(
        session, source, congress=congress, number=number, bill_type=bill_type, bill_number=bill_number, enacted=enacted, now=NOW
    )


# -------------------------------------------------------------------- parsing


def test_an_enrolled_bill_becomes_the_public_law_with_its_identifiers_moved():
    record = parse_enrolled_bill(
        BILL.read_text(encoding="utf-8"), congress=116, number=20, bill_type="HR", bill_number="2157",
        enacted=datetime.date(2019, 6, 6),
    )
    assert record.identifier == "/us/pl/116/20" and record.kind == "pl" and record.public_private == "public"
    assert record.source_collection == "BILLS" and record.source_package == "BILLS-116hr2157enr"
    assert record.citation is None and record.stat_page_first is None and record.page_units == {}
    assert record.stat_volume == 133
    assert record.enacted == datetime.date(2019, 6, 6)
    assert record.official_title.startswith("Making supplemental appropriations for the fiscal year ending September 30, 2019")
    assert record.short_titles == ["Additional Supplemental Appropriations for Disaster Relief Act, 2019"]
    assert record.doc_type == "An Act"
    identifiers = [u.identifier for u in record.units]
    # The unnumbered first section is section 1 by rule; the titles and their
    # sections keep GPO's identifiers, moved from the bill to the law.
    assert identifiers[:3] == ["/us/pl/116/20/s1", "/us/pl/116/20/tI", "/us/pl/116/20/tI/s101"]
    # Five paragraphs of appropriations under title II carry none either.
    assert record.identifiers_assigned == {"section": 1, "paragraph": 5}
    assert record.provenance_identifiers == "gpo-uslm+rules-1.0"
    assert "/us/bill/116/hr/2157" not in record.xml
    assert all(u.identifier.startswith("/us/pl/116/20/") for u in record.units)
    assert not [w for w in record.warnings if "not under" in w]


def test_the_wrong_root_is_refused():
    with pytest.raises(ValueError, match="not a bill"):
        parse_enrolled_bill(PLAW_118_1.read_text(encoding="utf-8"), congress=118, number=1, bill_type="HJRES", bill_number="26", enacted=None)


def test_expected_volume():
    assert expected_volume(datetime.date(2026, 11, 20), 119) == 140
    assert expected_volume(datetime.date(2025, 1, 29), 119) == 139
    assert expected_volume(datetime.date(1950, 8, 30), 81) == 64
    assert expected_volume(None, 119) == 139


def test_package_names_and_urls():
    assert enrolled_package(119, "HR", "10167") == "BILLS-119hr10167enr"
    assert uslm_url("PLAW-119publ143") == "https://www.govinfo.gov/content/pkg/PLAW-119publ143/uslm/PLAW-119publ143.xml"
    assert [(form.label, form.url, kind) for form, kind in candidate_forms(119, 149, "S", "12")] == [
        ("public law PDF", "https://www.govinfo.gov/content/pkg/PLAW-119publ149/pdf/PLAW-119publ149.pdf", "pdf"),
        ("enrolled bill PDF", "https://www.govinfo.gov/content/pkg/BILLS-119s12enr/pdf/BILLS-119s12enr.pdf", "pdf"),
        ("enrolled bill text (HTML)", "https://www.govinfo.gov/content/pkg/BILLS-119s12enr/html/BILLS-119s12enr.htm", "html"),
    ]


# -------------------------------------------------------------------- filling


def test_the_enrolled_bill_is_loaded_when_there_is_no_plaw_package(session, tmp_path):
    shutil.copy(BILL, tmp_path)
    filled = _fill(session, DirectoryContent(tmp_path))
    assert (filled.action, filled.package, filled.sections) == ("enrolled_bill", "BILLS-116hr2157enr", 25)
    law = session.scalars(select(Law).where(Law.identifier == "/us/pl/116/20")).one()
    assert (law.source_collection, law.source_package, law.citation, law.stat_volume) == ("BILLS", "BILLS-116hr2157enr", None, 133)
    assert session.scalar(select(Unit.identifier).where(Unit.law_id == law.id, Unit.identifier == "/us/pl/116/20/tI/s101"))
    # Asked again with still no PLAW package, the enrolled bill stays.
    assert _fill(session, DirectoryContent(tmp_path)).action == "kept_enrolled_bill"


def test_the_plaw_package_replaces_the_enrolled_bill(session, tmp_path):
    (tmp_path / "BILLS-118hjres26enr.xml").write_text(_bill_as(118, "hjres", "26"), encoding="utf-8")
    first = _fill(session, DirectoryContent(tmp_path), congress=118, number=1, bill_type="HJRES", bill_number="26",
                  enacted=datetime.date(2023, 3, 20))
    assert first.action == "enrolled_bill"
    assert session.scalar(select(Law.source_collection).where(Law.identifier == "/us/pl/118/1")) == "BILLS"

    shutil.copy(PLAW_118_1, tmp_path)
    second = _fill(session, DirectoryContent(tmp_path), congress=118, number=1, bill_type="HJRES", bill_number="26")
    assert (second.action, second.package) == ("plaw_package", "PLAW-118publ1")
    law = session.scalars(select(Law).where(Law.identifier == "/us/pl/118/1")).one()
    assert (law.source_collection, law.citation) == ("PLAW", "137 Stat. 3")
    # A law served from a PLAW file is not looked for again.
    assert _fill(session, DirectoryContent(tmp_path), congress=118, number=1, bill_type="HJRES", bill_number="26") is None


def test_a_plaw_load_names_the_enrolled_bill_it_replaced(session, tmp_path):
    (tmp_path / "BILLS-118hjres26enr.xml").write_text(_bill_as(118, "hjres", "26"), encoding="utf-8")
    _fill(session, DirectoryContent(tmp_path), congress=118, number=1, bill_type="HJRES", bill_number="26")
    report = load_plaw(session, parse_plaw(PLAW_118_1.read_text(encoding="utf-8"), package="PLAW-118publ1"), now=NOW)
    assert report.action == "replaced_bill"


def test_with_no_uslm_the_forms_govinfo_has_are_reported(session, tmp_path):
    (tmp_path / "forms.json").write_text(json.dumps([
        pdf_url("BILLS-116hr2157enr"),
        "https://www.govinfo.gov/content/pkg/BILLS-116hr2157enr/html/BILLS-116hr2157enr.htm",
    ]))
    filled = _fill(session, DirectoryContent(tmp_path))
    assert filled.action == "forms"
    assert [form["label"] for form in filled.forms] == ["enrolled bill PDF", "enrolled bill text (HTML)"]
    assert session.scalar(select(Law.id)) is None


def test_with_nothing_on_govinfo_nothing_is_loaded(session, tmp_path):
    filled = _fill(session, DirectoryContent(tmp_path))
    assert (filled.action, filled.forms) == ("none", [])


def test_a_file_that_does_not_parse_is_not_a_bill(session, tmp_path):
    (tmp_path / "BILLS-116hr2157enr.xml").write_text("<bill xmlns='http://schemas.gpo.gov/xml/uslm'><main><section", encoding="utf-8")
    assert _fill(session, DirectoryContent(tmp_path)).action == "none"


def test_a_plaw_package_that_does_not_load_leaves_the_enrolled_bill_to_try(session, tmp_path):
    shutil.copy(BILL, tmp_path)
    (tmp_path / "PLAW-116publ20.xml").write_text("<pLaw xmlns='http://schemas.gpo.gov/xml/uslm'/>", encoding="utf-8")
    filled = _fill(session, DirectoryContent(tmp_path))
    assert filled.action == "enrolled_bill"
    assert filled.warnings[0].startswith("PLAW-116publ20 did not load: ValueError: no meta element")


def test_a_failure_is_reported_and_rolled_back(session):
    class Down:
        def uslm(self, package, root):
            raise httpx.ConnectError("govinfo is down")

        def has(self, url, kind):
            raise AssertionError("not reached")

    filled = _fill(session, Down())
    assert (filled.action, filled.error) == ("failed", "ConnectError: govinfo is down")
    assert session.scalar(select(Law.id)) is None


# ------------------------------------------------------------------- over HTTP


NOT_FOUND = b"<!DOCTYPE html><html><head><title>Page Not Found | GovInfo</title><link rel='canonical' href='https://www.govinfo.gov/error'></head></html>"


def _content(routes: dict[str, tuple[int, str, bytes]]) -> GovInfoContent:
    def handler(request: httpx.Request) -> httpx.Response:
        status, content_type, body = routes.get(str(request.url), (200, "text/html", NOT_FOUND))
        return httpx.Response(status, headers={"content-type": content_type}, content=body)

    return GovInfoContent(httpx.Client(transport=httpx.MockTransport(handler)))


def test_govinfo_answers_a_missing_file_with_its_page_not_found_page():
    """GovInfo answers 200 with an HTML error page for a file it does not
    have; only a body of the right kind counts."""
    plaw = uslm_url("PLAW-118publ1")
    pdf = pdf_url("PLAW-119publ143")
    html = "https://www.govinfo.gov/content/pkg/BILLS-119hr10167enr/html/BILLS-119hr10167enr.htm"
    content = _content({
        plaw: (200, "application/xml", PLAW_118_1.read_bytes()),
        pdf: (200, "application/pdf", b"%PDF-1.7 ..."),
        html: (200, "text/html", b"<html><body><pre>H.R.10167 One Hundred Nineteenth Congress</pre></body></html>"),
    })
    assert content.uslm("PLAW-118publ1", "pLaw").startswith("<?xml")
    assert content.uslm("PLAW-118publ1", "bill") is None
    assert content.uslm("PLAW-119publ149", "pLaw") is None
    assert content.has(pdf, "pdf") and content.has(html, "html")
    assert not content.has(pdf_url("PLAW-119publ149"), "pdf")
    assert not content.has("https://www.govinfo.gov/content/pkg/BILLS-119s1enr/html/BILLS-119s1enr.htm", "html")


# ----------------------------------------------------------- the command line


def test_plaw_pending_loads_what_govinfo_has_and_records_the_rest(session, tmp_path, monkeypatch, capsys):
    import db.base
    from ingest.__main__ import main

    listing = {
        "bills": [
            {"congress": 118, "type": "HJRES", "number": "26", "title": "Disapproving the action of the District of Columbia Council",
             "latestAction": {"actionDate": "2023-03-20", "text": "Became Public Law No: 118-1."},
             "laws": [{"number": "118-1", "type": "Public Law"}]},
            {"congress": 118, "type": "HR", "number": "9002", "title": "A placeholder bill that became Public Law 118-500",
             "latestAction": {"actionDate": "2024-12-30", "text": "Became Public Law No: 118-500."},
             "laws": [{"number": "118-500", "type": "Public Law"}]},
            {"congress": 118, "type": "S", "number": "9003", "title": "A placeholder bill that became Public Law 118-501",
             "latestAction": {"actionDate": "2024-12-31", "text": "Became Public Law No: 118-501."},
             "laws": [{"number": "118-501", "type": "Public Law"}]},
        ]
    }
    listing_file = tmp_path / "law-118-pub.json"
    listing_file.write_text(json.dumps(listing))
    govinfo = tmp_path / "govinfo"
    govinfo.mkdir()
    (govinfo / "BILLS-118hjres26enr.xml").write_text(_bill_as(118, "hjres", "26"), encoding="utf-8")
    (govinfo / "forms.json").write_text(json.dumps([pdf_url("PLAW-118publ500")]))

    factory = sessionmaker(bind=session.get_bind(), future=True)
    monkeypatch.setattr(db.base, "SessionLocal", factory)
    code = main(["plaw", "pending", "--congress", "118", "--from-file", str(listing_file), "--govinfo-dir", str(govinfo),
                 "--report", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "118: 3 listed, 1 loaded, 2 pending /us/pl/118/500 /us/pl/118/501" in out
    assert "loaded from the enrolled bill: /us/pl/118/1" in out
    assert "pending with a PDF or HTML on GovInfo: /us/pl/118/500" in out

    with factory() as check:
        assert check.scalar(select(Law.source_collection).where(Law.identifier == "/us/pl/118/1")) == "BILLS"
        rows = {row.identifier: row.forms for row in check.scalars(select(PendingLaw))}
    assert rows == {
        "/us/pl/118/500": [{"label": "public law PDF", "url": pdf_url("PLAW-118publ500")}],
        "/us/pl/118/501": [],
    }
    saved = json.loads((tmp_path / "plaw-pending.json").read_text())["congresses"][0]
    assert saved["from_enrolled_bill"] == ["/us/pl/118/1"] and saved["with_forms"] == ["/us/pl/118/500"]


# ------------------------------------------------------------------ as served


def test_the_api_serves_a_law_from_its_enrolled_bill(session, tmp_path):
    from fastapi.testclient import TestClient

    from main import app
    from storage import get_repository
    from storage.postgres import PostgresRepository

    shutil.copy(BILL, tmp_path)
    assert _fill(session, DirectoryContent(tmp_path)).action == "enrolled_bill"

    def override():
        yield PostgresRepository(session)

    # The session's `client` fixture may hold this override; it is put back.
    previous = app.dependency_overrides.get(get_repository)
    app.dependency_overrides[get_repository] = override
    try:
        with TestClient(app) as client:
            section = client.get("/api/v1/us/pl/116/20/tI/s101")
            summary = client.get("/api/v1/laws/116/20")
            latest = client.get("/api/v1/status").json()["latest"]["public"]
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_repository, None)
        else:
            app.dependency_overrides[get_repository] = previous
    assert section.status_code == 200, section.text
    body = section.json()
    assert body["served_identifier"] == "/us/pl/116/20/tI/s101"
    assert "The text is the enrolled bill, GovInfo package BILLS-116hr2157enr" in body["note"]
    assert summary.status_code == 200
    sources = summary.json()["sources"]
    assert (sources["served_from"], sources["package"]) == ("BILLS", "BILLS-116hr2157enr")
    assert (latest["identifier"], latest["citation"], latest["source_collection"]) == ("/us/pl/116/20", None, "BILLS")
