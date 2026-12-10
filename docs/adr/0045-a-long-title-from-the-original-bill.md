# ADR-0045: A note on a long title from the original bill

Date: 2026-12-09. Status: accepted.

## Context

`/us/pl/119/155`, the Bipartisan American Affordability and Jobs Act of 2026,
is shown with the long title "To amend the Internal Revenue Code of 1986 to
exclude from gross income any damages, other than punitive damages, received
on account of any sexual acts or sexual contact." The law is 67,841 words of
environmental and energy permitting law in three divisions. GovInfo's enrolled
bill, `BILLS-119hr2347enr`, carries that title in its `official-title`, and
the site serves the enrolled bill's title (ADR-0043). H.R. 2347 was introduced
on March 25, 2025 as the Survivor Justice Tax Prevention Act, 447 words under
that title; the enacted text keeps those words as division C. Congress passed
the larger text under the bill's number and did not amend the title, so the
long title is correct for the law as enacted and describes 0.4% of it.

The same holds for other laws: the CARES Act (H.R. 748 of the 116th Congress)
is enacted under "To amend the Internal Revenue Code of 1986 to repeal the
excise tax on high cost employer-sponsored health coverage", and the Honoring
our PACT Act (S. 3373 of the 117th) under "To improve the Iraq and Afghanistan
Service Grant and the Children of Fallen Heroes Grant."

## Decision

1. `ingest/title_origin.py` (`python -m ingest title-origins`) reads, for
   each public and private law of the 113th Congress on (or the congresses
   and laws named):
   - the bill: a `BILLS` law's package, otherwise the `/us/bill/…` reference
     in the law's `longTitle`;
   - the bill's first version GovInfo has, trying `ih`, `is`, `rh`, `rs`,
     `pcs`, `pch` in that order, as GPO's bill XML from
     `/content/pkg/BILLS-…/xml/` (no key; a reply that does not parse as a
     `bill` or `resolution` is no version);
   - the two long titles, compared without case, punctuation or spacing;
   - eight-word shingles of the version's `legis-body` against the law's
     section texts: `original_share`, the share of the law's shingles found
     in the version, and `kept_share`, the share of the version's found in
     the law.
2. A law whose title is unchanged and whose `original_share` is below 0.2 is
   `original_bill`. Where `kept_share` is at least 0.5, `located_in` names the
   fewest top-level units (at most three) holding 80% of the shared
   shingles. Other outcomes are `same_title`, `title_changed`, `no_version`
   and `no_bill`.
3. One row per law in `law_title_origins` (migration `a9c3e5f1d204`), keyed by
   the law's identifier, with the law's `content_hash` and `official_title`
   when it was read. A law is read again when its `content_hash` changes,
   which a PLAW load replacing a `BILLS` law does. `--force` reads every
   selected law again; `--retry-missing` reads the `no_version` laws again.
4. The repository attaches the finding to the law of a unit answer
   (`LawRef.title_origin`) when the row is `original_bill` and its hash and
   title match the stored law. The API's `law.long_title_origin` carries the
   bill, the version read, the word counts, both shares, `located_in` and
   `note`, the sentence from `params.title_origin_sentence`:
   "The long title is from the original bill. H.R. 2347 as introduced
   (BILLS-119hr2347ih) has the same long title; its text is 0.4% of the
   enacted text, in division C." The reader prints it under the long title
   on the law page.
5. `deploy/update-sources.sh` runs `title-origins` after `plaw pending`: for
   the current Congress and the one before on the daily run, for the 113th
   on in the weekly run. Each run writes `title-origins.json` to the report
   directory.

## Calibration

Measured in a browser on 2026-12-09 from GovInfo's bill XML (first version
against the enrolled bill), the same shingles:

| Bill | Version | Title unchanged | Words (first / enrolled) | kept_share | original_share |
|---|---|---|---|---|---|
| H.R. 748, 116th (CARES Act) | ih | yes | 538 / 150,598 | 0.048 | 0.0002 |
| S. 3373, 117th (PACT Act) | is | yes | 433 / 25,231 | 0.008 | 0.0001 |
| H.R. 2347, 119th (119-155) | ih | yes | 447 / 73,941 | 0.594 | 0.0038 |
| H.R. 3684, 117th (IIJA) | ih | yes | 188,667 / 428,137 | 0.123 | 0.056 |
| H.R. 5376, 117th (IRA) | rh | yes | 397,126 / 117,694 | 0.072 | 0.242 |
| H.R. 2157, 116th | ih | yes | 14,984 / 14,144 | 0.733 | 0.771 |
| H.R. 6363, 118th | ih | yes | 5,343 / 5,385 | 0.985 | 0.977 |
| H.R. 3746, 118th | ih | yes | 16,981 / 16,960 | 0.995 | 0.997 |
| H.R. 6503, 118th | ih | yes | 1,665 / 1,665 | 1.0 | 1.0 |
| H.J.Res. 26, 118th | ih | yes | 63 / 63 | 1.0 | 1.0 |
| H.R. 2882, 118th | ih | no | 102 / 188,836 | 0.705 | 0.0004 |
| S. 870, 118th | pcs | no | 444 / 14,115 | 0.482 | 0.014 |

The site compares against the law's stored section texts rather than the
enrolled bill XML, so its shares differ slightly from these.

## Consequences

- A law is read once, unless its stored text changes; the first weekly run
  after the deploy reads every law of the 113th Congress on, at most six
  GovInfo requests a law, half a second apart.
- The note is a finding about the text, worded as where the title comes
  from. The law's long title, XML and `provenance` are unchanged.
- A law whose title Congress amended gets no note even when the text was
  replaced (H.R. 2882 and S. 870 above). The IRA, whose reported text was
  replaced and whose title is unchanged, is under the threshold's other side
  (0.24) and gets no note.
- Laws before the 113th Congress are read only when named with `--congress`
  or `--law`; GovInfo's bill collection begins with the 103rd.
- The finding is shown on the law page alone; listings and section pages do
  not read it.
