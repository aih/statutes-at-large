# BUILDLOG

One entry per session: what was asked, what was decided, what was verified.

## 2026-09-07 — stage 1: schema, repository, STATUTE loader

Asked: build stages 1 and 2 of the statutes API design in a new repository.

Done in this session by the main agent:

- Schema (`db/models.py`, migration `5afe43f05819`), the `Repository` protocol
  and its SQLAlchemy implementation, identifier parsing, `params.py`, the
  citation redirector, the app skeleton.
- The STATUTE volume loader with the section-7 identifier rules, the numbering
  pass for colliding law numbers, and the load report.
- Volumes 64 and 124 loaded into Postgres; reports in `docs/verification/`.
- 64 tests over SQLite and verbatim slices; `make test` and `make test-slow`
  green.

Decisions: ADR-0001 to ADR-0005.

Verified: `make test-all` (64 passed); `python -m ingest statute` over volumes
64, 72, 124, 137 (counts in `docs/verification/README.md`; 72 and 137 parsed
but not committed as reports because only 64 and 124 were asked for).

## 2026-09-07 — stage 2: API routes, COMPS, the two views

Two subagents in worktrees, each with its own tests, merged by the main agent:

- Enacted-view routes (`api/routes.py`, `api/schemas.py`, `api/responses.py`,
  `tests/test_api.py`, 34 tests): `/api/v1/us/pl|pvtl|act`, `/us/stat`,
  `labels`, `status`, `laws/{c}/{n}[/sections/{num}]`; ETag, `If-None-Match`,
  `Cache-Control` per design section 5.
- COMPS (`ingest/govinfo.py`, `ingest/comps.py`, `api/comps.py`, 48 tests):
  the GovInfo client, parser, loader with `comp_versions`, the poller, the
  `comps` CLI, `/us/sComp/…`, `/comps`. Live: four packages loaded, one poll.

Main agent after the merge: `alternatives` for the enacted view
(`api/alternatives.py`), `view=compiled` served through the counterpart,
level-aware note wording in `params.py`, the loader fixes the era sweep found
(Roman chapter numbers, several `pLaw` per component, chapter in the preface,
repeated laws), volumes 26 and 68 loaded so the Sherman Act and the Atomic
Energy Act meet their compilations in tests and in Postgres.

Decisions: ADR-0006 (restated acts), ADR-0007 (compilations).

Verified: `make test` 153 passed; `make test-slow` over volumes 64, 72, 116,
124, 137; the compose stack on :8010 serving both views from Postgres.

## 2026-09-08 — stage 3: the citation index, the classification mirror, `cited-by`, `currency.amended`

Asked: build design stage 3 (sections 4, 5 and 6): the `citations` table from
`dreamproit/uscode`, the `classifications` mirror, `GET /api/v1/cited-by`,
and `currency.amended.status` from evidence.

Main agent first: the schema (`citations`, `classification_files`,
`classifications`, `classification_source_checks`; migration `4381d4019386`),
the `Repository` index methods (`cited_by`, `source_credit_evidence`,
`classification_rows`, `classification_amendments`, `index_coverage`,
`enacted_dates`, the two statuses), the citations loader (`python -m ingest
citations --from-hub | --from-dir`, one row per `<ref href>` and per `<a href>`
in revision-note tables, replaced per US Code title, a `USCODE` source check
with the dataset revision), a 57-row parquet fixture cut by
`scripts/extract_citations_fixture.py`, `amended_sentence` and `cited_by_note`
in `params.py`, pyarrow in a `dataset` dependency group.

Two subagents in worktrees, neither touching `storage/`, `db/` or `params.py`:

- (a) `ingest/classifications.py` (`python -m ingest classifications
  [--congress N] [--from-dir PATH] [--force] [--report DIR]`): the US Code
  site's `classifications/tables` listing and `entries` pages, paced at ten
  requests a second, 429 waited out, 5xx retried; one `classification_files`
  row per `pl` table, replaced wholesale when the rows' hash changes, skipped
  when the listing matches what is stored; a check row per run. `GET
  /api/v1/cited-by` (`api/cited_by.py`), and `citations` and `classifications`
  blocks on `/status`. Fixtures: the listing and the first 40 rows of tables
  118-2 and 104 (`tests/fixtures/classifications/`). 30 tests.
- (b) `api/currency.py`: `decide` over the three evidence calls, `later` by
  (congress, number) then by date, `latest`, the codified alternative from the
  index; `LatestOut`, `AmendedOut.of`, `LabelCurrencyOut.amended`. 18 tests,
  with classification rows inserted for the module.

Main agent after the merge: one ADR-0010 from the two drafts, README,
this entry; the full `current` config and the 31 `pl` tables loaded into the
dev Postgres (`docs/verification/citations.json`, `classifications.json`);
the compose stack on :8010 checked on `/us/pl/83/703/s1`,
`/us/act/1890-07-02/ch647/s1` and `cited-by?identifier=/us/pl/104/333/s814`.

Decisions: ADR-0008 (the citation index: `current` config, one row per ref,
replaced per title), ADR-0009 (the tables mirrored through the US Code
site's API), ADR-0010 (`currency.amended` at request time; the classification
rule is a join).

Verified: `make test` 220 passed, 5 deselected, no network; the citation load
over Postgres in 405 s (1,081,463 rows); the mirror in 78 s (144,885 rows,
31 files, 104th to 119th Congress).

## 2026-09-08 — stage 4: public laws from PLAW bulk data

Asked: build design stage 4 (sections 2, 6 and 9): PLAW packages from the
113th Congress onward from GovInfo bulk-data USLM, replacing the
volume-derived units for those laws, with a poller and the PLAW collection on
`/status`.

Main agent first: `ingest/plaw.py` (one `pLaw` file to a `LawRecord` with
GPO's identifiers read from the XML, `provenance_identifiers = "gpo-uslm"`,
the rules-1.0 fallback for levels the file leaves unidentified, counted per
level; the citation, volume and pages from `citableAs`, the running-head
instruction and the page markers; quoted sections skipped; `python -m ingest
plaw fetch | load` from the per-congress zip, a directory, or files;
`make fetch-plaw`, `make plaw`), the precedence in `ingest/load.py:
_write_law` (`SOURCE_PRECEDENCE`, `WriteOutcome`, `laws_kept_from_plaw`,
compilations re-pointed), the identifier comparison per level written to
`docs/verification/plaw-{congress}.json`, `Repository.law_sources` and the
PLAW `collection_status` by congress. Fixtures: four whole bulk-data files and
the listings (`tests/fixtures/plaw/`); the 137 slice gains 118-3 so one law
stays volume-derived in the test database. 20 tests.

Two subagents in worktrees, neither touching `storage/`, `db/` or `params.py`:

- (a) `ingest/plaw_poll.py` (`python -m ingest plaw poll [--congress N]
  [--since YYYY-MM-DD] [--force] [--limit N] [--from-dir PATH] [--report DIR]
  [--json]`): the bulk listings against the stored `laws` rows; a file is due
  when no PLAW-derived row has its package id, when the listing time is later
  than `loaded_at`, or under `--force`; a congress with nothing PLAW-derived
  or more than half its files due is loaded from its zip, otherwise file by
  file with a commit per law; one `PLAW` check row per run. `make plaw-poll`.
  17 tests over respx and the fixture directory.
- (b) the API side: `ProvenanceOut` names the three identifier provenances,
  `CollectionStatusOut` gains `congresses` and `laws_by_congress`,
  `GET /api/v1/laws/{c}/{n}` gains `sources` (`LawSourcesOut`), README's
  route table, stage 4 paragraph and "Not yet served". 6 tests, including
  `alternatives` and `view=compiled` over a PLAW-derived unit with a
  compilation inserted for the module.

Main agent after the merge: the running head settles the volume when
`citableAs` disagrees (five files); `--volumes-dir` makes the comparison
reproducible on a re-load; the 113th to 119th Congresses loaded into the dev
Postgres from the zips (2,149 laws, 55,897 units, 63 s; 34 laws of volume
137 replaced; 11,840 identifiers on 13 levels compared, all agree); a live
poll (2,149 listed, none due, 12 s); the compose stack on :8010 checked on
`/us/pl/118/5/dA/tI/s101`, `/us/pl/118/22/s101` (same served identifier,
text, pages and alternatives as before the load; `law.source` and
`provenance` now PLAW and `gpo-uslm`, and the latest amending law 118-35
carries its date now that it is loaded), `/us/stat/137/112`,
`/laws/118/22` and `/status`; ADRs, README, CLAUDE.md, this entry.

Decisions: ADR-0011 (a PLAW package outranks the volume file), ADR-0012 (what
stays volume-derived: private laws, the 104th to 112th), ADR-0013 (GPO's
identifiers are read; rules-1.0 fills the gaps; the running head wins over a
wrong `citableAs`).

Verified: `make test` 263 passed, 5 deselected, no network; the seven
reports in `docs/verification/`.

## 2026-09-08 — stage 5: the reader, the citation parser, the US Code site integration

Asked: build design stage 5 (sections 3, 4, 5 and 7): the reader at `/app`,
the citation parser behind `GET /api/v1/cite`, and the US Code site's links
to this site.

Main agent first: `citeparse.py` (pure; 125 accepted-forms cases in
`tests/test_citeparse.py`), `api/cite.py` (`GET /api/v1/cite?q=`: parse,
then `Repository.labels`, `stat_page` or `get_comp_unit`; 422, `exists:
false`, `exists: true`; `kind: "usc"` with the US Code site's URL and no
check; 60 requests then 2 a second; `max-age=300`; ETag), `CiteOut`,
`cite_note`, `cite_not_a_citation` and `cite_chapter_not_on_page` in
`params.py`, `POST /labels` answering a `/us/stat/{vol}/{page}` identifier
with the page's documents (`LabelPageOut`), `make cite`, the architecture
test that the parser imports no storage, db, fastapi or sqlalchemy, and
`docs/plans/2026-09-08-reader-contract.md` (every route each reader page
calls and every sentence it prints verbatim). Committed before delegating;
`make test` 408 passed.

Two subagents in worktrees, neither touching `api/`, `storage/`, `db/` or
`params.py`:

- (a) the reader, `frontend/`: Astro 5 with TypeScript and USWDS 3, SSR on
  Node at `/app`, one typed client over `/api/v1`, the pages of the contract
  (`/app/`, `/app/goto`, the enacted unit page shared by `/us/pl`, `/us/pvtl`
  and `/us/act`, `/app/us/sComp`, `/app/us/stat`), the typed USLM renderer
  ported from the US Code site's and adjusted to statutes USLM, the
  reference rule over `/labels`, the "cited by" panel, previous and next
  from the law's table of contents, the API's `Cache-Control` copied; the
  compose `frontend` service and the Caddy `handle /app*` block; `make dev`
  (API and reader), `dev-web`, `test-web`, `test-e2e`. 62 vitest units, 17
  Playwright tests with axe, `astro check` clean.
- (b) the US Code site, branch `statutes-links` in a worktree of
  `../uscode-redesign` (four commits, not pushed): `fetchStatuteLabels`
  (`POST {STATUTES_ORIGIN}/api/v1/labels`, 100 per request, cached five
  minutes, nothing when the origin is unset or the call fails),
  `citedStatuteIdentifiers`, `resolveRef` linking `/us/pl/`, `/us/pvtl/`,
  `/us/act/` and `/us/stat/` refs to this site when `exists: true` with the
  hover label, govinfo for `false` or no answer; the version timeline's law
  chips linked to `/us/pl/{c}/{n}?view=enacted` and to each section
  designator; `pl_sections` on `VersionLawOut`, read at request time from
  the classification rows; `STATUTES_ORIGIN` in `.env.example` and both
  compose files. Verified there: `make test` 869 passed, 2 skipped;
  `make test-web` 517 passed; the CSP needs no change (the labels call is
  server-side; the links are navigations). 13 `astro check` errors
  pre-exist on its `main`.

