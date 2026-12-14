"""The long-title corrections overlay (ADR-0044): applied for its package while
the source still says what it recorded, warned about once it does not."""

import pytest

import ingest.corrections as corrections
import params
from ingest.statute import TEXT_PROVENANCE, parse_volume
from tests.conftest import FIXTURES

LAW = "/us/pl/81/740"


def parse_with(monkeypatch, entries):
    monkeypatch.setattr(corrections, "long_titles", lambda: entries)
    return next(l for l in parse_volume(FIXTURES / "statute-64-slice.xml").laws if l.identifier == LAW)


@pytest.fixture(scope="module")
def source_title():
    return next(l for l in parse_volume(FIXTURES / "statute-64-slice.xml").laws if l.identifier == LAW).official_title


def test_a_correction_applies_while_the_source_says_what_it_recorded(monkeypatch, source_title):
    law = parse_with(monkeypatch, {LAW: {"package": "STATUTE-64", "official_title": "To do the right thing.", "source_says": source_title}})
    assert law.official_title == "To do the right thing."
    assert law.provenance_text == corrections.CORRECTED_TEXT_PROVENANCE
    assert any("corrected from the page image" in w for w in law.warnings)


def test_a_correction_for_another_package_is_left_alone(monkeypatch, source_title):
    law = parse_with(monkeypatch, {LAW: {"package": "PLAW-81publ740", "official_title": "To do the right thing.", "source_says": source_title}})
    assert (law.official_title, law.provenance_text) == (source_title, TEXT_PROVENANCE)
    assert not any("long-title correction" in w for w in law.warnings)


def test_a_stale_correction_is_not_applied_and_is_reported(monkeypatch, source_title):
    law = parse_with(monkeypatch, {LAW: {"package": "STATUTE-64", "official_title": "To do the right thing.", "source_says": "Something GPO has since fixed."}})
    assert (law.official_title, law.provenance_text) == (source_title, TEXT_PROVENANCE)
    assert any("no longer matches the source" in w for w in law.warnings)


def test_the_committed_corrections_are_the_1991_swap():
    entries = corrections.long_titles()
    a, b = entries["/us/pl/102/166"], entries["/us/pl/102/167"]
    assert a["package"] == b["package"] == "STATUTE-105"
    assert a["source_says"] == b["official_title"] and b["source_says"] == a["official_title"]
    assert a["official_title"].startswith("To amend the Civil Rights Act of 1964")
    for entry in entries.values():
        assert {"package", "official_title", "source_says", "evidence", "checked"} <= entry.keys()
        assert entry["evidence"].startswith("https://www.govinfo.gov/content/pkg/")


def test_the_source_sentence_says_the_title_was_corrected():
    assert params.CORRECTED_TITLE_PROVENANCE == corrections.CORRECTED_TEXT_PROVENANCE
    from types import SimpleNamespace

    law = SimpleNamespace(
        source_collection="STATUTE", source_package="STATUTE-105", stat_volume=105,
        provenance_identifiers="rules-1.0", provenance_text=corrections.CORRECTED_TEXT_PROVENANCE,
    )
    assert params.source_sentence(law).endswith(
        "The long title is the one printed on the Statutes at Large page; GPO's file carries a different title for this law."
    )
