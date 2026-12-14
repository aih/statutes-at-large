# CLAUDE.md — statutes-linkedlegislation

Statutes at Large and Statute Compilations served at the section level by the
identifiers the US Code cites. Design in
`../statute-pdf-to-xml/docs/plans/2026-09-07-statutes-api-design.md`; conventions
copied from `../uscode-redesign` (its CLAUDE.md is the fuller reference).

## Architecture rules

1. **`api/` talks only to the `Repository`** (`storage/repository.py`). SQL lives in
   `storage/postgres.py` and in `ingest/`, nowhere else. `api/` holds no database
   session; `storage.get_repository` is the FastAPI dependency.
   `tests/test_architecture.py` enforces it.
2. **Sections are the storage atom** (ADR-0001). Levels below a section are stamped
   with identifiers and travel inside the section's XML; a request for
   `/us/pl/81/740/s3/1` returns section 3 with paragraph (1) cut out as `provision`.
   Hierarchy nodes (division, title, chapter, …) are `units` rows without XML.
3. **Identifiers are assigned by rule** (`ingest/identifiers.py`, `rules-1.0`; OCR
   plan section 7). The volume USLM carries none. Stored XML is GPO's text with
   `identifier` attributes added; `provenance` says so on every response.
4. **Every law answers to every alias** (`law_aliases`, ADR-0002). Laws from 1901 to
   1957 have a law number and a chapter; the law number is the primary form.
5. **Shared HTTP helpers live in `params.py`**: `served_note`, `not_found`,
   `cache_control`, `if_none_match`, `rate_limit`, `negotiated_format`, the
   `cite` wording. `api/` and `citation.py` import it and never each other.
   `citeparse.py` (the citation parser) is pure and imports none of them; the
   reader in `frontend/` reads `/api/v1` only and prints the API's sentences
   verbatim (`docs/plans/2026-09-08-reader-contract.md`).
6. The GovInfo key is `GOVINFO_API_KEY` in the environment or in `.env` (gitignored),
   never in source.

## Gotchas

1. **Law components nest inside `component role="statutesPart"`.** A law is a
   role-less `component` whose first child is `pLaw`. `resolution` and
   `presidentialDoc` roots are concurrent resolutions and proclamations; skipped.
2. **The law number of a chapter-era law is in a marginal note**, as text
   (`[Public Law 443]`, OCR variants `Private law`, `Private Lavr`) and as
   `ref/@href` in two shapes: `/us/pl/81/443` and the vendor's `/us/bill/81/pl/500`.
   Read the `sidenote` inside `longTitle` only: the official title often names
   *another* law ("To extend the Rubber Act of 1948 (Public Law 469…)").
3. **Law numbers collide inside a volume** (46 of 481 public laws in vol 64). The
   number that sits between its neighbours in sequence wins; the other claimant is
   stored under its chapter form (`ingest/numbering.py`, ADR-0003). After 1957 there
   is no chapter form and the loser is dropped and reported.
4. **The first section of an act is unnumbered** ("That the Secretary …") and cited
   as section 1. 1,219 of 3,063 sections in vol 64. A later section without a number
   is not addressable and is left inside its neighbour's context.
5. **`<section>` inside `quotedContent` is not a section of this law** (358 in vol
   64, 591 in vol 124). Skipped as units, kept in the enclosing section's XML.
6. **Page labels are lower case**: `/us/stat/64/B3` in one volume, `b3` in another,
   `A12` in the private-law part. Everything is stored and matched as `a12`.
7. **`num/@value` is usually present; the text is the fallback.** `Sec. 12.` → `12`,
   `TITLE I—` → `I`, `(a)` → `a`. The COMPS write `ch1.` with the period in the
   identifier; that is GPO's form and is kept as is on `/us/sComp/…`.
8. **`/us/sComp/{c}/{n}`'s second number is a chapter before 1901** (`/us/sComp/51/647`
   is the Sherman Act, ch. 647). Several COMPS files share one prefix (the Social
   Security Act has one file per title); the section identifiers disambiguate.
   A prefix with no whole-act file answers its bare form with the per-title
   files gathered in title order (ADR-0007, decision 8); the Public Health
   Service Act's titles are under `/us/sComp/78/373`, its chapter number.
9. **The Hub's `STATUTE-137.xml` holds 34 public laws** (12 MB). The loader loads
   what the file holds.