Main agent after the merge: the compose stack rebuilt with the reader
(`docker compose up -d --build`, the proxy recreated for the new Caddyfile)
and checked on :8010: `/app/us/pl/81/740/s3` (immutable),
`/app/us/act/1950-08-30/ch823/s3` (the alias sentence),
`/app/us/pl/118/22/s101` (the section-number sentence and the amended
sentence naming Public Law 118-35), `/app/us/pl/118/5/dA/tI/s101/a` (the
provision marked `target` inside its section), `/app/us/sComp/83/703/tI/ch1./s1`
(`max-age=300`, immutable with `?through=118-67`), `/app/us/stat/137/112`,
`/app/goto?q=110 Stat. 4196` (404, `no-store`, the note), `/app/goto?q=garbage`
(422, the detail), `/app/goto?q=Pub. L. 81-740, § 3` (307 to the unit),
`/app/goto?q=43 U.S.C. 1701` (307 to the US Code site), and the bare
citation URL redirecting a browser into the reader; the axe spec widened to
one page of each kind (twelve pages, no violations); ADR-0014, 0015, 0016;
README; this entry.

Decisions: ADR-0014 (the reader's stack and what it prints verbatim),
ADR-0015 (the citation parser's forms and failures), ADR-0016 (the
cross-site link rule in both directions).

Verified: `make test` 408 passed, 5 deselected, no Node, no network;
`make test-web` 62 passed; `make test-e2e` over the compose stack 26 passed;
`npx astro check` 0 errors.

## 2026-09-08 — the deployment: the shared box, the edge, the weekly update

Asked: build the deployment of statutes.linkedlegislation.org per
`docs/plans/2026-09-08-deployment-plan.md` (accepted: the US Code site's
`t4g.large`, a second compose project behind one edge Caddy, bots
disallowed, cross-site links allowed) and its counterpart on the US Code
site. Nothing touches AWS until told.

Main agent first: the reader forwards the browser's address on every
server-side call (`CallOptions.clientAddress` in `frontend/src/lib/api.ts`,
`clientAddressOf` in each page, a vitest unit over the header),
`/app/healthz` (200, no API call), `deploy/Caddyfile` with `header_up
X-Forwarded-For {client_ip}` and `trusted_proxies static 10.83.0.0/24` (the
edge subnet; `private_ranges` would trust a workstation peer on the dev
stack), the weekly update's flags (`fetch-statute --if-changed` over the
Hub tree listing, `statute --changed-only` over `source_checks.source_sha256`
with migration `9c1f2b7d3e40`, `citations --from-hub --if-changed` over the
dataset revision; `/status` `citations.checked_at`), `make load-prod`,
`update-prod`, `update-prod-check`, and the reader contract's forwarded
address section. Checked on the compose stack: a forged `X-Forwarded-For`
from the workstation is keyed on the peer, `/app/goto` is keyed on the
browser's address. Committed before delegating.

Two subagents in worktrees:

- (a) this repository's deployment files: `docker-compose.prod.yml` (no
  published ports, ECR images with `build:` fallback, healthchecks,
  `mem_limit` 768m/512m/384m/64m, the proxy on `edge` as
  `statutes-proxy`), `.env.prod.example`, `deploy/edge/` (compose,
  Caddyfile, `up.sh`, README), `docker-compose.edge.yml` (the rehearsal
  override), `deploy/lib.sh`, `provision.sh`, `admin-grant.sh` and its
  bootstrap policy, `bootstrap-box.sh`, `deploy-on-box.sh`,
  `update-sources.sh`, `install-crons.sh`, `watchdog.sh`, `alarms.sh`,
  and the three workflows. `shellcheck`, `actionlint`, `docker compose
  config` and `caddy validate` clean. The rehearsal on this machine: the
  edge on :8020, both dev proxies joined.
- (b) the US Code site's branch `shared-edge` (three commits in
  `../uscode-redesign/.claude/worktrees/shared-edge`, not pushed): the
  proxy without ports on `edge` as `uscode-proxy`, its Caddyfile with the
  same trust rule and `{client_ip}`, the deploy check and watchdog through
  the edge by hostname, `docs/deploy.md` section 9 "Sharing the box",
  ADR-0020 and ADR-0029 amended, `docs/verification/xff.md` with the
  measurement. There: 867 passed 2 skipped; 473 vitest.

Main agent after the merge: the end-to-end rehearsal through the edge
(both hostnames, the bare citation URLs redirecting a browser, robots,
the forged header replaced at the edge, one address drained while another
answers), `.dockerignore` for both images, ADR-0017, ADR-0018, README,
CLAUDE.md, this entry; the rehearsal taken down with both dev stacks left
running.

Decisions: ADR-0017 (two sites, one edge: what is shared, the trusted
subnet, the reader's forwarded address, the cut-over order), ADR-0018
(the weekly update: what each step asks its source, the dump that follows
the data, the two schedules).

Verified: `make test` 419 passed, 5 deselected, no Node, no network;
`make test-web` 68 passed; `make test-e2e` over the edge on :8020 26
passed; `npx astro check` 0 errors; `alembic upgrade head` on the dev
Postgres. Not run: anything against AWS, the box scripts end to end.

Next, with the user's go-ahead: plan section 3 (AWS, once), section 4 (the
box and the cut-over), section 5 (the load), then `STATUTES_ORIGIN` on the
US Code site once `statutes-links` is merged.

## 2026-09-09 — go-live: AWS, the box, the cut-over, the load

Asked: take the site live per `docs/plans/2026-09-09-go-live-prompt.md`,
one section at a time.

Preflight. `AWS_PROFILE=uscode-admin` is the IAM user
`linkedlegislation-deploy`, the ordinary deploy identity; no profile on
the workstation holds IAM, so the IAM step ran from CloudShell under the
user's administrator login. CI on `822bd82` had failed in shellcheck:
Ubuntu's 0.9.0 reports SC2317 on every line of a function invoked only
through `step`; 0.11.0 here does not. Fixed with SC2317 in the two
directives. The box: `i-06b433caacd78fd96`, `t4g.large`, us-east-1a,
Elastic IP `52.1.30.78`, 7.8 GB memory with 2.9 GB available, the US Code
volume 120 GB at 36%; Docker Compose v5.3.1; no `make`.

Section 3, AWS. `admin-grant.sh` (CloudShell): the inline policy
`statutes-backups` on `uscode-site`, the OIDC role
`arn:aws:iam::739065237548:role/statutes-github-deploy`. Its existence
check had swallowed the error text, so an invalid token read as "role
does not exist"; it now prints the error and the identity. `provision.sh`
(CloudShell): the volume `vol-01fbc07d5cab61539`, 40 GB gp3, attached as
`/dev/xvdc`; the bucket with its lifecycle and public-access block; the
two ECR repositories with the ten-tag lifecycle. The A record in zone
`Z007577931KDAIYFR232H`. `deploy/provision-policy.json`, the actions the
deploy identity lacked (S3 bucket, ECR, SNS, Route 53 writes and the IAM
reads), attached as the managed policy `statutes-provision`: at 2,057
bytes it is over the 2,048-byte inline limit for a user. The harness's
permission classifier declined every AWS write and SSM write from this
session; the user ran the AWS writes, and the SSM writes went through a
one-file runner the user allowed.

