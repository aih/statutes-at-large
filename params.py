"""The HTTP-shaped helpers the API and the citation URL share.

`served_note`, `not_found`, and `cache_control` are the three sentences and the
one header every response owes the caller (the US Code site's `params.py`
conventions, ADR-0018 there). Nothing here touches a database session:
`storage.get_repository` is the dependency.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import ipaddress
import json
import re
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Callable, Literal

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic_settings import BaseSettings, SettingsConfigDict

from storage import (
    CompUnitResult,
    CongressDetail,
    CongressesOverview,
    Repository,
    UnitResult,
    get_repository,
    long_date,
)

Format = Literal["json", "xml", "html"]
View = Literal["enacted", "compiled"]

RepositoryDep = Annotated[Repository, Depends(get_repository)]


class Origins(BaseSettings):
    """The public origins used in absolute URLs."""

    site_origin: str = "https://statutes.linkedlegislation.org"
    uscode_origin: str = "https://uscode.linkedlegislation.org"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


origins = Origins()


def normalize_identifier(path: str) -> str:
    """URL path → identifier. Both `/us/pl/81/443` and `us/pl/81/443`."""
    cleaned = path.strip().strip("/")
    return f"/{cleaned}" if cleaned else "/"


# ------------------------------------------------------------------ the notes
#
# Every answer says what it is and how current it is (design section 4). The
# sentences are built here so the API and, later, the reader say them in the
# same words.


def served_note(result: UnitResult | CompUnitResult) -> str | None:
    """Say when the answer is not literally what was asked for.

    Rule 2 (a stored prefix answered), rule 3 (the section was found by number
    under a different hierarchy), and rule 4 (a law addressed by its other
    identifier) each get a sentence. `None` for an exact answer.
    """
    requested = result.requested_identifier
    served = result.served_identifier
    if result.resolution == "exact":
        return None
    if result.resolution == "alias":
        return f"{requested} is another identifier for {served}, shown here."
    if result.resolution == "section_number":
        return (
            f"There is nothing at {requested}. Section {result.num} of this law "
            f"is at {served}, shown here."
        )
    if result.resolution == "prefix":
        missing = ""
        if result.provision is not None and not result.provision.found:
            missing = f" {result.provision.identifier} is not in its text."
        return (
            f"There is nothing at {requested}, so this shows {served}, the closest "
            f"level above it.{missing}"
        )
    return None


def not_found(path: str, *, view: str = "enacted", searched: str | None = None) -> str:
    """404s say what was searched. `searched` names the collection or version."""
    where = searched or {"enacted": "the loaded Statutes at Large volumes", "compiled": "the loaded Statute Compilations"}.get(view, view)
    return f"nothing at {path} in {where}"


def enacted_note(result: UnitResult, *, compiled_link: str | None, codified: list[str], amended_sentence: str) -> str:
    """The as-enacted note (design section 4), one sentence per fact."""
    law = result.law
    date = long_date(law.enacted) if law.enacted else "an unrecorded date"
    citation = f" ({law.citation})" if law.citation else ""
    what = law.label if result.level == "law" else f"{result.unit_label} of {law.label}"
    first = f"This is {what} as enacted on {date}{citation}. It is not updated."
    checks: list[str] = []
    if compiled_link:
        checks.append(f"the compiled text at {compiled_link}")
    if codified:
        checks.append("the US Code section(s) classified from it at " + ", ".join(codified))
    checks.append(f"the classification tables at uscode.house.gov for laws after {date}")
    return (
        f"{first} {amended_sentence} To check for later amendments: " + "; ".join(checks) + ". "
        + source_sentence(law)
    )


LAST_DIGITIZED_VOLUME = 116
"""The last volume whose USLM is marked `processedBy` `Digitization Vendor`.
From volume 117, and in every PLAW file, it is `GPO Locator to USLM Converter`."""

IDENTIFIER_CLAUSES = {
    "rules-1.0": "the identifiers below the law are assigned here by rule (rules-1.0)",
    "gpo-uslm": "the identifiers are GPO's",
    "gpo-uslm+rules-1.0": "the identifiers are GPO's, and those GPO left out are assigned here by rule (rules-1.0)",
}


BILL_IDENTIFIER_CLAUSES = {
    "gpo-uslm": "the identifiers are GPO's for the bill, moved here to the law",
    "gpo-uslm+rules-1.0": (
        "the identifiers are GPO's for the bill, moved here to the law, and those GPO left out are "
        "assigned here by rule (rules-1.0)"
    ),
}


CORRECTED_TITLE_PROVENANCE = "gpo-uslm+corrected-title"
"""`provenance.text` of a law whose long title comes from `ingest/corrections` (ADR-0044)."""


def source_sentence(law) -> str:
    """Where the text came from: the GovInfo package, who converted it to
    USLM, and who wrote the identifiers (`provenance_identifiers`). A law
    served from its enrolled bill (`BILLS`, ADR-0043) says so, and that it
    has no Statutes at Large page yet."""
    if law.source_collection == "BILLS":
        identifiers = BILL_IDENTIFIER_CLAUSES.get(law.provenance_identifiers)
        tail = f"; {identifiers}" if identifiers else ""
        return (
            f"The text is the enrolled bill, GovInfo package {law.source_package}, converted to USLM by GPO. "
            f"GPO has not published the public law yet, so it has no Statutes at Large citation or page{tail}."
        )
    if law.source_collection == "STATUTE" and law.stat_volume <= LAST_DIGITIZED_VOLUME:
        made = "converted to USLM from the scanned volume by GPO's digitization vendor"
    else:
        made = "converted to USLM by GPO from its typesetting (locator) files"
    identifiers = IDENTIFIER_CLAUSES.get(law.provenance_identifiers)
    tail = f"; {identifiers}" if identifiers else ""
    sentence = f"The text is from GovInfo package {law.source_package}, {made}{tail}."
    if getattr(law, "provenance_text", None) == CORRECTED_TITLE_PROVENANCE:
        sentence += (
            " The long title is the one printed on the Statutes at Large page; "
            "GPO's file carries a different title for this law."
        )
    return sentence


BILL_LABELS = {
    "hr": "H.R.",
    "s": "S.",
    "hjres": "H.J.Res.",
    "sjres": "S.J.Res.",
    "hconres": "H.Con.Res.",
    "sconres": "S.Con.Res.",
}
"""GPO's bill types as the Congressional Record prints them."""

