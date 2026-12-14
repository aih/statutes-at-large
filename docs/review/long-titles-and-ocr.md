# Reviewing long titles and OCR text

Instructions for a Claude session asked to find and correct two kinds of error
in the text this site serves: a law shown with another law's long title, and
words the digitization vendor misread. Each part gives what is known, how to
find more cases, and how to correct them. Work on a branch and open a pull
request, as `CLAUDE.md` describes.

## Sources of the text

Every law from a volume file is GPO's USLM for that volume, read from the
Hugging Face dataset `dreamproit/us-statutes-at-large` (`ingest/hub.py`),
which mirrors `https://api.govinfo.gov/packages/STATUTE-{v}/uslm`. The loader
stores that XML with `identifier` attributes added and nothing else changed
(CLAUDE.md rule 3). `_parse_law` in `ingest/statute.py` takes the long title
from the first `longTitle/officialTitle` in the `pLaw`, and from `meta/dc:title`
when there is none.

Volumes 1 to 116 (`params.LAST_DIGITIZED_VOLUME`) were converted from page
scans by GPO's digitization vendor (`meta/processedBy` "Digitization Vendor").
Volumes 117 to 137 come from GPO's typesetting files. Laws of the 113th
Congress on are replaced by their PLAW files (ADR-0011), which GPO also
typesets. So OCR errors are expected in volumes 1 to 116 only, and long-title
errors in any volume file.

The page images are on GovInfo, one PDF per printed page:

```
https://www.govinfo.gov/content/pkg/STATUTE-{v}/pdf/STATUTE-{v}-Pg{page}.pdf
```

`{page}` is the printed page as the citation writes it (`Pg1071`, `Pg1501A-594`).
The PDF has a text layer of its own; it is a separate OCR pass from the USLM's
and often reads a word correctly where the USLM does not.

## The 1991 Civil Rights Act's long title

### What is wrong

In `STATUTE-105`, Public Laws 102-166 and 102-167 carry each other's long
titles:

| Law | Bill | Enacted | Page | GPO's `officialTitle` and `dc:title` | The page |
|---|---|---|---|---|---|
| 102-166 | S. 1745 | 1991-11-21 | 105 Stat. 1071 | To extend the United States Commission on Civil Rights. | To amend the Civil Rights Act of 1964 to strengthen and improve Federal civil rights laws, … |
| 102-167 | H.R. 3350 | 1991-11-26 | 105 Stat. 1101 | To amend the Civil Rights Act of 1964 … | To extend the United States Commission on Civil Rights. |

The dates, bill numbers, pages and body text of both laws are right; only the
two titles are exchanged, in `officialTitle` and in `dc:title` alike. The page
images `STATUTE-105-Pg1071.pdf` and `STATUTE-105-Pg1101.pdf` settle it. The
loader copied what the file says, so `/us/pl/102/166` served the Commission
title.

### The correction

`ingest/corrections/long_titles.json` holds a corrected long title per law,
keyed by identifier, with the package it applies to, the text the source
carries (`source_says`), the page image (`evidence`) and the date checked.
`_parse_law` applies an entry only when the package matches and the source
still says `source_says`; the law's `provenance.text` is then
`gpo-uslm+corrected-title`, and the note's source sentence says the long title
is the one printed on the page. When GPO fixes its file, the entry stops
applying and the load report carries a warning naming it (ADR-0044).

An entry changes what the loader stores, so the volume has to be loaded again
for it to reach the site:

```
uv run python -m ingest statute data/statute/xmls/STATUTE-105.xml --report docs/verification
```

`--changed-only` skips a volume whose file has not changed, so it does not pick
up a new entry.

## Finding other long-title errors

### The consistency audit

`scripts/audit_long_titles.py` reads volume files and flags laws whose title
disagrees with other evidence in the same file: no `officialTitle`, several,
a `dc:title` that differs, a title closer to a neighbour's `dc:title` than its
own, or a bill reference naming the wrong Congress. It needs no database and
no network:

```
uv run python scripts/audit_long_titles.py data/statute/xmls/STATUTE-105.xml --json /tmp/105.json
```