Section 4, the box. `bootstrap-box.sh` in the user's SSM session, the key
read with `read -rs` so it is in no history: `/dev/nvme2n1` formatted and
mounted by UUID at `/var/lib/statutes`, the clone, `.env` mode 600 with
the eight keys, `/etc/cron.d/statutes`. The cut-over: the US Code `.env`
set to `SITE_ADDRESS=http://uscode.linkedlegislation.org:8000`; the user
merged `shared-edge` (rebased over one PR merged since); its first deploy
failed at `up` with "network edge declared as external, but could not be
found" before touching a container, so the network was created by hand
(`docker network create --subnet 10.83.0.0/24 edge`) and the deploy
dispatched again; it ended at its robots check as its runbook says;
`deploy/edge/up.sh` brought the edge up; the US Code site answered
through it within a minute with a fresh Let's Encrypt certificate. The
fix: `up.sh --network-only` as the cut-over's first step, ADR-0017
decision 6, the plan, the edge README, and the US Code site's
`docs/deploy.md` section 9 (its PR #77). Then `AWS_DEPLOY_ROLE_ARN`,
`deploy.yml` on dispatch: images built and pushed in 2m37s, the box's
deploy from `0a926d5` through the robots check. `alarms.sh`:
`statutes-alerts`, `statutes-site-down`, `statutes-disk-high`; the
CloudWatch agent's `uscode.json` gained `/var/lib/statutes` under `disk`
and was reloaded (`mount_points` shows all three). `make` installed.

Section 5, the load. `make load-prod` detached under `nice`, 06:41 to
07:38 UTC: 137 volumes fetched (2.3 GB), all 137 loaded in 35 minutes
with no error, volumes 7 and 8 empty (the treaty volumes), 137 reports in
`data/verification/`; PLAW 113th to 119th, 2,149 laws in 8 minutes
(1,773 replaced volume-derived, 342 new: the Hub's volume 137 holds 34
laws); citations 1,081,463 rows over 56 titles in 481 s, dataset revision
`a34c462`; classifications 31 files, 144,885 rows; the first COMPS run
397 of 400 packages, three failed (GovInfo 400 on the USLM of
COMPS-17514 and COMPS-10414; COMPS-77777777 carries no identifier). The
database is 2,676 MB. `/status` lists 126 `STATUTE` volumes, not 137:
the count is of volumes with volume-derived laws, and the PLAW load
replaced every public law of volumes 127 to 137 except the private laws
of 132 and 136 (ADR-0011). The first dump:
`s3://statutes-linkedlegislation/db/statutes-2026-09-09.dump`, 621 MiB.
The smoke test passed; Playwright 26 passed after the two 404 cases were
pointed at `/us/stat/999/1` (they had assumed volume 110 absent, true of
the fixture database only). `make update-prod-check`: three checks
written, 137 volumes listed and unchanged, nothing fetched, `stale`
false. The COMPS walk: GovInfo lists newest first and a poll's default
start is the newest date seen, so the plan's repeated `--limit 400`
re-saw the same packages; `--limit` now counts packages fetched, `make
comps-walk` names the start, and the unit `statutes-comps-walk` runs it
hourly until a run fetches nothing (log `logs/comps-walk.log`).

Decisions: none new. ADR-0017 decision 6 amended (the network first).

Verified: `make test` 420 passed, 5 deselected; the smoke test and 26
Playwright tests over the live site; both hostnames through the edge;
the dump in the bucket; the alarms in `INSUFFICIENT_DATA` until the
watchdog and the agent publish. Not done: `STATUTES_ORIGIN` on the US
Code site (`statutes-links` unmerged there); the SNS subscription awaits
the user's confirmation; the remaining worktrees `agent-a09…`, `a8e4…`,
`ad80…`, `ae81…`, `aefd…` are earlier stages' and were left.

## 2026-09-09 — planning: the reader improvements

Asked: plan seven reader changes for later sessions to build on
cost-efficient models: the text of a Statutes at Large page, the law
page's load time and its pages list, a fixed header, a side rail with
the page's panels and the law's contents, top and bottom links,
keyboard shortcuts, and keyword search in the citation box as on the
US Code site.

Measured on the live site: `GET /api/v1/us/pl/117/328` is 4,748,777
bytes in 4.8 s (`text` is the whole law's plain text, 4,548,249
characters, parsed from the 20 MB law XML on every request; `pages`
lists 1,653 rows); `/app/us/pl/117/328` is 565,162 bytes in 4.0 s;
`/us/stat/110/4196` holds Public Law 104-333 with the marker in
section 814. The US Code site's search is the OpenSearch engine
(its ADR-0028, 0031, 0051), not the browser description format; the
box has 8 GB with that site's cluster at a 2 GB heap, so a second
cluster does not fit and the plan shares that one over its network.

Written: `docs/plans/2026-09-09-reader-improvements-plan.md` (six
packages A to F with API shapes, file ownership, tests, ADRs 0019 to
0023, a wave table with a model per package, and a measured
acceptance list) and `2026-09-09-reader-improvements-prompt.md`.

Decisions: recorded in the plan, to be filed as ADRs by the packages.
Nothing built; nothing committed.

## 2026-09-09 — the COMPS walk ends; its failures documented

Asked: read the walk's state on the box after the monitor saw the loaded
count hold at 2,675 for 100 minutes; document the packages that failed to
load; push the held commit.

Found: the unit `statutes-comps-walk` was still active after seven runs.
The seventh saw 2,685 packages, 2,675 already current, 10 fetched and 10
failed, 0 new; the walk's stop rule was "0 fetched" and a failed package
counts as fetched, so it would have retried the same 10 every hour. The
user stopped the unit over SSM. The 10, from their summaries and USLM:
four with no USLM on GovInfo (the `uslm` endpoint answers 400: the Railway
Labor Act, the Consolidated Appropriations Act 2023, two more); five USLM
files of 2 to 7 KB with `meta` and no `main`; and COMPS-77777777, the whole
Public Health Service Act in 13 MB, whose 25,701 identifiers have an empty
law slot (`/us/sComp//tI/s1`) and whose summary names no law. The act is
served title by title under `/us/sComp/78/410`; the bare prefix resolves to
the title XXXII file (marked repealed), since ADR-0007's whole-act rule has
no whole-act file to pick. Left as a follow-up with the walk's stop rule
in the box script.

Written: the README's compilation section, ADR-0007's consequences, the
deployment plan's walk line, a Statute Compilations section in
`docs/verification/README.md`, and the reader's front page, which now
prints the packages loaded against the packages the last check saw and a
sentence for the difference (`Status.checks` added to the reader's types).

Decisions: none new.

## 2026-09-09 — the walk script in the repo, stopping on a run that loaded nothing

Asked: fix the walk's stop rule, in a worktree, as a PR.

Written: `deploy/comps-walk.sh`, the loop the box ran from an ad hoc
`/var/lib/statutes/comps-walk.sh`, now in the repo: `make comps-walk`
(overridable as `WALK_CMD`) every `INTERVAL` seconds, at most `MAX_RUNS`,
each run logged whole, ending on a run whose summary line carries
`ingest.comps.NOTHING_NEW` (`, 0 new, 0 new versions,`). `summary_line`
is the one line `comps poll` prints, extracted so the test can build the
lines the script sees. `tests/test_comps_walk.py` runs the script against
a fake poll: it ends on the first run that loaded nothing and stops at
`MAX_RUNS` otherwise. README, the deployment plan, ADR-0007 and the
Makefile name the script and the `systemd-run` line that starts it.

Decisions: none new; ADR-0007's consequence names the script.

## 2026-09-09 — the reader improvements: six packages in three waves, and the site-down alert

Asked: build `docs/plans/2026-09-09-reader-improvements-plan.md`, packages
A to F in three waves, each package a subagent in its own worktree on the
model the plan's wave table names; merge into `main` in order; run `make
test`, `make test-web` and `make test-e2e` after each merge; push once per
wave; leave the compilations session's files alone; finish with the
acceptance list measured on the box. Later in the session: the "site down"
mail arrives too often; review and fix it as a separate wave.

Wave 1. A (Sonnet): `Law.xml` is a deferred column, `get_unit` takes
`wanted`, a law's and a node's `text` is empty and their XML is read only
for `format=xml`; the compiled side is left to the compilations session
(ADR-0019). B1 (Opus): `uslmtext.slice_between` and `page_slice`; each
document of `GET /api/v1/us/stat/{vol}/{page}` gains `units` and `text`;
`format=xml` answers one `slice` per law; the slice is cached on `(law.id,
content_hash, page)` at 256 entries; `page_label` moved to `uslmtext.py`.
Measured on the dev database, `/us/stat/136/5000` inside Public Law
117-328 (11.3 MB of XML): 1.41 s first, 0.16 s cached, 0.11 s for the 304,
so no `stat_page_slices` table (ADR-0020). E1 to E3 (Opus for the query
builder and the sync, Sonnet for the CLI, the route, the compose files and
the deploy steps): `storage/search.py`, `storage/searchquery.py` (the scopes
`law:`, `congress:`, `year:`, `vol:`, `kind:`, `view:`, `heading:`;
`simple_query_string` with `default_operator: and`, no fuzziness, the
`<em>` highlighter, facets over `congress`, `kind` and `view`, three
sorts), `ingest/search_sync.py` (one document per unit with text or
heading, plus the compiled sections of each compilation's current version;
the mapping fingerprint; the alias `statutes_units` promoted in one call),
`python -m ingest reindex-search`, `make reindex-search`, `GET
/api/v1/search`, the dev `opensearch` on host port 9201, the deploy's
`--if-changed` step and the weekly update's step (ADR-0023). `law:117-328`
filters `law_identifier`; a compiled document's `_id` carries its COMPS
package; `citation_sort` is the padded volume, the page with its letter
prefix, then `seq`. The dev index built in 60 s: 75,154 enacted and 687
compiled documents.

Wave 2. C (Sonnet, the sticky header and the end links drafted on Haiku):
the header is one row of 56 px at 375, 700 and 1280 (`--sticky-h` 3.5rem);
`Rail.astro` lists the page's panels and the law's contents, bounded to the
open branch above 300 units (checked against Public Law 117-328's
2,155-unit toc); Contents and Pages are closed disclosures; the reader's
first inline script (380 bytes) opens a disclosure a fragment names;
`jsbudget.test.ts` and `docs/js-budgets.json` ported (ADR-0021). B2
(Sonnet): the stat page renders its slice through the USLM renderer with
numeric neighbours, "Begins inside Sec. N — Read section N in full", and
the Documents list reworded. E4 (Sonnet, the syntax page on Haiku):
`/app/search`, `/app/search/syntax`, `/app/goto`'s 422 becomes a 307 to
`/app/search?q=`, the box's placeholder is "Citation or words"; facet links
are edited in TypeScript from the query string, not built from the facet
counts.

Wave 3. D (Sonnet): `lib/shortcuts.ts`, `KeyboardNav.astro` (2,759 bytes)
and `ShortcutsDialog.astro`; every route under `Base.astro` ships 3,139
bytes of inline script and the ceilings rose from 1,000 to 3,500
(ADR-0022); `[` and `]` step the `[id]` children of the rendered section;
`c` reaches the rail when pinned, else `#contents`. F (Haiku): README,
CLAUDE.md's ADR list, this entry; the Haiku draft of the README's chrome
sentences and of this entry was corrected by hand.

The alert wave (Opus). The mail was the US Code site's `uscode-site-down`.
This site's deploy of `dd76171` at 16:36 UTC attached
`statutes-at-large-api-1` to `uscode-redesign_default`, where Docker
registers the service name `api` as an alias; the US Code reader's
`API_BASE_URL=http://api:8001` reached this site's API, its pages answered
404 and 500, and its watchdog restarted its stack six times. `d75ec7e`, a
hotfix pushed between waves, detached the API; `search-relay`
(`alpine/socat:1.8.1.3`, 32 MB, no ports) now carries the cluster
connection and is the only service of this project on that network;
`tests/test_compose_networks.py` asserts the rule. The watchdog publishes
`ApiUp`, `AppUp` and `EdgeUp` beside `SiteUp`, restarts only the half that
failed, restarts nothing when 443 refuses, and reads a probe inside the
deploy's marker window as up; `statutes-site-down` evaluates five of the
last seven minutes with `breaching` and its OK action kept, applied with
`deploy/alarms.sh` (ADR-0024). `--limit-concurrency`, every `mem_limit`,
the restart threshold and the cooldown are unchanged. This site's own alarm
had not fired since the cut-over.

Also: the search route answered 500 on the box with `SEARCH_PASSWORD`
unset; `SearchNotConfigured` is now a 503 with the same sentence. The
first reindex on the box was OOM-killed at 506 MB inside the api
container's 512 MB limit after 434,025 of 434,044 enacted documents: a
500-row batch carried every section's `xml`, and the compiled join carried
the whole compilation's `xml` once per row. The streams now select the
unit's columns by name; measured locally over 75,154 documents, peak RSS
went from 2.29 GB to 222 MB (`80ae003`), and the deploy's `--if-changed`
step finished the box's index. The
vitest run rewrites `docs/verification/js-bytes.json`, which blocked one
merge until the artifact was discarded; it is regenerated and committed
after each merge. A worktree branches from the pushed `main`, not the local
one, so each wave-2 and wave-3 agent merged `main` first.

After the acceptance list, at the user's request: a version and commit
line at the foot of every page in the US Code site's form (`Source:
github.com/aih/statutes-at-large — version 0.1.0, commit <sha>`), the sha
carried into both images as `GIT_COMMIT` by `.github/workflows/deploy.yml`'s
build args and read by `frontend/astro.config.mjs`'s Vite defines and by
`site_version.py`; `GET /health` and `GET /api/v1/status`'s `site` block
answer the same version and commit. README gained "What is live" with the
load numbers and the `GET /api/v1/search` row; the front page's lede and
examples name search and a mid-page Stat. citation; `/docs` names the
search route. `docs/plans/2026-09-09-compilations-prompt.md` holds the
prompt for the compilations session: the compiled side of ADR-0019
(`/us/sComp/74/271` answers 8.4 MB in 4.6 s) and the bare prefix of a
per-title compilation.

Decisions: ADR-0019 to ADR-0024; ADR-0017 decisions 2 and 9 and ADR-0023
decision 2 amended.

Verified after the last merge: `make test` 556 passed, 5 deselected; `make
test-web` 107; `make test-e2e` 65 over `make dev`; `npx astro check` 0
errors on every frontend package; shellcheck on the deploy scripts. Live
after wave 1: `GET /api/v1/us/pl/117/328` 146,610 bytes in 0.39 to 0.45 s
inside the box, about 1 s over TLS from a workstation; `/us/stat/136/5000`
10 ms cached. Live after wave 2: `/app/us/stat/110/4196` prints the slice,
"Begins inside Sec. 814" and the link to `/app/us/pl/104/333/d1/tVIII/s814`
in 0.7 s; `/app/goto?q=wild horses` is a 307 to `/app/search?q=wild+horses`;
the citation form still lands on the section. Not done at the time of
writing: `SEARCH_PASSWORD` on the box and the first reindex (the user's, in
an SSM session); the same alarm damping recommended for the US Code site.

## 2026-09-09 — the compiled side of ADR-0019, and the bare prefix of an act served title by title

Asked: `docs/plans/2026-09-09-compilations-prompt.md`. The compiled answer
stops carrying the whole compilation's text; a bare prefix whose act has
one COMPS file per title and no whole-act file gets a rule.

Found: the Public Health Service Act's per-title files are not where the
walk entry above says. GPO wrote their identifiers with the chapter number,
so 32 titles are under `/us/sComp/78/373` and only the repealed title XXXII
(COMPS-10057) under `/us/sComp/78/410`; `/us/sComp/78/373` answered title
VI, the first file by id as text (`10584` < `8771`), and `/us/sComp/78/410`
its one file. Live: `/us/sComp/74/271` 8,385,144 bytes in 4.46 s,
`/us/sComp/78/373` 77,977 bytes, `/us/sComp/83/703/tI` 540,777 bytes.

Written: `CompVersion.xml` is deferred; `get_comp_unit` takes `wanted`;
`compiled_response` negotiates the format first; the root's and a node's
`text` is empty and their `xml` read only for `format=xml`
(`test_no_text_above_a_section` listens on `before_cursor_execute` and
asserts no statement of a JSON answer selects `comp_versions.xml`).
`_gathered_root_result` answers a prefix with no whole-act file: the files
in title order (`storage.identifiers.title_order`, Roman then Arabic then
the rest; `roman_to_int` moved there from `ingest/identifiers.py`), the
act's name from the first file's display title with its suffix removed
(`act_title`), every file's top-level units as `children` in one query,
`files` on the answer, `versions` empty, the hash a sha256 over the files'
hashes, the note's first and third sentences replaced
(`params.compiled_note`), and `format=xml` a 404 with
`params.no_whole_document`. `_toc` skips a gathered root so a per-title
file's `/comps/{id}` still lists its title node. The fixture database's
`/us/sComp/74/271` (COMPS-8755 alone) is the test case
(`test_the_root_of_an_act_served_title_by_title`); the axe list gained
`/app/us/sComp/74/271`. The reader is unchanged: its root title reads
`compilation.display_title`, which the gathered root sets to the act's
name.

Decisions: ADR-0019 gains a "Compiled" section; ADR-0007 decision 8 and its
decision 1 and walk consequence amended. Candidate (b), a redirect to the
first title's file, was not taken. COMPS-77777777 stays unloadable: the
rule gathers files, it does not repair an empty law slot.

Verified: `make test` 560 passed, 5 deselected; `make test-web` 107; `make
test-e2e` 74 over the dev servers. On the dev database: `/us/sComp/74/271`
2,340 bytes in 19 ms, `/us/sComp/83/703/tI` 4,625 bytes in 19 ms;
`/app/us/sComp/74/271` prints "Social Security Act" and the title II node;
`/app/us/sComp/83/703/tI/ch1./s1` renders as before. Live after the
deploy of `89027bd`, over TLS from a workstation: `/us/sComp/74/271` 5,054
bytes in 0.44 s (from 8,385,144 and 4.46 s); `/us/sComp/83/703/tI` 4,625
bytes in 0.30 s (from 540,777); `/us/sComp/78/373` 21,334 bytes in 0.51 s,
"Public Health Service Act", 32 files, 32 title nodes as children, no
versions; `/us/sComp/78/410` 2,346 bytes, the same name over its one
title; `/us/sComp/78/373?format=xml` the 404 sentence;
`/us/sComp/74/271?format=xml` still the 20 MB whole-act document;
`/app/us/sComp/74/271`, `/app/us/sComp/78/373` and
`/app/us/sComp/83/703/tI/ch1./s1` render, the last with its section
body; `/comps/8771`'s `toc` still its title node. Two things met on the
way: `make dev` from a worktree names its compose project after the
directory and tries a second `db` on 5434, which the shared database
already holds (the never-started `statutes-wt-compiled-db-1` container and
its empty volume are left for the user to remove; the servers were run
with `make -j2 dev-api dev-web`); and `storage/search.py` reads
`SEARCH_PASSWORD` from the process environment only, not `.env`, so the
seven search browser tests answer 503 until the shell exports it.

## 2026-09-10 — search settings from `.env`, and fixed compose project names

Asked: `docs/plans/2026-09-10-dev-environment-prompt.md`. `make dev` and
`make test-e2e` from any checkout, including a worktree, with nothing
exported.

Done:

- `storage/search.py`: `SearchSettings` (pydantic-settings, `env_file=".env"`)
  replaces the module constants and `os.environ.get` calls, and holds
  `DISABLE_SEARCH_SYNC`; `ingest/search_sync.py: _disabled` and
  `ingest/reindex_search.py` read it. `tests/conftest.py` sets
  `storage.search.ENV_FILE = None`; the two "no password" tests set
  `SEARCH_PASSWORD=""`. `tests/test_search_settings.py` is new.
- `docker-compose.yml` is project `statutes-linkedlegislation`,
  `docker-compose.prod.yml` project `statutes-at-large` (the box's existing
  name), `docker-compose.edge.yml` none; `tests/test_compose_networks.py`
  asserts all three.
- ADR-0025; ADR-0023 decision 9 amended; README "Running it", CLAUDE.md
  gotcha 10 and the ADR list, `.env.example`.

Verified: `make test` 569 passed, 5 deselected, with `.env` present and with
it moved aside; `make test-web` 107. From this worktree with `SEARCH_*`,
`DATABASE_URL` and `DISABLE_SEARCH_SYNC` unset in the shell: `docker compose
--dry-run up -d db` and then `make dev` printed `Container
statutes-linkedlegislation-db-1 Running` and created nothing, the migration
ran, `GET /api/v1/search?q=rubber` on :8001 answered 200 with 101 results,
and `make test-e2e` passed 74. `docker ps` shows one `db` and one
`opensearch` for the project and no `statutes-wt-*` container. The same from
a fresh worktree at `a20f96e` with only `.env` copied in: `make dev` printed
the running `db`, the API answered search 200, `make test-e2e` passed 74;
the worktree was removed afterwards.

Live after the deploy of `a20f96e` (pushed 23:22 UTC, `/health` reporting
it within two minutes): `GET /api/v1/search?q=rubber` 200, 445 results,
13,308 bytes in 0.45 s over TLS from a workstation; `/app/search?q=rubber`
200. Not checked: `docker ps` on the box, which would show the containers
still named `statutes-at-large-*` after the project name was pinned.

## 2026-09-10 — XML is a section's representation

Asked: `docs/plans/2026-09-10-root-toc-prompt.md`. The compilation root,
the enacted law and every hierarchy node answer their table of contents for
every format; XML is served for a section and a provision only.

Done:

- `params.serves_xml` (the level is `section`). `unit_response` and
  `compiled_response` answer `format=xml` and an XML `Accept:` above a
  section with the JSON body and headers; `_etag` adds `;xml` only where
  XML is served. `xml_url` is `str | None` on `UnitOut` and `CompUnitOut`,
  null above a section. `params.no_whole_document` is gone; a gathered root
  answers like every other root.
- `storage/postgres.py`: `get_unit` and `get_comp_unit` keep `wanted`; the
  private helpers lost it, and `_law_result`, `_comp_root_result` and both
  hierarchy branches set `xml=""` without reading `Law.xml` or
  `CompVersion.xml`. The columns stay deferred; the stat page slice still
  reads `Law.xml`.
- Tests: `test_no_law_xml_is_read_above_a_section` (new) and
  `test_no_text_above_a_section` (extended to the XML requests) listen on
  `before_cursor_execute`. The `format=xml` assertions on `/us/pl/81/740`,
  `/us/pl/111/344/tI`, `/us/pl/118/22`, `/us/sComp/83/703` and
  `/us/sComp/74/271` expect the JSON answer, byte-equal, with the same
  ETag.
- The reader prints "Source XML" only when `xml_url` is set; `types.ts`
  follows. `fetchUnitXml` (`lib/unitpage.ts`) and `fetchCompUnitXml` (the
  compiled page) were already called for sections only. `section.spec.ts`
  gained "source XML is linked on a section only".
- ADR-0019 gains "XML above a section" and dated notes on its decision 2
  and compiled decision 2; ADR-0001's decision and consequence and ADR-0007
  decision 8's sentence struck through with dated notes; the reader
  contract; README's route tables.

Decision: `format=xml` above a section is a 200 with the JSON body, not a
406 (ADR-0019, "XML above a section", decision 2).

Verified: `make test` 570 passed, 5 deselected; `make test-web` 107; `make
test-e2e` 75 over `make dev`, the axe scan including `/app/us/pl/81/740`
and `/app/us/sComp/74/271`; `npx astro check` 0 errors. On the dev
database: `/us/sComp/74/271?format=xml` 2,308 bytes in 18 ms, byte-equal to
the JSON; `/us/sComp/83/703/tI?format=xml` 4,590 bytes;
`/us/pl/117/328?format=xml` 146,580 bytes in 0.20 s;
`/us/sComp/83/703/tI/ch1./s1?format=xml` and `/us/pl/81/740/s3?format=xml`
start with `<section`. `origin/main` was PR #2's merge commit, with no
file changes; it was merged into the branch so the push fast-forwards.

Live after the deploy of `00f6036` (`/health` reported it 123 s after the
push), over TLS from a workstation: `/us/sComp/74/271?format=xml` 5,022
bytes in 0.30 s (from 20,419,115 and 4.66 s), `application/json`,
byte-equal to the JSON answer with the same `ETag`, `Cache-Control` and
`Vary`; `/us/sComp/83/703/tI?format=xml` 4,590 bytes (from 1,152,624);
`/us/pl/117/328?format=xml` 146,580 bytes in 0.89 s, byte-equal to the
JSON (0.86 s), 2.9 s on the first request after the deploy;
`/us/sComp/78/373?format=xml` 21,302 bytes, the gathered root's JSON;
`/us/sComp/83/703/tI/ch1./s1?format=xml` 1,866 bytes and
`/us/pl/81/740/s3?format=xml` 4,066 bytes, both starting with `<section`.
`/app/us/sComp/83/703/tI/ch1./s1` and `/app/us/pl/81/740/s3` render their
section body with the Source XML link; `/app/us/sComp/74/271`,
`/app/us/pl/117/328` and `/app/us/sComp/78/373` render without one. The
axe spec over `BASE_URL=https://statutes.linkedlegislation.org` passed 16,
`/app/us/pl/81/740` and `/app/us/sComp/74/271` among them.

## 2026-09-10 — a deploy skips a documentation-only change

Asked: why a documentation-only change redeploys; then a gate for it; then
that work lands on a branch as a pull request the user merges. CLAUDE.md
gains "Branches and pull requests". This change is the first on that path,
branch `deploy-docs-gate`.

Found: `deploy.yml` ran on every successful CI run on `main` without
looking at the diff, and both images change on every commit (`COPY . .`
takes `docs/`; `GIT_COMMIT` is a build argument). `/health` reported
`d5d9228`, a `BUILDLOG.md`-only commit, as deployed.

Done: `deploy/deploy-gate.sh <sha> [health-url]` and a `gate` job in
`deploy.yml` ahead of the `deploy` job. Both builds pass the resolved sha as
`GIT_COMMIT` in place of `github.sha`. ADR-0026; the deployment plan (item 5,
section 7), README and CLAUDE.md name the gate.

Decision: ADR-0026.

Verified: `shellcheck deploy/*.sh deploy/edge/*.sh` and `actionlint` clean.
The gate against a `file://` health answer: `00f6036..d5d9228` (1 path) and
`cc57c5e..d5d9228` (5 paths, `docs/adr/` and Markdown at the root) `false`;
`f1d1016..d5d9228` `true` on `frontend/src/components/UnitPage.astro`; the
same sha `false`; a deployed commit newer than the new one, `commit:
unknown`, a sha not in the checkout and a refused connection `true`.
Against the live `/health` (`d5d9228`) for `d5d9228`: `false`. Not yet run
in Actions.

## 2026-09-11 — Contents open, a lone section shown, small caps, the note's source

Asked: remove worktrees that are not in use; start the Contents disclosure
open; show a law's section when the contents are one section (Public Law
104-33); render `smallCaps` headings in small caps and a centered heading on
its own line (Public Law 98-181 § 804); say in the note where the XML came
from.

Found: `statutes-wt-compiled` was clean and detached at `origin/main`, with no
unmerged branch. Its `.env` was the only copy (the main checkout had none) and
was copied to the main checkout before the worktree was removed. The Hub's
`STATUTE-51.xml` has the sha256 of the file GovInfo serves at
`/packages/STATUTE-51/uslm`. `processedBy` is `Digitization Vendor` through
volume 116 and `GPO Locator to USLM Converter` from volume 117 and in the PLAW
files. The § 804 h1 was lower case because the API's `heading` carries no
class; the quoted section's heading was `display: inline`.

Done: `details#contents` opens by default; `onlySection` and the
`#text.section-body--whole` article; `titleClass` for the h1; a block
`.uslm-heading.centered`; `source_sentence` at the end of `enacted_note`.

Decision: ADR-0027.

Verified: `uv run pytest` 573 passed; `vitest` 112 passed (with the new
`toc.test.ts` and `titleClass` cases); `astro check` 0 errors. The reader run
locally against the production API: `/app/us/pl/104/33` opens Contents and
renders section 1; `/app/us/pl/98/181/tI/chI/tVIII/s804` has the h1 heading
in `small-caps` and the quoted heading as a block; `/app/us/pl/118/22` opens
Contents with no `#text`. `section.spec.ts` and `chrome.spec.ts` over that
local reader: 23 passed; the 118-3 test's note assertion needs this API
change deployed, or the dev stack.

## 2026-09-14 — reader pages cached for five minutes, lower-case headings in small caps

Asked: the small-caps h1 of `/app/us/pl/98/181/tI/chI/tVIII/s805` appeared
only after a hard refresh; review the caching policy so a changed stylesheet
reaches a reader on the next page. Set the headings in previous and next and
in the rail in small caps too.

Found: local `main` was 15 commits behind `origin/main` (ADR-0027 was in PR
#4); the branch is cut from `origin/main`. A unit page copied the API's
`Cache-Control`, so the section's HTML was `public, max-age=31536000,
immutable` and kept naming the earlier stylesheet hash. The toc entries the
rail, Contents and neighbours print carry `heading` text only. Across the 17
volume files in `data/statute` and the PLAW zips for congresses 113 to 119,
6,380 of 6,533 lower-case section headings are `smallCaps` and 293 of 65,984
headings with a capital letter are (the table is in ADR-0028). No test
fixture has a lower-case heading.

Done: `lib/cache.ts` keeps `REVALIDATE` and `NO_STORE`; the enacted unit
pages and the compiled pages set `max-age=300` on a 200. `smallCapsClass` in
`lib/toc.ts`; the h1 of a node, a section and a compiled unit, `TocList`,
`RailList`, `Neighbors` and `SearchResult` print the heading in its own span
with that class. `sectionNeighbors` returns `label` and `heading` apart;
`unitLinkText` is gone. The reader contract, ADR-0027's status line and
CLAUDE.md follow.

Decision: ADR-0028.

Verified: `vitest` 115 passed; `astro check` 0 errors; `astro build`. The
reader run locally against the production API: s805 answers
`Cache-Control: public, max-age=300`, the h1, previous, next and the current
rail link carry `smallCaps`, and title VIII's Contents headings do;
`/app/us/sComp/51/647` answers `max-age=300`. `section.spec.ts`,
`chrome.spec.ts` and `stat.spec.ts` over that local reader: 27 passed, 1
failed (the 118-3 note assertion: production serves 118-3 from PLAW, the
fixture database from the volume). `uv run pytest` not run: no Python
changed.

## 2026-09-14 — the favicon

Asked: review the favicon and branding of uscode.linkedlegislation.org and
make the equivalent for this site: a single section sign, in the US Code
site's colours.

Found: the US Code site serves `static/favicon.svg` from its API at the root,
a white "USC" on `#1a4480` with a 6/64 corner radius and `#2670c4` under a
dark colour scheme; the reader links it with `mask-icon` and an apple-touch
icon rendered by `scripts/icons.py`. Its header brand is the text "United
States Code", no image, as this site's "Statutes at Large" is. This site had
no favicon, and FastAPI's stock `/docs` and `/redoc` named
fastapi.tiangolo.com's.

Done: `static/favicon.svg`, the same card and colours with one § in Georgia
Bold (font-size 63, baseline 51: ink 52 units tall, centred). Helvetica Bold
and Times Bold were rendered beside it at 16, 32, 64 and 180 px; Helvetica's §
reads as an S at 16 px, Times' strokes thin out. `main.py` serves
`/favicon.svg` (`max-age=86400`), answers `/favicon.ico` with a 301, and
replaces the stock docs pages with ones naming the favicon (the Swagger and
ReDoc bundles still come from jsdelivr). `Base.astro` links the icon,
`mask-icon` and `/app/icons/apple-touch-icon-180.png`, which
`scripts/icons.py` renders from the SVG. The dev proxy passes `/redoc` and
`/favicon`.

Verified: `uv run pytest` 578 passed (`tests/test_favicon.py` parses the
served SVG as XML, checks the 301, both docs pages, and the PNG's 180 × 180
header); `vitest` 115 passed; `astro check` 0 errors; `astro build` carries
`icons/apple-touch-icon-180.png`. The SVG rendered with cairosvg at 16, 32 and
64 px was looked at. Not seen in a browser tab.

## 2026-10-02 — OpenTelemetry to Grafana Cloud

Asked: review FastAPI's new built-in OpenTelemetry for this site and the US
Code site, plan telemetry with a dashboard behind a GitHub login; plan
approved, carry out the first phase.

Done (ADR-0029): FastAPI 0.141.1 → 0.142.2 with the `opentelemetry` extra
(OpenTelemetry SDK and OTLP/HTTP exporter 1.45.0); `main.py` excludes
`/health`; the api service in `docker-compose.prod.yml` exports as
`statutes-api` when `.env` carries the Grafana Cloud endpoint and header,
traces sampled at 25%. `.env.example` documents the two lines.

Verified: `uv run pytest` 581 passed, three of them `tests/test_telemetry.py`
(the server span carries `/api/v1/us/pl/{identifier}`; `/health` makes no
span). `main:app` against a local OTLP receiver with the compose variables:
POSTs to `/v1/traces` and `/v1/metrics`, the `Authorization` header arriving
as `Basic abc`, `statutes-api` in the resource, and the sampler
`ParentBased{root:TraceIdRatioBased{0.25}}`.

Then: the token is kept in the US Code repository's GitHub secrets. Its deploy
writes them to SSM Parameter Store (`/uscode/otel/*`); `deploy/otel-env.sh`,
run by `deploy-on-box.sh`, copies them into `.env` with the instance role both
sites run under. Checked against a stub `aws`: the two lines replaced, the
rest of `.env` and its mode kept; a failed read leaves `.env` as it was.

## 2026-10-13 — a bare law number; the enacted law whose text is not published

Asked: make `119-111` load the public law as `PL 119-111` does; for a law
that has been enacted and is not on the site (PL 119-120), show a warning
that says why, with a link to its page on Congress.gov.

Done (ADR-0031): `citeparse` reads a bare `{congress}-{number}` as a public
law, tried after every other form. `python -m ingest plaw pending` writes
`pending_laws` (migration `b7e2c4a91f05`) from the Congress.gov API's
`/law/{c}/pub` listing; `/api/v1/cite` answers a miss on such a law with
`pending` and a `message`; the reader shows that sentence as a warning on
`/app/goto` and under the 404 of `/app/us/pl/…`. The weekly update runs
`plaw pending` after `plaw poll`; `make plaw-pending` runs it by hand.

Verified: `uv run pytest` 607 passed after the merge with main, 12 of them `tests/test_plaw_pending.py`;
`vitest` 115 passed; `astro check` 0 errors.
The API on a SQLite copy of the test database and the reader's dev server:
`/app/goto?q=81-740` is a 307 to `/app/us/pl/81/740`; `/app/goto?q=119-120`
and `/app/us/pl/119/120` are 404s with the warning and its link, no axe
violations; `tests/e2e/goto.spec.ts` 5 passed. Not run against
api.congress.gov, which this session could not reach.

## 2026-10-14 — the traffic spike: crawler blocks, a cookie gate, a text budget

Asked: Grafana's spike alerts fired; review the data, rate-limit bots, block
bots that ignore robots.txt.

Found: the spike was this site's, not the US Code site's. `statutes-api` went
from ~0.01 to 2.2–3.7 requests a second at 02:20 UTC, 8,503 responses in three
hours, from the reader rendering one page per section of Pub. L. 117-328 at
about a page a second (ADR-0030 has the routes and counts). `uscode-api` stayed
at ~0.1 a second. Read through Grafana's API with the US Code repository's
`GRAFANA_TOKEN`, from a temporary workflow on that repository's branch, since
this environment cannot reach grafana.net.

Done (ADR-0030): declared crawlers get 403 at the proxy; `/app` asks for a
cookie on the box's hostname; `limit_text` (120, one a second, per caller,
private callers exempt) on the identifier, `/us/stat` and `/laws` routes;
`lb_try_duration 25s` on both upstreams; the deploy validates the Caddyfile
with the proxy's image first and recreates the proxy only when the file
changed.

Verified: `uv run pytest` 583 passed, two new in `tests/test_api.py`.
`caddy validate` (2.10.2) on the Caddyfile. Caddy 2.10.2 running it against
two stub backends: `/app/us/pl/117/328/s1` without the cookie 403 with
`Set-Cookie: stat_h=1`, with it passed through; `/app/healthz` and
`/app/_astro/*` passed through without it; GPTBot on `/api/v1/status` and
Googlebot on `/app` 403; curl on `/health` passed through; a host other than
`GATE_HOST` not gated; a request to a stopped backend restarted three seconds
later answered by the backend after 3.27 s instead of 502. Not run on the box.

## 2026-10-19 — search ranking, Statute Compilations, and canonical U.S. Code short titles

Asked: issue #10. Rank an act above its amending laws when it is searched by
popular name, show its Statute Compilation at the top of the first page, and
link the US Code section that carries its short title, with its history.

Done (ADR-0032): `FIELDS` searches `short_titles^10` and `official_title^4`. In
`ingest/search_sync.py` a law with no short title takes its whole-act
compilation's. `PostgresRepository.list_comps` drops quotes around `q`, ranks
exact matches first and kept one file per prefix. `act_matches` returns the
matched acts with their compilation, law, and US Code section from the Short
Title note or, failing that, a source credit. `/api/v1/search` returns them as
`acts` on the first page; `/app/search` shows them in a summary box above the
results.

Verified: `uv run pytest` 611 passed, new tests in `tests/test_repository.py`,
`tests/test_search_route.py` and `tests/test_search_mapping.py`, an updated
assertion in `tests/test_searchquery.py`. `npm --prefix frontend test` 115
passed; `npm --prefix frontend run build` completed.

## 2026-10-19 — review of PR #20

Asked: review the PR, fix errors and inaccuracies as commits on it.

Found and fixed:
- `act_matches` matched any substring of a title, so `of`, `a` or `act` showed
  five act boxes. It now matches whole words of popular names (not the long
  title), and a query of only common title words and numbers names no act.
- The source-credit fallback took the first section whose credit cites the
  law anywhere, so an amending law was given the amended act's section (Public
  Law 111-344 got 19 U.S.C. 2296). The law now has to be cited before the
  credit's first Stat. page; the Short Title note is read the same way.