BILL_VERSION_LABELS = {
    "ih": "as introduced",
    "is": "as introduced",
    "rh": "as reported",
    "rs": "as reported",
    "pcs": "as placed on the calendar",
    "pch": "as placed on the calendar",
}


def bill_label(identifier: str) -> str:
    """`/us/bill/119/hr/2347` → `H.R. 2347`."""
    parts = identifier.strip("/").split("/")
    if len(parts) < 5:
        return identifier
    kind, number = parts[3], parts[4]
    return f"{BILL_LABELS.get(kind, kind.upper())} {number}"


def share_label(share: float) -> str:
    """`0.0038` → `0.4%`; under 0.1% → `less than 0.1%`."""
    percent = share * 100
    if percent < 0.1:
        return "less than 0.1%"
    if percent < 10:
        return f"{percent:.1f}%"
    return f"{percent:.0f}%"


def title_origin_sentence(origin) -> str:
    """The note under a long title from the original bill (ADR-0045)."""
    version = BILL_VERSION_LABELS.get(origin.version, "as first printed")
    where = ""
    if origin.located_in:
        names = [f"{u.level} {u.num}" if u.num else u.level for u in origin.located_in]
        where = ", in " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])
    return (
        f"The long title is from the original bill. {bill_label(origin.bill)} {version} "
        f"({origin.package}) has the same long title; its text is {share_label(origin.original_share)} "
        f"of the enacted text{where}."
    )


INDEXES = "the US Code's source credits, the classification tables, and the Statute Compilations"
"""What `currency.amended` is decided from (design section 4)."""


def _unit_noun(result: UnitResult) -> str:
    return "law" if result.level == "law" else ("section" if result.level == "section" else result.level)


def amended_sentence(
    result: UnitResult,
    status: str,
    *,
    latest_label: str | None = None,
    latest_date: datetime.date | None = None,
) -> str:
    """The "{amended sentence}" of the as-enacted note (design section 4), one
    per `currency.amended.status`, worded for the level served.

    `known_amended` names the newest law the evidence recorded, with its date
    when known; `no_record` says the indexes hold nothing and that amendment
    may still have occurred; `unknown` says nothing is recorded.
    """
    noun = _unit_noun(result)
    if status == "known_amended":
        if latest_label:
            when = f" ({long_date(latest_date)})" if latest_date else ""
            return f"This {noun} has been amended since; the most recent law recorded is {latest_label}{when}."
        return f"This {noun} has been amended since."
    if status == "no_record":
        return (
            f"The indexes here ({INDEXES}) record no later amendment of this {noun}, "
            "but it may still have been amended."
        )
    return f"This site has no record of whether this {noun} has been amended since."