The workflow `.github/workflows/audit-long-titles.yml` runs it over the Hub's
files (input `volumes`, e.g. `65-137`) and uploads `long-title-audit`. Start it
from the Actions tab, or with `gh api -X POST
repos/aih/statutes-at-large/actions/workflows/audit-long-titles.yml/dispatches
-f ref=main -f inputs[volumes]=1-137`.

What it found over volumes 65 to 137 on 2026-12-04:

- `several-long-titles` on omnibus appropriations Acts whose divisions each
  print a title (108-7, 108-199, 108-324). The first is the Act's own; these
  are correct.
- `no-long-title` on one law, 106-292.
- `bill-congress` on 1,275 laws: the vendor's bill references in the
  marginal note name a Congress other than the law's
  (`/us/bill/56/sjres/72` for Public Law 83-469), most among laws of the
  83rd (258), 106th (155), 97th (152), 93rd (150) and 87th (100) Congresses. The site does not serve these hrefs as links; a feature
  that does must read the Congress from the law, not from the href.
- Volume 92 does not parse: `XMLSyntaxError: Extra content at the end of the
  document, line 377`. `make load-all` reports it as a failed volume.

It did not flag 102-166 or 102-167, because both titles moved together. The
audit catches a broken file; a swap needs an outside source.

### Comparing against the page

The check that finds a swap compares each law's stored title with the title
printed on its first page. Write it as `scripts/compare_titles_to_pages.py`
and run it in Actions, which can reach GovInfo:

1. For each law in a volume file (`iter_volume`), take `stat_page_first` and
   fetch `STATUTE-{v}-Pg{page}.pdf` (one request a second, a descriptive
   User-Agent with no personal details, the files cached in the job).
2. Extract the text layer (`pdftotext -layout`, from `poppler-utils`, which
   the workflow has to `apt-get install`).
3. Find this law's block on the page: from `Public Law {c}-{n}` (or its
   chapter, `[CHAPTER {n}]`, before 1957) to the next law's heading. Take the
   text between `An Act` or `Joint Resolution` and the bracketed bill number
   (`[S. 1745]`, `[H.R. 3350]`), with hyphenation at line ends joined.
4. Compare it with the stored title by `difflib` ratio on lower-cased,
   whitespace-squashed text. Below 0.85 is a candidate; also record the ratio
   against the neighbours' printed titles, since a swap shows as a high ratio
   with the other law.
5. Write every law's ratios to JSON and the candidates to the job log.

Several laws can start on one page, and a page's text layer can itself be
misread, so a candidate is read by eye (WebFetch on the PDF works) before an
entry is written. For the 113th Congress on, the PLAW file is a second
independent source; for the 103rd on, the enrolled bill on GovInfo
(`BILLS-{c}{type}{n}enr`) carries the title as passed.

### Writing a correction

For each confirmed error, add an entry to
`ingest/corrections/long_titles.json`:

```json
"/us/pl/102/166": {
  "package": "STATUTE-105",
  "official_title": "the title as printed, with the page's punctuation",
  "source_says": "the title as GPO's file has it, exactly as the loader reads it",
  "evidence": "https://www.govinfo.gov/content/pkg/STATUTE-105/pdf/STATUTE-105-Pg1071.pdf",
  "checked": "YYYY-MM-DD"
}
```

`source_says` must match the loader's reading after whitespace is squashed, or
the entry does not apply; `tests/test_corrections.py` shows the three cases.
Add a test that pins the entry, load the volume again, and list the laws in
the BUILDLOG entry. Report each error to GPO as well (GovInfo's "Contact"
form, naming the package and the page), so the source is fixed in time.

## OCR errors in the text

### Where they come from

The vendor's USLM for volumes 1 to 116 is OCR of the printed page. In 105 Stat.
1071, section 2 of the Civil Rights Act of 1991 reads "Wards Cove Packing Co. v.
Atono" and section 3 "Wards Cove Packing Co, v. Atonio". The case is Wards
Cove Packing Co. v. Atonio, 490 U.S. 642 (1989), and GovInfo's PDF text layer
for the same page reads "Atonio" both times. The loader does not touch the text, so
these are in GPO's file as published. Other cases found while reading:

| Text served | Printed | Where |
|---|---|---|
| shall lie applied | shall be applied | 78 Stat. 254; 86 Stat. 354 |
| Act of 1065 | Act of 1965 | Pub. L. 92-318, long title |
| Higher Education Act of 1995 | Higher Education Act of 1965 | Pub. L. 94-482 |
| Vocational Education Act of 1983 | Vocational Education Act of 1963 | Pub. L. 94-482 |
| canned out | carried out | Pub. L. 89-554, 5 U.S.C. 571 |

### Finding them

Four methods, from cheapest to most thorough. Each writes candidates with the
law, section identifier, the word in context and the suggested reading.

1. **Known confusions.** Search the stored section text for patterns OCR
   produces from print: `lie` for `be` before a past participle (`shall lie
   applied`), `rn`/`m`, `li`/`h`, `ii`/`u`, `cl`/`d`, `0`/`o` and `1`/`l`
   inside words, a comma after an abbreviation that takes a period (`Co,`,
   `U.S,C.`), and `tbe`, `tlie`, `aud`, `bv` for `the`, `and`, `by`.
2. **Impossible years.** A four-digit year in a statute that is before 1776 or
   after the law's enactment date is a candidate (`Act of 1065`; the
   "Higher Education Act of 1995" in a 1976 law). Check named Acts against the
   site's own short titles: an Act cited by a year that no law of that year
   carries is a candidate.
3. **A lexicon from the typeset volumes.** Build a word list and bigram counts
   from volumes 117 to 137 and the PLAW files, which are not OCR. A token in
   volumes 1 to 116 that is not in the lexicon, but is within edit distance 1
   or 2 of a frequent word in the same bigram context, is a candidate
   (`Atono` beside `Atonio`, `canned out` where `carried out` is common).
   Proper names repeated within one law are a strong check: a name spelled two
   ways in one law is almost always one misreading.
4. **A second text.** Compare section text with an independent copy, word by
   word after normalising whitespace and punctuation:
   - the Statute Compilations (`/us/sComp/…`), which are born-digital and
     cover many amended Acts (`ingest/comps.py`);
   - the US Code, where a section of an Act is set out as a note or enacted
     as a Code section (the citation index, `ingest/citations.py`, links them);
   - GovInfo's PDF text layer for the law's pages, a separate OCR pass, so
     its errors fall in different places.
   A difference that the second text agrees with the printed page on is an
   error in ours.

Run 1 and 2 first over all volumes; they need no network and find the
commonest errors. 3 needs the lexicon built once. 4 is the most reliable and
the slowest; run it on the laws people read most (those with Code
classifications and Statute Compilations) before the rest.

### Correcting them

The stored XML stays GPO's text (CLAUDE.md rule 3), so a correction is a layer
the reader applies when it serves the text, on the long-title overlay's terms:

1. `ingest/corrections/text.json`: per law and package, a list of
   `{identifier, source_says, reads, evidence, checked}`, where `identifier` is
   the section or provision, `source_says` the text as GPO has it with enough
   context to be unique within that provision, and `reads` the printed text.
2. The loader applies each entry to the stored copy of the served text only
   when `source_says` occurs exactly once in that provision, wraps the result
   in a marked element (for example `<inline role="corrected"
   source="Atono">Atonio</inline>`) so the original stays in the XML, records a
   warning for each entry that no longer matches, and sets
   `provenance.text` to `gpo-uslm+corrected-text`.
3. The reader shows a corrected word with a mark that names GPO's reading
   and the page, and the note's source sentence says the text has
   corrections.
4. `?format=xml` serves the XML with the marked elements; an option to serve
   GPO's file unaltered stays available.

This needs an ADR before it is built, since it changes what the stored XML
holds. Until then, the candidate lists are the deliverable: commit them under
`docs/verification/ocr/` with the method that produced each, and report the
confirmed ones to GPO.

### Order of work

1. Run the long-title page comparison over all volumes and add entries for
   what it confirms.
2. Run methods 1 and 2 over volumes 1 to 116 and commit the candidates.
3. Confirm a sample of each pattern against the page images to measure how
   often each pattern is a true error.
4. Write the ADR for the text-corrections layer, then build it with tests,
   starting with the confirmed cases above.
5. Build the lexicon (method 3) and the second-text comparison (method 4),
   and work through their candidates by how often each law is read.
6. Send GPO the confirmed errors for both titles and text.