- A compilation with no `law_id` was matched to `Law.number == law_number`,
  which misses a chapter prefix and a law known by alias; it now goes through
  `_law_by_congress_number`. The guessed `/us/pl/{c}/{n}` alias for an
  unloaded law is gone: for a chapter prefix it names another law.
- `list_comps` kept one file per prefix, which made `/api/v1/comps?q=` a list
  of acts rather than of files: the Social Security Act's title XVIII file
  could be dropped from `?q=medicare` for another file of the same prefix. It
  lists every file again, ranked.
- `history_ref_label` dropped the division and title (`Public Law 117-328,
  § 101` for div. GG) and printed an inner act's path as
  `§ 101(f)(tVIII)(s405)(d)(14)(A)`. It now writes `div. GG, § 101` and
  `div. A, § 101(f) [title VIII, § 405(d)(14)(A)]`, and upper-cases a page
  label (`64 Stat. A12`).
- `storage/postgres.py` read `USCODE_ORIGIN` from the environment and built
  `/app` URLs; the API builds both now, from `api.alternatives.USCODE_ORIGIN`.
  `ActCompilationRef` and `ActLawRef` duplicated `CompRef` and `LawRef` and are
  gone. `note_topic` carried `sourceCredit`, a context; `context` is a field of
  its own.