11. **One `component` can hold many `pLaw` elements** (vol 116 packs 47 consecutive
    laws into one). Every `pLaw` is a law; `merged_components` counts them.
12. **The first volumes print chapter numbers in Roman numerals** (`docNumber` `I`,
    `CXLVII`); `parse_doc_number` reads both.
10. **Host ports are 5434 and 8010.** 5432, 5433 and 8000 belong to sibling
    projects on the same machine. The dev compose project is named
    `statutes-linkedlegislation` in `docker-compose.yml`, so every checkout and
    worktree shares one `db` and one `opensearch`; the box's is
    `statutes-at-large` (ADR-0025).
13. **The proxy trusts only the edge subnet.** `deploy/Caddyfile` has
    `trusted_proxies static 10.83.0.0/24` and `header_up X-Forwarded-For
    {client_ip}`; the `edge` network is created with that subnet by
    `deploy/edge/up.sh`. A workstation's forged header is dropped on the dev
    stack; the edge's forwarded address survives on the box (ADR-0017). The
    reader forwards `Astro.clientAddress` on every API call, so `cite` and
    `cited-by` are limited per reader.
14. **The production search cluster is the US Code site's**, reached through
    `search-relay` (ADR-0023, ADR-0024); this site runs no OpenSearch container
    of its own on the box. That relay is the only service of this project on
    the external network `uscode-redesign_default`: Docker registers a service
    name as a DNS alias on every network its container joins, so a service
    named `db`, `opensearch`, `redis`, `api`, `frontend` or `proxy` would
    answer there for the US Code site's own. `SEARCH_PASSWORD` is the cluster's
    admin password, typed into this site's `.env` on the box by the user, never
    generated or rotated here.
15. **On the box, `/app` asks for a cookie** (ADR-0030). A request without
    `stat_h` gets a 403 that sets it; `/app/healthz` and the static assets are
    outside the gate. A probe of any other reader page from the box has to send
    `-b stat_h=1`. A User-Agent with `bot`, `crawler` or `spider` in it gets 403
    on every path, so a script's User-Agent must not say so. The exception is
    Google's and Bing's published ranges on the landing pages in `/sitemap.xml`
    (ADR-0039, `deploy/searchbot-ranges.sh`).
16. **The Congress counts are served from `congress_summaries`** at the
    `data_version` stamp (ADR-0037). Triggers on the eight tables
    `_congress_summaries` reads move the stamp; a table added to it needs a
    trigger in a migration and in `db.models.DATA_VERSION_TABLES`.

17. **The edge trusts Cloudflare's ranges** (ADR-0042). `{client_ip}` at
    the edge is `CF-Connecting-IP` when the peer is Cloudflare and the peer
    otherwise; a hostname in `EDGE_CLOUDFLARE_ONLY` (`deploy/edge/.env` on
    the box) answers 403 to a public peer outside those ranges. The ranges
    are written twice in `deploy/edge/Caddyfile`.