def amended_unknown_sentence(result: UnitResult) -> str:
    """`amended_sentence(result, "unknown")`, kept for the callers that predate
    the evidence rules."""
    return amended_sentence(result, "unknown")


def cited_by_note(*, what: str, total: int, release_labels: Sequence[str]) -> str:
    """The `cited-by` answer's note: what was counted and from which release
    points of the US Code (design section 5)."""
    labels = ", ".join(release_labels) if release_labels else "no release point loaded"
    count = "No section" if total == 0 else ("1 section" if total == 1 else f"{total} sections")
    verb = "cites" if total <= 1 else "cite"
    return (
        f"{count} of the United States Code {verb} {what} in source credits, notes, or text "
        f"(release points {labels}). A citation in a source credit means the law enacted or amended "
        "the section; a citation in a note or the text is a reference."
    )


def search_note(view: str) -> str:
    """What a search read, one sentence (plan section E3): the laws as
    enacted, a compilation's current text, or both without collapsing."""
    if view == "compiled":
        return "Results are the sections and headings of the Statute Compilations' current text."
    if view == "all":
        return (
            "Results are the sections and headings of the laws as enacted and as compiled; "
            "a section can appear twice."
        )
    return "Results are the sections and headings of the laws as enacted."


SEARCH_UNAVAILABLE = "search is unavailable; try again shortly"
"""The 503 detail when the cluster cannot be reached. The exception itself
goes to the log, not to the caller: an opensearch-py error stringifies to the
cluster's internal hostname and port."""


def compiled_note(result: CompUnitResult, *, enacted_link: str | None, codified: list[str]) -> str:
    """The compiled note (design section 4)."""
    comp = result.comp
    version = result.version
    title = comp.short_title or comp.display_title or comp.identifier_prefix
    through = version.current_through_pl or "an unrecorded law"
    date = long_date(version.current_through_date) if version.current_through_date else "an unrecorded date"
    what = title if result.level == "compilation" else f"{result.unit_label} of {title}"
    official = (
        "Compilations are not an official version; the official text is in the Statutes at "
        "Large and the United States Code (1 U.S.C. 112, 204)."
    )
    if result.is_gathered:
        # An act served title by title with no whole-act file (ADR-0007,
        # decision 8): the files have their own currency, so no one law is
        # named here.
        sentences = [
            f"This is {what} as compiled by the House Office of the Legislative Counsel, "
            f"served title by title in {_files(result)}; each title says which public law it is current through.",
            official,
            f"Laws enacted after a title's date are not reflected; check the classification tables for {title}.",
        ]
    else:
        sentences = [
            f"This is {what} as compiled by the House Office of the "
            f"Legislative Counsel, incorporating amendments through Public Law {through} ({date}).",
            official,
        ]
        check = f"Laws enacted after {date} are not reflected; check the classification tables for {title}"
        if codified:
            check += " and the US Code section(s) " + ", ".join(codified)
        sentences.append(check + ".")
    if enacted_link:
        sentences.append(f"The enacted text is at {enacted_link}.")
    return " ".join(sentences)


def _files(result: CompUnitResult) -> str:
    count = len(result.files)
    return f"{count} file" if count == 1 else f"{count} files"


def congresses_note(overview: CongressesOverview) -> str:
    """The overview note: what the counts are of."""
    return (
        f"This site has {overview.total_laws:,} laws from {overview.total_congresses} Congresses. "
        "All counts are of the laws on this site."
    )


def congress_note(detail: CongressDetail) -> str:
    """One Congress's note: its years, its loaded laws, and its pending ones."""
    summary = detail.summary
    note = (
        f"The {summary.ordinal} Congress sat from {summary.start_year} to {summary.end_year}; "
        f"{summary.total_laws:,} of its laws are loaded."
    )
    if summary.pending_laws_count:
        more = summary.pending_laws_count
        note += f" {more} more {'has' if more == 1 else 'have'} been enacted but not published yet."
    return note


# -------------------------------------------------------------------- caching
#
# An enacted unit never changes, so it is cached for a year; a compiled unit is
# immutable only when the caller pinned a stored version with `through=` and
# got exactly that (design section 5). Everything else revalidates against the
# ETag, which is the content hash.

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "public, max-age=300"