- Compiled documents of a matched law did not take the compilation's short
  titles; they do.
- The search route's tests without the fixture database reached for the dev
  Postgres through `get_repository`; `api_client` now answers `act_matches`
  from a fake and puts the session's override back afterwards.
- The card printed `sourceCredit`, listed each Stat. page as a step of its
  own, and said "Updated through Pub. L."; it now reads "Source credit:",
  follows each law with its page, and says "current through Public Law" as the
  other pages do.
- The ADR is rewrapped and records that `reindex-search --if-changed` will not
  rebuild for this change; README documents `acts`.

Verified: `uv run pytest` 633 passed; `astro check` 0 errors; vitest 115
passed; `npm run build` completed. The API over the fixture database with a
cluster answering no hits, and the reader's dev server: `/app/search?q=Atomic
energy act of 1954` and `?q=Sherman Act` show one box each, no axe
violations. Not run against the box's database or cluster.

## 2026-10-19 — QA, accuracy, robustness, and modularity fixes (#11–#18)

Asked: fixes for GitHub issues #11 to #18; then review the PR and fix it as
commits on it.

Done:
- #11: `page_slice` takes the law's first page (`stat_page` passes
  `Law.stat_page_first`); a page no marker names that is not the first page
  gives an empty slice. The slicing is otherwise unchanged. A first version
  started a slip law's first page at the root, which put the cover page
  (`note role="coverPage"`) on 137 Stat. 112; in GovInfo's PLAW XML the page
  marker comes after the cover and before `docNumber`, so the original slice
  already held the docNumber and long title.
- #12: `labels` resolves a batch in at most six queries (100 subsection
  identifiers: 500 before, 5 now), without children, pages or occurrences.
  Its labels match `get_unit`'s for 803 identifiers over the fixture database.
- #13: `roman_to_int` checks numeral syntax and rejects `DIV` and `MIX`,
  which pass it.
- #14: hyphenated public law sections (`§ 204-1`, `sec. 204-1`,
  `section 254b-2`); `§§`, `secs.` and `sections` keep a range's first number.
  `§ 204-206` with a hyphen is section 204-206; with an en dash it is a range.
  Lettered volumes (68A Stat., 70A Stat.) are not parsed; #14 stays open.
- #15: `GET https://api.congress.gov/v3/law/119/pub` answers 200 with `bills`,
  and `/law/119/public` 404, so the path and shape were right. ADR-0031 and the
  fixture README record the check; `cmd_pending` has a test.
