# ADR-0043: A law served from its enrolled bill until GPO publishes it

Date: 2026-12-01. Status: accepted.

## Context

On 2026-12-01 the home page named Public Law 119-142 as the latest law while
laws through 119-149 had been enacted. GovInfo's PLAW bulk-data listing ended
at `PLAW-119publ142.xml`, and `plaw poll` reads only that listing. GovInfo
itself already had Public Law 119-143's package, its USLM at
`/content/pkg/PLAW-119publ143/uslm/PLAW-119publ143.xml` (processed that day)
and its PDF. For Public Law 119-149 it had no PLAW package at all. GovInfo
publishes enrolled bills in USLM under `/content/pkg/BILLS-…enr/uslm/` (its
bulk data calls the folder "xml uslm beta"): root `bill`, GPO's identifiers in
the bill's form (`/us/bill/119/hr/10167/s1`), no law number, no Statutes at
Large page. `plaw pending` (ADR-0031) knew the laws from Congress.gov and only
said their text was not published.

## Decision

1. `plaw pending` looks on GovInfo for each listed public law that is not
   loaded, and each one served from its enrolled bill (`ingest/plaw_text.py`):
   - the PLAW package's USLM at
     `https://www.govinfo.gov/content/pkg/PLAW-{c}publ{n}/uslm/PLAW-{c}publ{n}.xml`,
     parsed and loaded as a bulk-data file (`parse_plaw`, `load_plaw`);
   - else, for a law not loaded, the enrolled bill's USLM at
     `…/content/pkg/BILLS-{c}{type}{n}enr/uslm/BILLS-{c}{type}{n}enr.xml`,
     with the bill type and number Congress.gov lists;
   - else the forms GovInfo has that this site does not read: the public
     law's PDF, the enrolled bill's PDF, the enrolled bill's text (HTML).
   `--govinfo-dir PATH` reads the files from a directory; `--no-govinfo`
   skips GovInfo. A failure on one law is rolled back and reported, and the
   run goes on.
2. A law from its enrolled bill is stored with `source_collection` `BILLS`,
   `source_package` `BILLS-{c}{type}{n}enr`, no citation and no pages, the
   enactment date Congress.gov's latest action date, and `stat_volume` the
   volume its year prints (`year - 1886`, one volume a year since 1950).
   GPO's `@identifier` and `@href` values under `/us/bill/{c}/{type}/{n}` move
   to `/us/pl/{c}/{n}`; a level with none is filled in by rule, as in a PLAW
   file, and the provenance is `gpo-uslm` or `gpo-uslm+rules-1.0`.
3. `SOURCE_PRECEDENCE` ranks `BILLS` 0, below `STATUTE` 1 and `PLAW` 2, so a
   PLAW or volume load replaces the enrolled bill. A PLAW load reports that
   as `replaced_bill`.
4. `pending_laws.forms` (migration `f2b8d61c4e07`) holds `[{label, url}]`.
   `PendingLawOut.forms` carries it; `params.cite_pending` says GovInfo has
   published neither the public law nor the enrolled bill in USLM, names the
   forms it has with their URLs, and says the law will be added when GovInfo
   publishes either.
5. `/status`'s `latest.pending` lists the pending public laws numbered after
   `latest.public`. The home page lists them under the latest public law with
   their Congress.gov link and GovInfo forms, and a latest law served from
   its enrolled bill says so. The Congress page's pending list carries the
   forms.
6. `params.source_sentence` for a `BILLS` law: the text is the enrolled bill,
   the package, converted to USLM by GPO; GPO has not published the public
   law, so there is no Statutes at Large citation or page; the identifiers
   are GPO's for the bill, moved to the law.
7. GovInfo answers a missing `/content/pkg/` file with HTTP 200 and its "Page
   Not Found" page, so a USLM file counts only when it parses with the
   expected root (`pLaw`, `bill`), a PDF only when it is a PDF, and an HTML
   page only when it is not that page.

## Consequences

The daily run (ADR-0036) runs `plaw pending`, so a law appears the day GovInfo
has either USLM file, and `reindex-search --since` indexes it.

The enrolled bill is the text the President signed, without the slip law's
margin notes, legislative history and page breaks. GPO marks bill USLM as a
beta conversion; its disclaimer says measures with compacts or other
non-standard structures may convert with inconsistencies. A law can be
served from it for days or weeks, until the PLAW package appears.

Congress.gov's latest action date is the enactment date for a law it lists
(the action is "Became Public Law No: …"); a later action on the bill would
shift it until the PLAW load writes GPO's date.

A pending law's forms are as of the last run. Laws of a Congress before the
one before the current are not looked for. `/status`'s collections do not
count `BILLS` laws.

The fixture is GPO's 2024 sample of an enrolled bill of the 116th Congress
(`tests/fixtures/bills/README.md`); a 119th-Congress file was not fetched into
the repository.