def cache_control(result: UnitResult | CompUnitResult) -> str:
    if isinstance(result, UnitResult):
        return IMMUTABLE
    return IMMUTABLE if result.pinned and result.is_exact else REVALIDATE


def if_none_match(request: Request, etag: str) -> bool:
    """True when the client already holds this exact representation
    (comma lists, weak validators, and `*`, RFC 9110 §13.1.2)."""
    header = request.headers.get("if-none-match", "")
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = etag.strip().removeprefix("W/").strip('"')
    return any(
        candidate.strip().removeprefix("W/").strip('"') == wanted
        for candidate in header.split(",")
    )


def public_cache(response: Response) -> None:
    """A dependency for routes whose answer is public but not pinned."""
    response.headers["Cache-Control"] = REVALIDATE


# -------------------------------------------------------------- rate limiting
#
# ADR-0029's shape: a token bucket per client address, 429 with `Retry-After`.
# A caller with an API token is keyed by the token and its budgets scaled
# (ADR-0038).
# `labels` is sized for a server (the US Code site calls it once per rendered
# page); `cite` and `cited-by` for a person. The state is per process.


class _Bucket:
    __slots__ = ("tokens", "updated")

    def __init__(self, tokens: float, updated: float) -> None:
        self.tokens = tokens
        self.updated = updated


class RateLimiter:
    SWEEP_INTERVAL = 600.0

    def __init__(self, *, name: str, capacity: int, per_second: float) -> None:
        self.name = name
        self.capacity = float(capacity)
        self.per_second = per_second
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()
        self._swept = time.monotonic()

    def check(self, key: str, scale: float = 1.0) -> float | None:
        """None if the request may proceed; otherwise seconds until it may.

        `scale` multiplies the capacity and the refill rate for this key: an
        API token's tier (ADR-0038). A bucket takes as long to refill at every
        scale, so the sweep needs no change."""
        capacity = self.capacity * scale
        per_second = self.per_second * scale
        now = time.monotonic()
        with self._lock:
            if now - self._swept > self.SWEEP_INTERVAL:
                self._sweep(now)
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(capacity, now)
                self._buckets[key] = bucket
            bucket.tokens = min(capacity, bucket.tokens + (now - bucket.updated) * per_second)
            bucket.updated = now
            if bucket.tokens < 1.0:
                return max(1.0, (1.0 - bucket.tokens) / per_second)
            bucket.tokens -= 1.0
            return None

    def _sweep(self, now: float) -> None:
        full_after = self.capacity / self.per_second
        self._buckets = {k: b for k, b in self._buckets.items() if now - b.updated < full_after}
        self._swept = now

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._swept = time.monotonic()


# ------------------------------------------------------------- API tokens


class ApiTokenSettings(BaseSettings):
    """Named API tokens (ADR-0038): the committed digests in `api-tokens.json`
    (ADR-0041) and the box's `STATUTES_API_TOKENS`. A token itself is never
    in the code."""

    statutes_api_tokens: str = ""
    """JSON: `{"name": {"sha256": "<hex digest of the token>", "scale": 20}}`.

    Only the digest is stored. `scale` multiplies every per-caller budget the
    token's holder meets and defaults to 10. Removing an entry revokes the
    token at the next restart. `scripts/api_token.py` makes a token and prints
    its entry."""

    statutes_api_tokens_file: str = str(Path(__file__).resolve().parent / "api-tokens.json")
    """The committed digests (ADR-0041), in the same JSON shape. A missing file
    is no tokens."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@dataclass(frozen=True)
class ApiToken:
    name: str
    scale: float


def parse_api_tokens(raw: str) -> dict[str, ApiToken]:
    """The setting's JSON as {digest: token}. A malformed setting fails at
    start-up."""
    if not raw.strip():
        return {}
    out: dict[str, ApiToken] = {}
    for name, entry in json.loads(raw).items():
        digest = str(entry["sha256"]).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"STATUTES_API_TOKENS[{name!r}].sha256 is not a SHA-256 hex digest")
        scale = float(entry.get("scale", 10))
        if scale < 1:
            raise ValueError(f"STATUTES_API_TOKENS[{name!r}].scale is below 1")
        out[digest] = ApiToken(name=name, scale=scale)
    return out


def load_api_tokens(settings: ApiTokenSettings) -> dict[str, ApiToken]:
    """The committed file's tokens and the setting's, as {digest: token}. An
    entry in the setting replaces a committed entry of the same name, so the
    box can change a scale or revoke a committed token without a commit
    (`"scale"` raised, or the digest replaced)."""
    path = Path(settings.statutes_api_tokens_file)
    committed = parse_api_tokens(path.read_text()) if path.is_file() else {}
    configured = parse_api_tokens(settings.statutes_api_tokens)
    overridden = {t.name for t in configured.values()}
    out = {d: t for d, t in committed.items() if t.name not in overridden}
    out.update(configured)
    return out


API_TOKENS: dict[str, ApiToken] = load_api_tokens(ApiTokenSettings())


def api_token(request: Request) -> ApiToken | None:
    """The token an `Authorization: Bearer` header names, or None without one.
    A bearer token that names no configured token is a 401. Any other
    `Authorization` scheme is ignored."""
    headers = getattr(request, "headers", None) or {}
    scheme, _, presented = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return None
    digest = hashlib.sha256(presented.strip().encode()).hexdigest()
    for known, token in API_TOKENS.items():
        if hmac.compare_digest(known, digest):
            return token
    raise HTTPException(
        status_code=401,
        detail="unknown API token",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
    )


def client_key(request: Request) -> str:
    """The bucket key: the caller's token name, or else its address."""
    token = api_token(request)
    if token is not None:
        return f"token:{token.name}"
    return request.client.host if request.client else "-"