- #16: `SEARCH_TIMEOUT` (10 s, opensearch-py's default) and `use_ssl` from the
  scheme of `SEARCH_URL`. Every deployment's `SEARCH_URL` is `https`.
- #17: `params.origins` is the one source in `api/`; `api/alternatives.py`'s
  environment reads and `db/config.py`'s unread origin fields are gone. Search
  result and act-card compilation `url`s are absolute citation URLs.
  `ingest/classifications.py` keeps its own `USCODE_ORIGIN`.
- #18: SQLite enforces foreign keys; every test engine is disposed, and
  `pyproject.toml` makes `ResourceWarning` and pytest's unraisable warning
  errors, so an unclosed connection fails `make test`. `-W
  error::ResourceWarning` alone did not fail on one. The hash handler in
  `Base.astro` ignores a malformed fragment.

Verified: `uv run pytest` 647 passed; vitest 115 passed; `astro check` 0
errors; `npm run build` completed. Old and new page slices compared over the
116 stat pages of the fixture database (identical); `/api/v1/us/stat/137/112`
starts at "Public Law 118–22". Not run against the box's database or cluster.

## 2026-10-19 — historical data analysis of Acts by Congress (1st to 119th)

Asked: issue #19: the laws of every Congress from the 1st to the 119th,
cross-referenced to the US Code site and this one.

Done: `GET /api/v1/congress` and `GET /api/v1/congress/{congress}`
(`api/congress.py`) over `Repository.congresses_overview` and
`congress_detail`; the reader pages `/app/congress` and
`/app/congress/{congress}`; a Congresses link in the header and on the home
page; `/app/congress` in `docs/js-budgets.json` at 3,500 bytes.

## 2026-10-19 — review of PR #22

Asked: review the PR, test its assertions, add the tests it needs, fix it as
commits on it.

Found and fixed:
- `index.astro` used `APP` without importing it, so `/app/` answered 500; the
  Congress heading printed `(2025–$2027)`; a pending law printed
  `Public Law -`. CI now runs `astro check`, which reports the first and
  third.
- Pre-1901 public and private counts (the issue's first requirement) were
  absent: every chapter act counted as `act`. `laws.public_private` keeps the
  source's flag, and the filters and counts use it.
- `meta/congress` is wrong for 450 of volume 26's 2,101 laws and 518 of
  volume 6's 3,145, checked against the downloaded volumes. An act's congress
  is now its approval date's (ADR-0033); migration `e4a1c9d27b63` fixes the
  rows loaded.
- The `citations.to_congress` index was read by no query and is dropped.
- A compilation was matched to a law on number or chapter, so Public Law
  81-740 (chapter 823) took a compilation of 81-823, and Private Law 81-375
  one of Public Law 81-375. Classification rows matched private laws.
  `cited_laws_count` counted a law cited under two aliases twice. All three
  reproduced on the PR's commit and are tests now.
- Pill counts differed from their filters' totals; `cited` included
  classified laws; the table link named the Congress's first session.
- The overview listed only Congresses with laws; it lists the 1st to the
  latest, each with a page.
- Volume links went to page 1, which is not a law's page in volumes 137 and
  139; `url` fields were `/app` paths. The detail page fetched the overview
  for its neighbours.
- The chart drew 8-pixel bars in 6-pixel slots and a label under each of
  119; as an `img` with links it failed axe, and the detail pages failed
  colour contrast.
- The tests asserted lower bounds; they assert the fixture database's counts.

Verified: `uv run pytest` 688 passed, 1 skipped (the Postgres migration test,
which passed against a throwaway `postgres:16`); vitest 119 passed;
`astro check` 0 errors; `npm run build` completed. The API over the fixture
database on SQLite and on Postgres gave the same answers to 11 requests but
for the pending laws, loaded on SQLite only; the reader at `/app/congress` and four Congress pages, axe clean on 21 pages, no
horizontal scroll at 375 pixels. `ingest statute` over the downloaded volume
26 into Postgres: the same counts, 450 congresses dated. Not run against the
box's database.

## 2026-10-20 — a compilation's whole contents, the compilations index, COMPS tables

Asked: show the whole compilation outline on compiled pages, with the current
title open and the landing page's Contents open; a link from the landing page
to an alphabetical, filterable list of compilations; fix the table on
`/app/us/sComp/80/758/tII/s205?through=119-60`.

Found: the compiled view read the unit's own `children` (none on a section,
direct children elsewhere), and no endpoint returned a compilation's units at
every level. The table was GPO's CALS markup in the `comps-dtd` namespace;
`row` and `entry` rendered as `div` inside an HTML `table`.

Done: `GET /api/v1/comps/{c}/{n}/toc`, `GET /api/v1/comps/titles`, the
compiled view's rail, Contents, previous and next from the table of contents,
`/app/comps`, `renderCals` (ADR-0034). The `/app/comps` inline script is
4,641 bytes; its ceiling is 5,000.

Verified: `uv run pytest` 691 passed, 1 skipped; vitest 127 passed; `astro
check` 0 errors. Against the dev servers with COMPS-2989 and COMPS-18181
loaded: `/app/us/sComp/119/24/s2` lists sections 1 and 2 in the rail with
section 1 as previous; `/app/us/sComp/80/758/tII/s205?through=119-60` lists
the six titles with title II open and links carrying `through=119-60`, and
its allotment table renders in two columns with the footnote spanning both;
`/app/comps` filters as typed. Playwright over the dev servers: 81 passed, 7
failed (six search tests, because the dev stack has no search cluster, and
the one-section law test, which expects 118-3 to be volume-derived and fails
on `main` against the dev database too).

## 2026-10-20 — the lettered volumes 68A and 70A (issue #14)

Asked: implement issue #14 if it was not already done.

The issue's second item, hyphenated section numbers in `citeparse`, was
already in place: `_SECTION_NUM` takes `204-1` and `254b-2`, and
`tests/test_citeparse.py` has both. The first item was not.

Done: `68A Stat. 3` and `/us/stat/70A/641` parse to `/us/stat/68A/3` and
`/us/stat/70A/641`; `cite` answers them with a message naming the volume and
its GovInfo page; the stat page route answers 404 with the same sentence;
`cited-by` lists the US Code sections that cite a lettered page; the reader
links such refs to GovInfo's page for the volume (ADR-0035). Neither volume
is in the Hub dataset or in GovInfo's package files, so neither is loaded.

Verified: `make test` 698 passed, 1 skipped; vitest 120 passed. The citation
fixture's four `/us/stat/68A/…` refs now load as parsed rows
(`rows_unparsed` 0); `cited-by` for `/us/stat/68A/483` returns 26 U.S.C.
§§ 4081 and 4083. Not run against the dev or box database.

## 2026-10-20 — the Congress pages: a daily run, and laws in the wrong Congress

Asked: review the statistics and links on `/app/congress`, check for a
periodic update of the current Congress and add one, and fix errors in the
method or the numbers.

The weekly update (ADR-0018) already loaded the 119th Congress's laws, pending
laws and classification tables on Mondays and Thursdays. Added
`update-sources.sh --current`, run daily at 10:17 UTC by the update workflow
(ADR-0036).

Every Congress's laws were read from the live API (94,691 laws). The counts
equal their filters' totals in every Congress. Laws in a volume that does not
print their Congress: 39, in volumes 32, 34, 37, 44, 46, 54, 77, 89 and 123.
Of these, 34 were moved by an OCR approval date or a wrong `meta/congress`,
and the four public and four private laws among them had wrong identifiers;
Public Law 110-78 (2007) had been replaced by 123 Stat. 2085 (Public Law
111-78) under the same identifier. Five are right: volume 77 reprints two
laws of the 87th, volume 89 prints two of the 93rd, and Public Law 91-696
is left as it is. First and last approval dates included `0001-01-01`,
`1110-04-16` and other OCR years.

Done: `volume_congresses` and `congress_in_volume` decide a law's Congress
from its volume; a numbered law's identifier is built with it; a volume load
deletes its laws whose identifier the file no longer yields; the date range
counts only dates within the Congress's term (ADR-0036).

Verified: `make test` 733 passed, 1 skipped. The parser over the Hub's volumes 6, 26, 32,
34, 37 and 44: every law in its volume's Congress, Public Nos. 427–430 of
volume 37 as `/us/pl/62/427`…`430`, and the light pass and the full pass
yielding the same identifiers in all six. Not run against the box: the
reload of volumes 32, 34, 37, 44, 46, 54, 121 and 123 is in ADR-0036.

## 2026-10-20 — the Congress counts, stored at a data version

Asked: `/app/congress` is slow to load; cache its data, with a trigger when
the data changes, and improve the response time.

Measured on the box: `/api/v1/congress` 9.4 s, `/app/congress` 11.1 s,
`/api/v1/congress/81` 1.8 s. Over the dev database the overview's eleven
queries took 10.6 s cold, 6.1 s of it counting citations per Congress and
3.6 s counting sections.

Done (ADR-0037): a `data_version` row that statement triggers on the eight
counted tables move once per transaction; `congress_summaries`, the
per-Congress counts stored at that stamp by `python -m ingest
congress-summaries`, run after the update's loads and after the deploy's
migration; `PostgresRepository.congress_summaries()`, which serves the set
held in memory, else the stored rows, else a live computation; covering
indexes `ix_units_level_law` and `ix_citations_to_law_from`. Migration
`c5d0e7a3f218`.

Verified: `make test` 735 passed, 1 skipped. Over the dev Postgres, after
the migration: the overview 6 ms from the stored rows and 0.4 s computed
live; `congress_detail(81)` 36 ms; `GET /api/v1/congress` 10 ms and
`/app/congress` 18 ms on the dev servers once warm. The trigger bumps once
per transaction and a rollback restores the stamp. Not run against the box.

