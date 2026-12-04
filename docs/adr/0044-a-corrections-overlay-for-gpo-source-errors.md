# ADR-0044: A corrections overlay for errors in GPO's source files

Date: 2026-12-04. Status: accepted.

## Context

`/us/pl/102/166`, the Civil Rights Act of 1991, was served with the long title
"To extend the United States Commission on Civil Rights." GPO's `STATUTE-105`
USLM gives Public Laws 102-166 and 102-167 each other's long titles, in
`longTitle/officialTitle` and in `meta/dc:title`; the page images
(105 Stat. 1071 and 1101) print them the other way round. The loader stores
GPO's text with identifiers added and nothing else (rule 3), so the error
reached the site as it stands in the source. A consistency check over the
file alone cannot see it, because both copies of the title moved together.

## Decision

1. `ingest/corrections/long_titles.json` lists corrected long titles, keyed
   by law identifier, each with the `package` it applies to, the text the
   source carries (`source_says`), the page image (`evidence`) and the date
   checked.
2. `_parse_law` replaces the long title when the package matches and the
   source's title equals `source_says` after whitespace is squashed. The law's
   `provenance_text` becomes `gpo-uslm+corrected-title`, the load report
   carries a warning per corrected law, and the note's source sentence says
   the long title is the one printed on the page.
3. When the source no longer says `source_says` (GPO has fixed or changed its
   file), the entry is not applied and the load report warns that it is stale.
4. The law's XML is unchanged: `?format=xml` serves GPO's `longTitle`.
5. `scripts/audit_long_titles.py` and `.github/workflows/audit-long-titles.yml`
   check every volume file's titles for internal disagreement.
   `docs/review/long-titles-and-ocr.md` is the procedure for a full review
   against the page images and for OCR errors in the text, which this ADR
   does not correct.

## Consequences

- A correction reaches the site only when the volume is loaded again;
  `--changed-only` does not see a new entry.
- The served title and the served XML can disagree for a corrected law, and
  `provenance.text` says which laws those are.
- Correcting words in the body text needs its own decision, since it would
  change the stored XML or need a served layer over it; the review document
  proposes one.