LIMITERS: dict[str, RateLimiter] = {}


def is_internal_caller(request: Request) -> bool:
    """Whether the caller's address is private or loopback: the reader's own
    calls when it has no browser address to forward, and every caller on the
    dev stack. Behind the edge the proxy overwrites `X-Forwarded-For` with the
    real client, so a caller from outside cannot name a private address."""
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def rate_limit(
    name: str, *, capacity: int, per_second: float, exempt_internal: bool = False
) -> Callable[[Request], None]:
    limiter = RateLimiter(name=name, capacity=capacity, per_second=per_second)
    LIMITERS[name] = limiter

    def dependency(request: Request) -> None:
        if exempt_internal and is_internal_caller(request):
            return
        token = api_token(request)
        retry_after = limiter.check(client_key(request), scale=token.scale if token else 1.0)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="too many requests; try again shortly",
                headers={"Retry-After": str(int(retry_after) + 1)},
            )

    return dependency


limit_text = rate_limit("text", capacity=120, per_second=1.0, exempt_internal=True)
"""One caller's budget for the text of the laws: every identifier route, the
Statutes at Large page, the law summary and the Statute Compilations
(ADR-0030). The reader forwards its reader's address (`frontend/src/lib/api.ts`),
so a reader is one caller and its page renders spend from the reader's bucket:
a page costs two or three calls, so 120 is a burst of about forty pages and one
a second is about twenty pages a minute sustained. A walk of every section of a
law at a page a second is over it within a minute and answers 429. A private
or loopback caller is outside it (`is_internal_caller`), which is the dev
stack and the e2e suite."""


# ---------------------------------------------------------------- negotiation

_ACCEPTED: dict[str, Format] = {
    "text/html": "html",
    "application/xhtml+xml": "html",
    "application/xml": "xml",
    "text/xml": "xml",
    "application/json": "json",
}

MACHINE_FORMATS: frozenset[Format] = frozenset({"json", "xml"})
ALL_FORMATS: frozenset[Format] = frozenset({"json", "xml", "html"})


def negotiated_format(request: Request, requested: Format | None, *, allowed: frozenset[Format] = ALL_FORMATS) -> Format:
    """`?format=` wins; otherwise `Accept:` with q-values, highest first; JSON
    when the client asks for nothing this surface serves."""
    if requested and requested in allowed:
        return requested
    best: tuple[float, Format] | None = None
    for part in request.headers.get("accept", "").split(","):
        media_type, _, parameters = part.strip().partition(";")
        candidate = _ACCEPTED.get(media_type.strip().lower())
        if candidate is None or candidate not in allowed:
            continue
        quality = 1.0
        for parameter in parameters.split(";"):
            key, _, value = parameter.partition("=")
            if key.strip() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
        if quality > 0 and (best is None or quality > best[0]):
            best = (quality, candidate)
    return best[1] if best else "json"


def serves_xml(result: UnitResult | CompUnitResult) -> bool:
    """XML is a section's representation, and a provision's cut from it. A
    law, a compilation and a hierarchy node answer their JSON table of
    contents for every format (ADR-0019, "XML above a section")."""
    return result.level == "section"