## 2026-10-22 — where the early volumes' XML comes from

Asked: where the XML for the earliest statutes (`/api/v1/us/stat/1/73?format=xml`)
comes from and how the OCR was done; document the sources on the site and in
the repository.

Found: the repository has never run OCR. The volume files are GovInfo's
`STATUTE-{n}` USLM, mirrored by the Hub dataset `dreamproit/us-statutes-at-large`
(ADR-0027's sha256 check). Volumes 1 to 116 are `processedBy` `Digitization
Vendor`; GovInfo's release notes of June 2025 to March 2026 list the batches,
volumes 1–28 in March 2026. GPO names neither the vendor nor the OCR engine.
The Hub card names `statute-pdf-to-xml` (Docling) for its own PDF conversion,
which this site does not serve.

Done: `docs/sources.md`; the reader's `/app/sources`, linked from the footer
(`sourcesHref`, a budget in `docs/js-budgets.json`, axe and an e2e spec); a
Sources paragraph in the OpenAPI description at `/docs`; README's source
paragraph. No ADR: no decision departs from the design.

## 2026-10-30 — API tokens for known callers

Asked (in the reintroductions-us project): if token-based access to this API
would help that site's design, plan it and open a PR here.

Done (ADR-0038): `Authorization: Bearer <token>` checked against
`STATUTES_API_TOKENS` (named SHA-256 digests with a `scale`) in `params.py`.
A token holder's per-caller budgets key on `token:<name>` and are multiplied
by the scale; an unknown bearer token is a 401. `scripts/api_token.py` makes a
token and prints its entry; `docker-compose.prod.yml` passes the setting to
the api service.

Verified: `make test` (`tests/test_api_tokens.py`, six tests: the scaled
bucket, one bucket per token across addresses, the 401 directly and on
`/api/v1/us/pl/81/740`, another scheme ignored, the setting's validation).
Not run against the box; the setting is unset there until a token is issued.

## 2026-10-30 — how to generate, store and use an API token

Asked: document how to generate, store and use the ADR-0038 tokens.

Done: `docs/api-tokens.md`: `scripts/api_token.py` (standard library only, so
`python3` from any checkout), the per-caller budgets before scaling, the
`STATUTES_API_TOKENS` line in the box's `.env` in single quotes, `docker
compose … up -d --no-deps --force-recreate --wait api` to apply it, the
caller's side, the responses, rotation and revocation. Linked from the README
and the CLAUDE.md command list; `.env.example` shows the quoted form.

Verified: `docker compose config` over a `.env` holding the single-quoted JSON
passes the value through unchanged, and `pydantic_settings` reads the line as
the same string. Not run against the box.


## 2026-10-30 — reintro.linkedlegislation.org on the edge

Asked (in the reintroductions-us project): deploy that site on the box.

Done: a third site block in `deploy/edge/Caddyfile`,
`{$REINTRO_SITE_ADDRESS:reintro.linkedlegislation.org}` → `reintro-proxy:8000`,
with the same `header_up` lines and a 120 s `response_header_timeout` (a PDF
rendered on request takes up to about 20 s of CPU). `REINTRO_SITE_ADDRESS` in
`deploy/edge/docker-compose.yml`. `deploy/edge/README.md` names the three
sites and the recreate a Caddyfile change needs.

Verified: `caddy validate` with the production defaults and with rehearsal
addresses. The rehearsal (`up.sh` on :8020 against reintroductions-us's
`docker-compose.prod.yml`): `/healthz` and `/robots.txt` 200, a PDF 200 in
2.3 s and 0.006 s from its cache, a forged `X-Forwarded-For` replaced by the
edge's peer at the inner proxy, and `statutes.localhost` 502 with its stack
down. Not run on the box.


## 2026-10-31 — Author credit in the footer and on /app/about

Asked: say in the footer and on an About page that the site was made as a
proof of concept by Ari Hershowitz, linking https://aih.github.io, and point
to https://statutes.linkedlegislation.org.

Done: `frontend/src/pages/about.astro` at `/app/about` (what the site serves,
the credit, the API and its docs, the US Code site, the repository).
`SiteFooter.astro` links it (`aboutHref`) and carries the credit line;
`SITE_URL` in `lib/url.ts`. Budget for `/app/about` in `docs/js-budgets.json`,
`js-bytes.json` regenerated, the page added to the axe list, and
`tests/e2e/about.spec.ts`.

Verified: `npm test` 129 passed, `astro check` 0 errors, `astro build`
complete; the built server answers `/app/about` 200 with both links and the
footer's. 


## 2026-11-03 — Latest laws and the last check on the front page

Asked: note on the site's page which laws are the latest loaded and when the
official sources were last checked.

Found: every source run already writes a `source_checks` row (`fetch-statute`,
`statute`, `plaw load`/`plaw poll`, `comps poll`), and `/status` already
served the last one per collection. Nothing new is recorded.

Done: `Repository.latest_law(kind)`, the `pl` or `pvtl` row with the highest
(congress, number). `/status` adds `latest` (`public`, `private`, `volume`,
the highest volume from a `STATUTE` file) and `last_checked`, the newest
successful check among `checks`. The front page's new "Latest laws" section
prints both laws linked, with title, enactment date and citation, the volume,
the last check, and the last check of each source (GovInfo public-law bulk
data, the volume files on the Hub mirror, GovInfo Statute Compilations), or
"the check failed". `checkedTime` in `lib/url.ts`. The About page links the
section. `tests/e2e/home.spec.ts`. No ADR: no decision departs from the design.

`test_congress.py`'s stale-identifier test now disposes its engine: its
SQLite connection, closed at a later garbage collection, failed whichever test
was running then under `error::ResourceWarning`, which is why `main`'s CI has
been red since #31.

Verified: `pytest` 741 passed, three runs in a row; `npm test` 130
passed; `astro check` 0 errors. The reader on the dev server against the
test database's `/status` prints Public Law 119-1, Private Law 111-2 and
volume 137; `home.spec.ts` passes against it.

## 2026-11-07 — the search box's format list label

The front page's label above the list of query forms reads "Accepted query
formats" (was "Forms the box reads:"). `frontend/src/pages/index.astro`.

## 2026-11-07 — plainer wording across the site

Asked: rewrite site text with object-first relative clauses ("Forms the box
reads:", "the text it prints") and other stilted phrasing in plain English.

Done: the reader's front page, About, Sources, Statute Compilations, search,
search syntax, Congress pages, section and Stat. page notices, the footer and
the shortcuts dialog; the API sentences the reader prints verbatim in
`params.py` (`served_note`, `amended_sentence`, `cited_by_note`,
`congresses_note`, `congress_note`, `cite_note`, `cite_pending`,
`cite_chapter_not_on_page`) and the `cited-by` 422 detail. Tests that quote
those sentences follow them. The plans and ADRs that quote the old sentences
are left as written.

Verified: `pytest` 741 passed; `vitest` 131 passed; `astro check` 0 errors.
Playwright against the API on a SQLite copy of the test database and the dev
reader: 83 passed, 12 failed; the failures are the search specs (no
OpenSearch), laws absent from the fixtures (118-5, 118-35's amendment), and
the footer locator matching two paragraphs, none of them on a changed string.

## 2026-11-09 — landing pages open to Google and Bing (ADR-0039)

Asked: a sitemap and robots.txt so the site can be submitted to Google Search
Console, with only the landing pages opened.

Done: `robots.txt` gains a Googlebot/Bingbot group allowing the home page,
About, Sources, the Congress index and the compilations index; `/sitemap.xml`
lists them; `(search_engine_landing)` exempts Google's and Bing's published
crawler ranges from the crawler 403 and the cookie gate on those paths.
`deploy/searchbot-ranges.sh` writes the ranges on the box at each deploy.

Verified: `uv run pytest tests/test_search_engines.py` (10 passed). The
Caddyfile under Caddy 2.10.2 with `127.0.0.1/32` as the ranges file: a
Googlebot User-Agent from that address reached the upstream on `/`, `/app/`,
`/app/about`, `/app/sources`, `/app/congress`, `/app/comps` and
`/app/_astro/*`, and got 403 on `/app/?q=x`, `/app/us/pl/81/740/s3`,
`/app/congress/118` and `/api/v1/status`; with no ranges file all were 403.

## 2026-11-09 — a 404 page for the whole site (ADR-0040)

Asked: improve the 404 page, following the one in reintroductions-us.

Done: `frontend/src/pages/404.astro` with `lib/notfound.ts` and
`NotFoundHelp.astro`: the path, near-miss links (an identifier missing `/us`
or with the kind in another case, a law number in the path, reader pages
spelled within 0.75), the citation box and the site's pages; a 301 for a
reader page in another letter case. `/app/congress/{n}` with an invalid
number rewrites to it. `ErrorPage` on an API 404 adds the citation box, the
pages and the law's Congress page. FastAPI sends a browser's 404 outside
`/api/` and `/app` to the same path under `/app`. `/app/404` gets a JS
budget of 3,500 bytes (measured 3,153: `Base`'s two inline scripts).

Verified: `uv run pytest` 754 passed; `vitest` 142 passed; `astro check` 0
errors. Playwright against uvicorn on a SQLite copy of the test database and
the dev reader: `notfound.spec.ts` 7 passed, the axe pass over `/app/abuot`
and `/app/congress/abc` clean; the 5 failures in `chrome.spec.ts` and
`section.spec.ts` also fail on `main` against the same database.

## 2026-11-10 — the edge serves codification.linkedlegislation.org

Asked (from the codification-bills project): deploy the Codification Bill
Reader on the box at codification.linkedlegislation.org.

Done: a fourth site block in `deploy/edge/Caddyfile`, address from
`CODIFICATION_SITE_ADDRESS`, dialling `codification-proxy:8000`; the compose
file and `deploy/edge/README.md` name it. The container behind it is
aih/codification-bills `deploy/deploy-on-box.sh`'s `codification-reader`.

Verified: the block is the reintro block's shape with another name and
upstream. Not run against a Caddy here. On the box, the README's
`caddy validate` and `--force-recreate` commands apply the change; until the
reader container runs and the A record resolves, the new block answers 502
or has no certificate and the other three sites are unaffected.

## 2026-11-11 — a committed token for the codification drafting tools (ADR-0041)

Asked (in the codification-bills project): if the server can handle it, raise
the statutes API's limits for internal use, to speed up the drafting tools'
retrieval of enacted sections and Statute Compilations.

Done: `params.load_api_tokens` reads `api-tokens.json` beside
`STATUTES_API_TOKENS`; an entry in the setting replaces a committed entry of
the same name. `api-tokens.json` carries `codification-bills` at scale 10.
The token is held in the project's shared files, outside every repository.

Measured from outside before the change: 60 requests to
`/api/v1/us/pl/81/{600..659}/s2`, 10 at a time, mean 0.33 s to first byte,
slowest 0.95 s, 53 answered 200 and 7 404, none 429 or 5xx.

Verified: `uv run pytest tests/test_api_tokens.py` (10 passed); `uv run
pytest` 755 passed. Not run against the box; the token answers 401 there
until the deploy.


## 2026-11-24 — Cloudflare in front of both readers (ADR-0042)

Tool: Claude Code. Asked: the US Code site's recurring traffic-spike alerts,
whether they matter, and what to do; then the same for this site.

Found, in the US Code site's edge log in Grafana: a crawler with browser
User-Agents on residential addresses that passes the cookie gate (the gate
page is its next referer), 234,532 reader pages served on 2026-11-23 against
103,189 a week earlier, reader 5xx at 3,783 a day, and a site-down alarm
07:05–07:59 UTC on 2026-11-24 during a burst of 27,180 requests in ten
minutes.

Decided: ADR-0042. Cloudflare proxies the two readers' hostnames with a
managed challenge on `/app`. The edge trusts Cloudflare's ranges for
`CF-Connecting-IP`, and `EDGE_CLOUDFLARE_ONLY` turns away peers outside them.
`deploy/edge/README.md` has the Cloudflare and box steps.

Verified: `caddy validate` on `deploy/edge/Caddyfile` (2.10.2). A local run
with a responder behind it: a loopback peer sending `CF-Connecting-IP` and
`X-Forwarded-For` is forwarded as itself; a variant counting loopback as
Cloudflare forwards the `CF-Connecting-IP` value; with the lock list set and
loopback outside it, the two named hosts answer 403 and `reintro` is served;
with the lock unset nothing is refused.


## 2026-12-01 — laws bulk data lacks: the PLAW package or the enrolled bill (ADR-0043)

Tool: Claude (Cowork). Asked: the home page shows Public Law 119-142 as the
latest law while later laws exist, 119-149 among them; note when their XML or
text is not available, and get each new law in whatever form it is.

Found, read through a fetch tool (this environment's egress refuses GovInfo,
Congress.gov and the site; the fetch tool reached GovInfo only): the PLAW
bulk-data listing for the 119th Congress ends at `PLAW-119publ142.xml`
(18-Nov-2026), with the zip at 24-Nov-2026. GovInfo had Public Law 119-143
(the Common Cents Act, H.R. 10167, approved November 20, 2026) as a package:
its USLM at `/content/pkg/PLAW-119publ143/uslm/…` (`processedDate`
2026-12-01) and its PDF. For 119-149 the package URLs answered GovInfo's
"Page Not Found" page with status 200. The enrolled bill of 119-143 is on
GovInfo in USLM (root `bill`, identifiers `/us/bill/119/hr/10167/…`), in bill
DTD XML and as HTML; neither names the law number. Congress.gov and the
site's `/api/v1/status` refused the fetch tool, so the list of laws 119-144 to
119-149 was not seen.

Done (ADR-0043): `plaw pending` looks on GovInfo for each enacted public law
not loaded (`ingest/plaw_text.py`): the PLAW package's USLM, else the enrolled
bill's USLM with GPO's identifiers moved from the bill to the law and
`source_collection` `BILLS`, else the PDF and HTML forms, written to
`pending_laws.forms` (migration `f2b8d61c4e07`). A PLAW or volume load
replaces a `BILLS` copy and reports `replaced_bill`. `/status` adds
`latest.pending`; the home page lists those laws under the latest public law
with their Congress.gov and GovInfo links; the pending warning and the
Congress page link the forms; a law from its enrolled bill says so in its
note. Fixture: GPO's enrolled H.R. 2157 of the 116th Congress in USLM, from
`usgpo/uslm`.

Verified: `uv run pytest` 777 passed, 15 of them in `tests/test_plaw_text.py`;
`astro check` 0 errors; vitest 142 passed; `npm run build` completed. The API
over the fixture database with H.R. 2157's bill renamed to H.R. 10167 and
loaded as 119-143, two placeholder pending laws, and the reader's dev server:
`/app/` lists the latest law as from the enrolled bill and the two pending
laws with their forms, `/app/us/pl/119/143` serves the law with the enrolled
bill's source sentence, `/app/us/pl/119/149` is the 404 with the warning;
axe found only `landmark-unique` on the site header's search form, which this change does not touch. Not
run against GovInfo's live files or on the box: the box picks this up on the
next daily `--current` run after the deploy, which also runs the migration.

## 2026-12-02 — the landing page's laws without text, collapsed

Asked: put the landing page's list of enacted laws whose text is not loaded in
a collapsible element so it takes less space.

Done: in `frontend/src/pages/index.astro` the list under "Enacted since, text
not loaded" sits in a `<details class="pending-laws">`, closed by default, whose
summary is the count (`12 laws`). The summary is styled as a link in
`site.scss`.

Verified: `npx astro check` (0 errors), `npm test` (142 passed), `npm run build`.

## 2026-12-04 — the 1991 Civil Rights Act's long title, and OCR errors (ADR-0044)

Asked: find why the site shows the Civil Rights Act of 1991 with the wrong
long title, correct it, and write instructions for a review of long titles and
OCR errors across the volumes.

Found: GPO's `STATUTE-105` USLM gives Public Laws 102-166 and 102-167 each
other's long titles, in `officialTitle` and `dc:title` alike; the page images
(`STATUTE-105-Pg1071.pdf`, `Pg1101.pdf`) print them the other way round. The
loader copied the file. "Wards Cove Packing Co. v. Atono" in section 2 of the
same law is in GPO's vendor USLM; GovInfo's PDF text layer reads "Atonio".

Done:

- `ingest/corrections/long_titles.json` and `ingest/corrections/__init__.py`:
  corrected long titles per law and package, applied by `_parse_law` while the
  source still says `source_says`, with `provenance.text`
  `gpo-uslm+corrected-title`, a load warning, and a sentence in the note.
  A stale entry is reported, not applied.
- `scripts/audit_long_titles.py` and `.github/workflows/audit-long-titles.yml`:
  each law's title against `dc:title`, its neighbours and its bill references.
- `docs/review/long-titles-and-ocr.md`: the review procedure for titles
  (against the page images) and OCR (four detection methods, a plan for a
  served correction layer).

Verified: `uv run pytest` 782 passed, 5 of them in `tests/test_corrections.py`.
The audit workflow over volumes 65 to 137 (run 47265922844): 1,275
`bill-congress`, three `several-long-titles` (omnibus appropriations Acts,
correct), one `no-long-title` (106-292), volume 92 unparseable (line 377), and
nothing on 102-166 or 102-167. Not done here: loading volume 105 again, which
the correction needs before it reaches the site.

## 2026-12-09 — a long title from the original bill (ADR-0045)

Asked: the long title shown for Public Law 119-155 looked wrong. After the
finding below, asked to build an analysis for it and a note on the law page,
for this law and future ones.

Found: the title is GovInfo's own. `BILLS-119hr2347enr` (XML and HTML) has
the `official-title` "To amend the Internal Revenue Code of 1986 to exclude
from gross income any damages, …", and H.R. 2347 as introduced
(`BILLS-119hr2347ih`, March 25, 2025) has the same title over 447 words. The
enacted text is divisions A and B of permitting law and, as division C, the
introduced bill's text. The title was never amended. GovInfo has no
`PLAW-119publ155` package yet.

Done:

- `ingest/title_origin.py`, `python -m ingest title-origins`: the bill, its
  first version on GovInfo, the two titles, eight-word shingle shares, and
  `located_in`; one row per law in `law_title_origins` (migration
  `a9c3e5f1d204`).
- `LawRef.title_origin`, `law.long_title_origin` on unit answers with the
  sentence from `params.title_origin_sentence`; the reader prints it under
  the long title (`.title-origin`).
- `deploy/update-sources.sh` runs it after `plaw pending` in the daily and
  weekly runs; `make title-origins`.
- `tests/fixtures/bills/BILLS-119hr2347ih.xml`, verbatim from GovInfo.

Verified: 12 laws measured in a browser against GovInfo's bill XML (the table
in ADR-0045): the CARES Act, the PACT Act and 119-155 under 0.004, bills
enacted much as introduced from 0.77 to 1.0, the IRA at 0.24. `uv run pytest`
and `npx vitest run` green, `npx astro check` clean. Not run against GovInfo
from this session (the session's network does not reach it) or on the box;
the box runs the migration on deploy and reads 119-155 on the next daily
`--current` run.

## 2026-12-19 — Public Law 99-499 is missing (ADR-0036 addendum)

Asked: why the site has no Public Law 99-499 (the Superfund Amendments and
Reauthorization Act of 1986); how much a scan of every volume would take;
an explanation of the source error to share with GovInfo.

Found: `STATUTE-100.xml` gives Public Laws 99-499 and 99-500 a
`meta/congress` of `100`. The volume's load before ADR-0036 stored them as
`/us/pl/100/499` and `/us/pl/100/500`, and volume 102's laws of those
numbers replaced them; the file has not changed since, so `--changed-only`
has not reloaded it. The current loader gives them `/us/pl/99/499` and
`/us/pl/99/500` (`iter_claims` over the Hub's file). Public Law 99-366 is
not in the file.

A scan of the 137 volume files from the Hub (2.44 GB, `meta/congress`
against the Congress in `citableAs`) found four of 22,194 numbered laws
that disagree; one, Public Law 101-61 (103 Stat. 160), has no
`meta/congress` and was skipped as an unidentified law.

Done: a numbered law with no `meta/congress` takes its Congress from
`congress_in_volume` (`ingest/statute.py`); a test with 103 Stat. 160's
`meta` and preface; ADR-0036's addendum with the table and the reload.

Verified: `make test` 794 passed, 1 skipped. `iter_claims` over
`STATUTE-103.xml` yields `/us/pl/101/61`. Not run against the box: the
reload of volumes 100 and 103 is in ADR-0036's addendum.

## 2026-12-23 — an API token for the US Code site's source-layer collector

Asked: nothing on this site. The US Code site's source layers for Title 42
are built from this site's `/us/pl`, `/us/act` and `/us/stat` answers, 94 of
every 100 requests the collector makes, and the `text` budget holds it to
one a second: 3,871 sections left to build at about 18 requests a section.

Done: `api-tokens.json` has `uscode-layers` at scale 10 (ADR-0041), which
makes the `text` budget 1,200 a burst and 10 a second for that caller;
`docs/api-tokens.md` lists it. The token is held by the session that builds
the layers and is in no file of either repository. The collector sends it
from `LAYERS_API_TOKENS` (uscode-redesign, `provenance/http.py`).

Verified: `uv run pytest tests/test_api_tokens.py`: 10 passed. Not checked:
the deployed site, which reads the entry at the deploy that carries this
commit.

## 2026-12-23 — a second API token for the source-layer collector

Asked: nothing on this site. Ari asked the US Code project for source layers
of Titles 16, 33, 43, 54 and 25, about 8,500 sections, built in a new
session. The token of the entry above is held by the session that built
Title 42 and is in no file, so the new session has none.

Done: `api-tokens.json` has `uscode-layers-2` at scale 10 (ADR-0041), the
same budgets as `uscode-layers`, which stays; `docs/api-tokens.md` lists it.
The token is held by the session that builds the layers and is in no file of
either repository.

Verified: `uv run pytest tests/test_api_tokens.py`: 10 passed. Not checked: the deployed
site, which reads the entry at the deploy that carries this commit.

## 2026-12-23 — the second collector token at scale 50

Asked: Ari, of the build of source layers for Titles 16, 33, 43, 54 and 25:
"Can I further remove throttling for internal projects like this one?", and
"Yes" to two changes: the collector sends several requests at once, starting
with 4, and this project's multiplier goes from 10 to 50.

Done: `api-tokens.json` has `uscode-layers-2` at scale 50 (ADR-0041): `text`
6,000 in a burst and 50 a second, where scale 10 gives 1,200 and 10.
`docs/api-tokens.md` lists it. `uscode-layers` stays at 10. The collector's
change is in uscode-redesign.

Verified: `uv run pytest tests/test_api_tokens.py`: 10 passed. Not checked:
the deployed site, which reads the entry at the deploy that carries this
commit.

## 2026-12-30 — a third API token for the source-layer collector

Asked: nothing on this site. Ari asked the US Code project for source layers
of Titles 23, 46 and 49, 2,464 sections, built in a new session. The tokens
of the two entries above are held by the sessions that made them and are in
no file, so the new session has none. The first section it collected, 23
U.S.C. 101, took 157 requests to this site and 2 minutes 47 seconds at one a
second.

Done: `api-tokens.json` has `uscode-layers-3` at scale 50 (ADR-0041), the
budgets of `uscode-layers-2`, which stays; `docs/api-tokens.md` lists it.
The token is held by the session that builds the layers and is in no file of
either repository.

Verified: `uv run pytest tests/test_api_tokens.py`: 10 passed. Not checked: the deployed
site, which reads the entry at the deploy that carries this commit.