18. **GovInfo answers a missing `/content/pkg/` file with HTTP 200** and its
    "Page Not Found" HTML page (PLAW-119publ149's USLM on 2026-12-01). A file
    counts only when its body is what its name says: XML with the expected
    root, a PDF, an HTML page other than that one (`ingest/plaw_text.py`).

19. **GPO's files carry errors the loader passes through.** Volume 105 gives
    Public Laws 102-166 and 102-167 each other's long titles, in
    `officialTitle` and `dc:title` alike; `ingest/corrections/long_titles.json`
    corrects them from the page image while the source still says what it
    recorded (ADR-0044). Volumes 1 to 116 are vendor OCR ("Atono" for
    "Atonio" in 105 Stat. 1071). Procedure and plan:
    `docs/review/long-titles-and-ocr.md`; audit:
    `scripts/audit_long_titles.py`.

20. **A law's long title can be its bill's original title over another
    text.** H.R. 2347 of the 119th Congress was introduced as a 447-word tax
    bill; Public Law 119-155 is 67,841 words under that bill's unamended long
    title. The title is correct for the law. `ingest title-origins` finds
    these by comparing the law with the bill's first version on GovInfo, and
    the law page says the long title is from the original bill (ADR-0045).

## Fixtures

Verbatim slices, regenerated by `make fixtures`:

- `tests/fixtures/statute-64-slice.xml` — 10 laws of 1950: an unnumbered single
  section, a private law on page A12, the Rubber Act extension (number in the
  title), the vendor href form, a law with titles (ch. 1212), a quoted section.
- `statute-72-slice.xml` — 6 laws of 1958, the first year without chapters.
- `statute-124-slice.xml` — 4 laws of 2010 with titles and subtitles, one private.
- `statute-137-slice.xml` — 3 laws of 2023: 118-3 (one section), 118-22 (divisions
  and subtitles), 118-34 (titles).
- `statute-116-slice.xml` — one component holding three laws (2002).
- `statute-26-slice.xml` — the Sherman Act (1890, chapter only); `statute-68-slice.xml`
  — the Atomic Energy Act of 1954 (Public Law 83-703, chapter 1073 in the preface).
  Both have compilations among the COMPS fixtures, so the two views meet in tests.
- `tests/fixtures/comps/` — COMPS-3055 whole (Sherman Act), slices of COMPS-1630
  (Atomic Energy Act), COMPS-973 (FD&C Act), COMPS-8755 (Social Security Act
  title II), and their GovInfo summaries.
- `tests/fixtures/plaw/` — whole GovInfo bulk-data files: `PLAW-118publ1.xml` (one
  unnumbered section, no identifiers), `PLAW-118publ22.xml` and `PLAW-118publ34.xml`
  (both also in the 137 slice, so the two sources meet), `PLAW-119publ1.xml`, and the
  bulk listings as JSON (its README has the URLs). Loaded after the volume slices, so
  118-22 and 118-34 are PLAW-derived in the test database and 118-3 stays
  volume-derived.
- `tests/fixtures/uscode-current-slice.parquet` — 57 rows of the `dreamproit/uscode`
  `current` config (`scripts/extract_citations_fixture.py`): the US Code sections
  whose source credits cite the laws above, plus 16 U.S.C. §§ 1 and 45f.
- `tests/fixtures/classifications/` — the US Code site's tables listing and the
  first 40 rows of tables 118-2 and 104, verbatim JSON (its README has the URLs).
- `tests/fixtures/bills/BILLS-116hr2157enr.xml` — GPO's enrolled H.R. 2157 of the
  116th Congress in USLM (Public Law 116-20), from GPO's `usgpo/uslm` samples:
  bill identifiers, an unnumbered first section, nine titles (its README).
- `tests/fixtures/bills/BILLS-119hr2347ih.xml` — GovInfo's bill XML (bill.dtd)
  of H.R. 2347 of the 119th Congress as introduced: the first version
  `title-origins` compares with Public Law 119-155 (ADR-0045).

Known-good: `/us/pl/81/740/s3` is 64 Stat. 563–564, and `/us/act/1950-08-30/ch823/s3`
is the same section.

## Commands

```
make dev-up / migrate / dev      Postgres on :5434, alembic, uvicorn on :8001 and the reader on :4321
make dev-web / test-web / test-e2e   the reader alone; vitest; Playwright and axe over BASE_URL
make cite Q="Pub. L. 81-740, § 3"    the parser, then GET /api/v1/cite on the running site
make dev-data                    load volumes 64 and 124 with reports
make load-all                    all 137 volumes (resumable per volume)
make test / test-slow / test-all pytest over SQLite; the slow set parses whole volumes
make fixtures                    regenerate the committed slices
uv run python scripts/audit_long_titles.py FILE… [--json OUT]   long titles against dc:title, neighbours, bill refs
DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib uv run --with cairosvg python scripts/icons.py   the apple-touch icon from static/favicon.svg
make up                          the compose stack with Caddy on :8010
python -m ingest statute PATH… --report docs/verification
python -m ingest fetch-statute 64 72 [--if-changed]   the Hub tree listing against the files on disk
python -m ingest statute --volumes 1-137 --changed-only   files that differ from their last load
python -m ingest comps poll [--since YYYY-MM-DD] [--limit N] [--force]
python -m ingest comps load COMPS-1630 …   |   comps load-file PATH [--summary PATH]
python -m ingest comps report [--list]
python -m ingest citations --from-hub [--if-changed] | --from-dir data/uscode [--report docs/verification]
python -m ingest classifications [--congress N] [--from-dir PATH] [--force] [--report DIR]
make citations / classifications     the two above, into the dev Postgres
python -m ingest plaw fetch 113-119              the per-congress bulk-data zips into data/plaw
python -m ingest plaw load 118 … [--from-dir PATH] [--report DIR]   public laws from the zips
python -m ingest plaw poll [--congress N] [--since YYYY-MM-DD] [--force] [--from-dir PATH]
python -m ingest plaw pending [--congress N] [--from-file PATH] [--govinfo-dir PATH | --no-govinfo]   enacted public laws bulk data lacks: loaded from the PLAW package or the enrolled bill, else recorded as pending (ADR-0043)
make fetch-plaw / plaw / plaw-poll   the three above, congresses 113 to 119
make plaw-pending                plaw pending, the current congress and the one before
python -m ingest title-origins [--congress N] [--law ID] [--force] [--govinfo-dir PATH]   each law's long title against its bill's first version (ADR-0045)
python -m ingest reindex-search [--if-changed] [--since YYYY-MM-DD] [--recreate]   the OpenSearch index (ADR-0023)
make reindex-search              reindex-search --if-changed against the dev cluster
python -m ingest congress-summaries [--force]   the per-Congress counts at the current data version (ADR-0037)
make load-prod / update-prod / update-prod-check   on the box: the first load; the weekly update; the checks only
bash deploy/deploy-on-box.sh <sha> / deploy/edge/up.sh   the deploy; the shared edge (plan sections 4 to 7)
bash deploy/deploy-gate.sh <sha> [health-url]   deploy=true|false: false for docs only since /health's commit
python3 scripts/api_token.py NAME [--scale N]   an API token and its STATUTES_API_TOKENS entry (ADR-0038, docs/api-tokens.md)
```

Sources have a precedence (ADR-0011): a PLAW load replaces the volume-derived
copy of the same law; a volume load leaves a PLAW-derived law alone and lists
it under `laws_kept_from_plaw`. Private laws and laws before the 113th
Congress stay volume-derived. Below both is `BILLS`, a law served from its
enrolled bill before GPO publishes it (ADR-0043); either load replaces it.

The GovInfo client (`ingest/govinfo.py`) puts the key in the query string,
strips it from error messages, redacts it in the httpx log line, and never
prints a URL that carries it.

## Branches and pull requests

Work is done on a branch cut from `origin/main`, pushed, and opened as a pull
request against `main` with `gh pr create`. The user merges it. Nothing is
pushed to `main` directly; a merge to `main` deploys (`deploy.yml`).

## Documentation duties

An ADR in `docs/adr/` for every decision that departs from the design (0001
storage atom, 0002 aliases, 0003 number collisions, 0004 SQLite tests, 0005
what a load keeps, 0006 restated acts, 0007 compilations, 0008 the citation
index, 0009 the classification mirror, 0010 `currency.amended`, 0011 PLAW outranks
the volume file, 0012 what stays volume-derived, 0013 GPO's identifiers and
rules-1.0, 0014 the reader, 0015 the citation parser, 0016 cross-site links,
0017 two sites one edge, 0018 the weekly update, 0019 a law answer carries no text
and its XML is deferred, 0020 a printed page is served as the slice between its
markers, 0021 the reader's chrome, 0022 one keyboard map, 0023 keyword search
over the shared cluster, 0024 a relay to the shared cluster and a quieter site-down
alarm, 0025 search settings from `.env` and fixed compose project names,
0026 a deploy skips a documentation-only change, 0027 Contents open, a lone
section shown on its parent's page, and the note's source sentence, 0028 reader
pages cached for five minutes and lower-case headings in small caps,
0029 OpenTelemetry to Grafana Cloud, 0030 crawler blocks, a cookie gate and a
per-caller budget for the text, 0031 a bare law number and the enacted law whose
text is not published, 0032 search ranking, Statute Compilations, and canonical
short titles, 0033 acts by Congress, 0034 a compilation's whole table of
contents, the compilations index, and COMPS tables, 0035 the lettered volumes
68A and 70A, 0036 a law's Congress is one its volume prints, and a daily run
for the current Congress, 0037 the Congress summaries stored at a data version
that triggers move, 0038 API tokens for known callers, 0039 landing pages open to Google and Bing, 0040 a 404 page for the whole site,
0041 token digests committed in `api-tokens.json`, 0042 Cloudflare in front of the two readers,
0043 a law served from its enrolled bill until GPO publishes it, 0044 a corrections
overlay for errors in GPO's source files, 0045 a note on a long title from the original
bill). A BUILDLOG entry per session.
Verification counts in `docs/verification/` are regenerated by the loader, not
edited. Prose follows `~/.claude/CLAUDE.md`.