FormatParam = Annotated[
    Format | None,
    Query(description="Response format. Defaults to content negotiation on Accept."),
]
ViewParam = Annotated[
    View | None,
    Query(description="`enacted` (default): the Statutes at Large text. `compiled`: the Statute Compilation, when one exists."),
]
ThroughParam = Annotated[
    str | None,
    Query(description="A compilation's stored version, by the public law it is current through: `118-67`.", examples=["118-67"]),
]


# ---------------------------------------------------------------------- cite
#
# `GET /api/v1/cite?q=` (design section 5): the parse is `citeparse`, the
# existence check is the route's, and the sentences are here so the reader's
# `/app/goto` says the same words.

CITE_FORMS = (
    "Pub. L. 104-333, § 814",
    "110 Stat. 4196",
    "Act of Aug. 25, 1916, ch. 408",
    "Aug. 30, 1954, ch. 1073, § 2",
    "Private Law 81-375",
    "43 U.S.C. 1701",
)
"""The forms the 422 detail and the reader's box name."""


def cite_not_a_citation(q: str) -> str:
    """The 422 detail: the text is not a citation this site reads."""
    forms = ", ".join(f"'{form}'" for form in CITE_FORMS[:-1]) + f", or '{CITE_FORMS[-1]}'"
    return f"{q!r} is not a citation this site can read. Try {forms}."


def cite_note(
    *,
    label: str,
    identifier: str,
    kind: str,
    exists: bool | None,
    served_identifier: str | None = None,
    resolution: str | None = None,
    num: str | None = None,
    url: str | None = None,
) -> str:
    """What the citation names and whether it is here, one sentence per fact.

    A US Code citation is named and handed to the US Code site; a hit says
    which stored unit answers and, when that is not the identifier itself,
    which resolution rule chose it (the same rules `served_note` reports); a
    miss says nothing is loaded at the identifier, or on the page.
    """
    if kind == "usc":
        return (
            f"{label} is a United States Code citation ({identifier}). It is on the US Code site "
            f"at {url}; this site does not check it."
        )
    if not exists:
        where = "no law on this site is printed on that page" if kind == "stat" else "this site has nothing there"
        return f"{label} is {identifier}; {where}."
    first = f"{label} is {identifier}, which is on this site."
    if served_identifier is None or served_identifier == identifier or resolution == "exact":
        return first
    if resolution == "alias":
        return f"{first} It is another identifier for {served_identifier}."
    if resolution == "section_number":
        return (
            f"{first} There is nothing at {identifier}; section {num} of this law "
            f"is at {served_identifier}."
        )
    if resolution == "prefix":
        return (
            f"{first} There is nothing at {identifier}; {served_identifier} is the closest "
            "level above it."
        )
    return f"{first} It is at {served_identifier}."


def cite_pending(*, label: str, bill: str, url: str, forms: Sequence[tuple[str, str]] = ()) -> str:
    """A public law Congress.gov lists and this site has not loaded (ADR-0031):
    GovInfo has no USLM of it, neither the public law nor the enrolled bill
    (ADR-0043). `forms` are the (label, URL) of what GovInfo does have."""
    have = ""
    if forms:
        listed = [f"the {name} at {link}" for name, link in forms]
        joined = listed[0] if len(listed) == 1 else ", ".join(listed[:-1]) + f" and {listed[-1]}"
        have = f" GovInfo has {joined}."
    return (
        f"{label} has been enacted, but its text isn't on this site yet: GovInfo has published neither "
        f"the public law nor the enrolled bill in USLM, the form this site reads.{have} It will be added "
        f"when GovInfo publishes either. Congress.gov has the law as {bill} at {url}."
    )


_LETTERED_VOLUMES = {
    "68A": "the Internal Revenue Code of 1954 (Act of August 16, 1954, ch. 736)",
    "70A": "titles 10 and 32 of the United States Code as enacted by the Act of August 10, 1956, ch. 1041",
}


def lettered_volume_note(volume: str) -> str:
    """A page of volume 68A or 70A: what the volume holds and where to read it."""
    return (
        f"Volume {volume} of the Statutes at Large prints {_LETTERED_VOLUMES[volume]}. It is not loaded "
        f"here. GovInfo has the volume at https://www.govinfo.gov/app/details/STATUTE-{volume}."
    )


def cite_chapter_not_on_page(*, chapter: int, page_identifier: str) -> str:
    """A chapter cited with a Stat. page, when the page is loaded and no law
    on it has that chapter."""
    return f"No law on page {page_identifier} is chapter {chapter}, so this shows everything printed on that page."
