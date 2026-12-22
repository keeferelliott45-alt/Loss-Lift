"""One insured's loss history by policy year and line, and what is missing from it.

``core.account`` merges the runs: which rows are one claim, which valuation is
the latest, which claims stopped appearing. This module lays that merged
account out the way an underwriter asks for it -- policy years down, lines
across -- and says of every square whether it can be used:

* **current** -- a clean run, valued recently enough;
* **stale** -- a clean run, valued too long ago;
* **review** -- there is a run, and something about it is not settled;
* **missing** -- no run states a term for that year. A question for the
  broker, never a statement that no cover was in force;
* **not_expected** -- outside the years this line is asked about.

It reads the account and changes nothing in it: no claim, no finding, no
status. Trust is the canonical status each :class:`~core.account.Source`
already carries. A term is only ever one a run printed, a premium is only ever
one a person typed, and a total with an amount missing from it is None with
the reason beside it, never a smaller number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from email.utils import parseaddr
from typing import Iterable, Mapping, Sequence

from core.account import DISTINCT, AccountRollup, Appearance, ClaimHistory, Source, same_claim
from core.schema import AlaeTreatment, Claim, ClaimStatus, DeductibleBasis, DocumentStatus

DEFAULT_LOOKBACK_YEARS = 5
DEFAULT_MAX_AGE_DAYS = 90
#: The same large-loss line the submission summary and the workbooks use.
DEFAULT_LARGE_LOSS = Decimal("25000")

#: The column for runs that do not say which line they cover. Never guessed.
UNSTATED_LINE = "Line not stated"
LINE_ORDER = ("GL", "AUTO", "WC", "PROP", "UMB", "OTHER", UNSTATED_LINE)
#: How a line is written in a sentence, and in full to a broker.
LINE_SHORT = {"GL": "GL", "AUTO": "Auto", "WC": "WC", "PROP": "Property",
              "UMB": "Umbrella", "OTHER": "Other line", UNSTATED_LINE: "Line not stated"}
LINE_FULL = {"GL": "General liability", "AUTO": "Auto", "WC": "Workers' compensation",
             "PROP": "Property", "UMB": "Umbrella", "OTHER": "Other line",
             UNSTATED_LINE: "Line of business not stated"}

CURRENT, STALE, REVIEW, MISSING, NOT_EXPECTED = (
    "current", "stale", "review", "missing", "not_expected")
_WORST = (REVIEW, STALE, CURRENT)

#: The two rows that hold claims no single stated term covers.
OUTSIDE, UNRESOLVED = "outside", "unresolved"
_STRAY_LABELS = {OUTSIDE: "Outside any stated term",
                 UNRESOLVED: "In more than one stated term"}

MONEY = ("paid", "reserve", "recovery", "incurred")


def day(value: date) -> str:
    """A date nobody can read two ways: ``Jun 30, 2026``."""
    return f"{value:%b} {value.day}, {value.year}"


def money(value: Decimal) -> str:
    return f"{value:,.2f}"


def listed(items: Sequence[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def year_spans(years: Iterable[int], label=str) -> str:
    """Policy years in words, three or more in a row as a range: ``2019 to 2021 and 2023``."""
    runs: list[list[int]] = []
    for year in sorted(set(years)):
        if runs and year == runs[-1][-1] + 1:
            runs[-1].append(year)
        else:
            runs.append([year])
    parts: list[str] = []
    for run in runs:
        parts += ([f"{label(run[0])} to {label(run[-1])}"] if len(run) > 2
                  else [label(year) for year in run])
    return listed(parts)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _name(value: str | None) -> str | None:
    return " ".join(value.upper().split()) if value and value.strip() else None


def _marks(value: str | None) -> str | None:
    """Only the letters and digits: ``GL-1`` and ``GL 1`` are written the same."""
    return "".join(ch for ch in value.upper() if ch.isalnum()) or None if value else None


#: Words a carrier's name is printed with on one run and without on the next.
_COMPANY_WORDS = frozenset(
    "THE INSURANCE INS COMPANY CO COMPANIES COS CORPORATION CORP INCORPORATED INC "
    "LIMITED LTD LLC PLC GROUP GRP".split())


def _carrier_marks(value: str | None) -> str | None:
    if _name(value) is None:
        return None
    words = re.findall(r"[^\W_]+", value.upper().replace(".", "").replace("&", " AND "))
    return " ".join(w for w in words if w not in _COMPANY_WORDS) or " ".join(words) or None


def loss_ratio(incurred: Decimal | None, premium: Decimal | None) -> Decimal | None:
    """Incurred over premium as a percentage, one decimal; None without both."""
    if incurred is None or premium is None or premium <= 0:
        return None
    return (incurred / premium * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _whole_months(start: date, end: date) -> int:
    """Whole months from ``start`` through the end of the day ``end``."""
    end += timedelta(days=1)
    return max(0, (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day))


def _shift(value: date, year: int) -> date:
    try:
        return value.replace(year=year)
    except ValueError:  # 29 February
        return value.replace(year=year, day=28)


# --------------------------------------------------------------------------
# What is asked, and what comes back
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryRequest:
    """What the underwriter asks of the account."""

    as_of: date
    lookback_years: int = DEFAULT_LOOKBACK_YEARS
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    large_loss: Decimal = DEFAULT_LARGE_LOSS
    #: Premiums a person typed, by :attr:`TermRow.key`. Never read or inferred.
    premiums: Mapping[str, Decimal | None] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.lookback_years < 1:
            raise ValueError("the lookback must be at least one policy year")
        if self.max_age_days < 0:
            raise ValueError("the valuation age limit may not be negative")
        for key, value in self.premiums.items():
            if value is not None and value < 0:
                raise ValueError(f"a premium may not be negative ({key})")

    @property
    def oldest_valuation(self) -> date:
        """The earliest valuation date that is still current."""
        return self.as_of - timedelta(days=self.max_age_days)


@dataclass(frozen=True)
class Totals:
    """A sum of claims. A figure that cannot be given is None, with why."""

    #: None where the run gave no claims: not read is not none.
    claims: int | None
    open: int | None
    paid: Decimal | None
    reserve: Decimal | None
    recovery: Decimal | None
    incurred: Decimal | None
    largest: Decimal | None
    why: Mapping[str, str] = field(default_factory=dict)


#: Why one claim may be counted twice, as a total that is withheld says it.
TWICE = {
    "overlap": "a claim number appears under two overlapping terms of one policy",
    "renewal": "a loss on a renewal day is listed under both terms",
    "names": "one claim number and date of loss is listed under two carrier or policy names",
}


@dataclass(frozen=True)
class Dispute:
    """What a run with the same valuation date says of a claim, where it differs."""

    source: Source
    #: None where that run covers the loss and does not list the claim at all.
    claim: Claim | None
    field: str | None = None


@dataclass(frozen=True)
class HistoryClaim:
    """One claim of the account, once, at its latest valuation, and its place."""

    history: ClaimHistory
    line: str
    source: Source
    #: The term it falls in, or None with ``stray`` saying which row holds it.
    term_key: str | None
    stray: str | None
    policy_year: int | None
    dropped: bool
    #: The later run that covers the loss and does not list the claim.
    omitted_by: Source | None
    #: Why it may be counted again under another term or name: a key of ``TWICE``.
    twice: str | None = None
    #: Another run valued the same day that says otherwise, and what it says.
    disputed: tuple["Dispute", ...] = ()

    @property
    def claim(self):
        return self.history.current

    @property
    def trusted(self) -> bool:
        """Read from clean runs that agree, and certain to be counted once."""
        return self.history.trusted and not self.twice and not self.disputed

    @property
    def year_key(self) -> str:
        return str(self.policy_year) if self.policy_year is not None else self.stray or OUTSIDE

    @property
    def currency(self) -> str | None:
        return self.claim.currency

    @property
    def changed(self) -> tuple[str, ...]:
        """Fields a person typed that no longer hold what was read.

        A value typed and then put back is in the review log, not here.
        """
        def differs(name: str) -> bool:
            read, now = self.claim.original_values.get(name) or "", getattr(self.claim, name, None)
            if isinstance(now, Decimal):
                return not read or Decimal(read) != now
            now = getattr(now, "value", now)
            return read != ("" if now is None else str(now))

        return tuple(name for name in self.claim.edited_fields if differs(name))

    @property
    def development(self) -> Decimal | None:
        """Movement in incurred between two dated valuations.

        Stricter than the account's: the same number on two rows of one run,
        or a run with no valuation date, is not a movement over time.
        """
        first, last = self.history.appearances[0], self.history.appearances[-1]
        if None in (first.valuation_date, last.valuation_date):
            return None
        if first.valuation_date == last.valuation_date:
            return None
        return self.history.development


@dataclass(frozen=True)
class TermRow:
    """One policy term of one line, as the latest run that states it has it."""

    key: str
    line: str
    start: date
    end: date
    carrier: str | None
    policy: str | None
    #: The run with the latest valuation: the one that decides this term.
    source: Source
    #: Every run stating this term, oldest valuation first.
    sources: tuple[Source, ...]
    state: str
    age_days: int | None
    stale: bool
    claims: tuple[HistoryClaim, ...]
    totals: Totals
    premium: Decimal | None
    #: In force on the date the history is as of; and over by then.
    in_force: bool
    expired: bool
    notes: tuple[str, ...]
    #: Shares time with another stated term that may be the same policy.
    overlaps: bool = False

    @property
    def policy_year(self) -> int:
        return self.start.year

    @property
    def unread(self) -> bool:
        """The run that decides this term gave no claims at all."""
        return not self.source.claims

    @property
    def months(self) -> int | None:
        """Whole months of the term the valuation covers, never more than the term."""
        if self.valued_at is None:
            return None
        return min(_whole_months(self.start, self.valued_at), _whole_months(self.start, self.end))

    @property
    def valued_at(self) -> date | None:
        return self.source.valuation_date

    @property
    def loss_ratio(self) -> Decimal | None:
        return loss_ratio(self.totals.incurred, self.premium)


@dataclass(frozen=True)
class Cell:
    """One policy year of one line."""

    line: str
    state: str
    terms: tuple[TermRow, ...] = ()
    claims: tuple[HistoryClaim, ...] = ()
    #: None where there is no run: an absent year has no zero in it.
    totals: Totals | None = None
    premium: Decimal | None = None
    loss_ratio: Decimal | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class YearRow:
    key: str
    label: str
    year: int | None
    start: date | None
    end: date | None
    required: bool
    cells: Mapping[str, Cell]
    claims: tuple[HistoryClaim, ...]
    #: None where no run has a term in this year: nothing read is not nothing lost.
    totals: Totals | None
    premium: Decimal | None
    loss_ratio: Decimal | None
    notes: tuple[str, ...]

    @property
    def complete(self) -> bool:
        """Every line asked about in this year is covered by a usable run."""
        return self.required and all(
            cell.state in (CURRENT, NOT_EXPECTED) for cell in self.cells.values())


@dataclass(frozen=True)
class LineTotal:
    """Every claim of a line (or the account), and the one ratio that is fair.

    ``totals`` counts every claim. ``premium``, ``incurred`` and ``loss_ratio``
    are the expired terms holding both halves, and exactly those terms.
    """

    totals: Totals
    premium: Decimal | None
    incurred: Decimal | None
    loss_ratio: Decimal | None
    #: What the ratio leaves out, and whether what is in it is settled.
    note: str
    #: The total in two parts: what the latest runs list, and what they no longer do.
    latest_runs_incurred: Decimal | None = None
    dropped_incurred: Decimal | None = None
    dropped_count: int = 0
    #: Nothing in it is under review.
    confirmed: bool = False
    #: Confirmed, and nothing missing, stale or dropped either.
    final: bool = False


@dataclass(frozen=True)
class Gap:
    """A stretch between two stated terms of a line that no run covers."""

    line: str
    start: date
    end: date


@dataclass(frozen=True)
class BrokerRequest:
    """One line of what to ask the broker for."""

    id: str
    kind: str  # missing | stale | dropped | basis | unread
    text: str
    #: The ask in a few words, for a list.
    label: str = ""
    carrier: str | None = None
    line: str | None = None
    policy: str | None = None
    term: str | None = None
    #: The policy years, run and claims it is about, for whoever links to it.
    years: tuple[int, ...] = ()
    source: Source | None = None
    claims: tuple[HistoryClaim, ...] = ()


@dataclass(frozen=True)
class LossHistory:
    """The account by policy year and line."""

    name: str
    request: HistoryRequest
    lines: tuple[str, ...]
    #: Newest policy year first; claims in no single stated term come last.
    years: tuple[YearRow, ...]
    terms: tuple[TermRow, ...]
    claims: tuple[HistoryClaim, ...]
    line_totals: Mapping[str, LineTotal]
    account_total: LineTotal
    years_required: int
    years_complete: int
    gaps: tuple[Gap, ...]
    requests: tuple[BrokerRequest, ...]
    #: Premiums typed for a term the account no longer holds.
    unused_premiums: tuple[str, ...] = ()

    @property
    def totals(self) -> Totals:
        return self.account_total.totals

    @property
    def dropped(self) -> tuple[HistoryClaim, ...]:
        """Claims an earlier run lists and a later run of the term does not."""
        return tuple(claim for claim in self.claims if claim.dropped)

    @property
    def developed(self) -> tuple[HistoryClaim, ...]:
        """Claims whose incurred moved between valuations, biggest first."""
        moved = [claim for claim in self.claims if claim.development]
        return tuple(sorted(moved, key=lambda c: abs(c.development), reverse=True))


# --------------------------------------------------------------------------
# Sums
# --------------------------------------------------------------------------


def total_claims(claims: Iterable[HistoryClaim], currencies: Mapping[int, str],
                 unread: Iterable[Source] = ()) -> Totals:
    """Add claims up, refusing any figure that would not mean what it says.

    ``unread`` are runs that belong in the sum and gave no claims. Whether they
    list none or were not read is not known, so the sum is not either.
    """
    claims = list(claims)
    unread = list(dict.fromkeys(source.source_filename for source in unread))
    why: dict[str, str] = {}
    sums: dict[str, Decimal | None] = {}
    blocked = None
    if any(c.history.uncertain for c in claims):
        blocked = ("some claims may be one claim counted twice, because a run does not "
                   "print its carrier or policy")
    elif twice := next((c.twice for c in claims if c.twice), None):
        blocked = f"{TWICE[twice]}, and may be counted twice"
    elif len({currencies[id(c)] for c in claims}) > 1:
        blocked = "the claims are in more than one currency"
    elif unread:
        blocked = f"no claims were read from {listed(unread)}"
    for name in MONEY:
        values = [getattr(c.claim, f"{name}_total") for c in claims]
        absent = sum(1 for value in values if value is None)
        if blocked or absent:
            sums[name] = None
            why[name] = f"Not totalled: {blocked}." if blocked else (
                "Recovery is not printed." if name == "recovery" and absent == len(claims) else
                f"Not totalled: {_plural(absent, 'claim')} of {len(claims)} "
                f"{'has' if absent == 1 else 'have'} no {name} amount.")
        else:
            sums[name] = sum(values, Decimal("0"))
    incurred = [c.claim.incurred_total for c in claims]
    nothing = bool(unread) and not claims
    return Totals(
        claims=None if nothing else len(claims),
        open=None if nothing else sum(
            1 for c in claims if c.claim.claim_status in (ClaimStatus.OPEN, ClaimStatus.REOPENED)),
        # With one amount unread, the largest one seen may not be the largest.
        largest=None if None in incurred or unread else max(incurred, default=None),
        why=why,
        **sums,
    )


def _ratio_over(terms: Sequence[TermRow], totals: Totals | None) -> tuple[Decimal | None, Decimal | None]:
    """Premium typed for these terms, and their ratio when every one has both halves.

    Set against part of the premium, or part of the losses, it would be the
    ratio of nothing in particular. ``totals`` are those terms' own, so a sum
    withheld for its currency gives no ratio either.
    """
    typed = [t.premium for t in terms if t.premium is not None]
    premium = sum(typed, Decimal("0")) if typed else None
    if totals is None or any(t.loss_ratio is None for t in terms):
        return premium, None
    return premium, loss_ratio(totals.incurred, premium)


def _line_total(terms: Sequence[TermRow], claims: Sequence[HistoryClaim],
                currencies: Mapping[int, str], years: Sequence[YearRow],
                lines: Sequence[str], unread: Sequence[Source]) -> LineTotal:
    """The totals row for some lines: all their claims, and the expired ratio."""
    used = [t for t in terms if t.expired and t.loss_ratio is not None]
    incurred = (total_claims([c for t in used for c in t.claims], currencies).incurred
                if used else None)
    premium = sum((t.premium for t in used), Decimal("0")) if incurred is not None else None

    def each(says: str, years_by_line: Mapping[str, Iterable[int]]) -> list[str]:
        named = [f"{LINE_SHORT[line]} {year_spans(found)}"
                 for line in lines if (found := set(years_by_line.get(line, ())))]
        return [f"{listed(named)} {says}."] if named else []

    def of(held: Iterable[TermRow]) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        for term in held:
            found.setdefault(term.line, []).append(term.policy_year)
        return found

    def cells(state: str) -> dict[str, list[int]]:
        return {line: [y.year for y in years if y.year is not None
                       and y.cells[line].state == state and not y.cells[line].terms]
                for line in lines}

    left = [t for t in terms if t.expired and t.loss_ratio is None]
    notes = each("not in the file", cells(MISSING))
    notes += each("not confirmed: a run prints no policy term", cells(REVIEW))
    notes += each("without a premium", of(t for t in left if not t.premium))
    notes += each("without an incurred total", of(t for t in left if t.premium))
    for held, says in (([t for t in terms if t.in_force], "still in force"),
                       ([t for t in terms if not t.in_force and not t.expired], "not started")):
        if held:
            found = {t.policy_year for t in held}
            notes.append(f"{year_spans(found)} term{'' if len(held) == 1 else 's'} {says}.")
    totals = total_claims(claims, currencies, unread)
    if "incurred" in totals.why:
        notes.insert(0, totals.why["incurred"])
    if used and incurred is None:
        notes.insert(0, "No loss ratio: the terms are in more than one currency.")
    strays = sum(1 for c in claims if c.stray)
    if strays:
        notes.append(f"{_plural(strays, 'claim')} not in any one stated term.")
    notes += each("still under review", of(t for t in used if t.state == REVIEW))
    gone = [c.claim.incurred_total for c in claims if c.dropped]
    dropped = sum(gone, Decimal("0")) if gone and totals.incurred is not None else None
    held = {year.cells[line].state for year in years for line in lines}
    confirmed = REVIEW not in held and not unread
    return LineTotal(
        totals=totals, premium=premium, incurred=incurred,
        loss_ratio=loss_ratio(incurred, premium), note=" ".join(notes),
        latest_runs_incurred=(None if totals.incurred is None
                              else totals.incurred - (dropped or Decimal("0"))),
        dropped_incurred=dropped, dropped_count=len(gone), confirmed=confirmed,
        final=confirmed and not gone and totals.incurred is not None
        and not held & {MISSING, STALE})


# --------------------------------------------------------------------------
# Terms
# --------------------------------------------------------------------------


def lines_of_runs(account: AccountRollup) -> dict[tuple[str, str | None], str]:
    """The line each run states, by (document id, run id).

    A run of a packet answers for itself: the document's line is only what its
    first page printed, and lending it to another report would be a guess.
    """
    stated: dict[tuple[str, str | None], str] = {}
    for document in account.documents:
        runs = document.runs if document.is_packet else [None]
        for run in runs:
            line = (run or document).line_of_business
            stated[(document.document_id, run.run_id if run else None)] = (
                line.value if line else UNSTATED_LINE)
    return stated


def _different_policies(one: Source, other: Source) -> bool:
    """Whether two runs name different carriers or different policies."""
    pairs = ((_name(one.carrier), _name(other.carrier)),
             (_name(one.policy_number), _name(other.policy_number)))
    return any(None not in pair and pair[0] != pair[1] for pair in pairs)


def _unlike(one: Source, other: Source) -> bool:
    """Whether two runs name different policies however the names are written."""
    pairs = ((_carrier_marks(one.carrier), _carrier_marks(other.carrier)),
             (_marks(one.policy_number), _marks(other.policy_number)))
    return any(None not in pair and pair[0] != pair[1] for pair in pairs)


def _same_policy(one: Source, other: Source) -> bool:
    return (_name(one.carrier) is not None and _name(one.carrier) == _name(other.carrier)
            and not _different_policies(one, other))


def _groups(sources: Sequence[Source]) -> list[tuple[list[Source], bool]]:
    """Runs stating one line and term, by policy, and whether that is certain.

    Runs that name their policy settle the groups first. One that leaves its
    carrier or policy unsaid joins only a group nothing else competes with,
    and joining on an unnamed carrier is marked as unsure.
    """
    groups: list[tuple[list[Source], bool]] = []
    ordered = sorted(sources, key=lambda s: (s.carrier is None, s.policy_number is None))
    for source in ordered:
        fits = [i for i, (held, _) in enumerate(groups)
                if not any(_different_policies(source, other) for other in held)]
        if len(fits) == 1:
            held, sure = groups[fits[0]]
            groups[fits[0]] = (held + [source],
                               sure and all(_same_policy(source, other) for other in held))
        else:
            groups.append(([source], not fits))
    return groups


def term_key(line: str, start: date, end: date, source: Source | None = None) -> str:
    """The stable name a premium is typed against.

    The carrier and policy join it only where two policies share a line and
    term: a premium typed before the second one arrived is then asked for
    again rather than credited to whichever policy happened to come first.
    """
    parts = [line, start.isoformat(), end.isoformat()]
    if source is not None:
        parts += [_name(source.carrier) or "?", _name(source.policy_number) or "?"]
    return "|".join(parts)


@dataclass
class _Term:
    """A term while it is being assembled."""

    key: str
    line: str
    start: date
    end: date
    sources: list[Source]
    sure: bool
    claims: list[HistoryClaim] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    unsettled: bool = False
    overlaps: bool = False

    @property
    def deciding(self) -> Source:
        return self.sources[-1]


def _assemble_terms(account: AccountRollup,
                    lines: Mapping[tuple[str, str | None], str]) -> list[_Term]:
    stated: dict[tuple[str, date, date], list[Source]] = {}
    for source in account.sources:  # oldest valuation first, undated earliest
        line = lines[(source.document_id, source.run_id)]
        for start, end in dict.fromkeys(source.terms):
            stated.setdefault((line, start, end), []).append(source)
    order = {id(source): index for index, source in enumerate(account.sources)}
    terms: list[_Term] = []
    for (line, start, end), sources in stated.items():
        groups = _groups(sources)
        for held, sure in groups:
            held = sorted(held, key=lambda s: order[id(s)])
            key = term_key(line, start, end, held[-1] if len(groups) > 1 else None)
            alike = sum(1 for term in terms if term.key.split("#")[0] == key)
            terms.append(_Term(
                key=f"{key}#{alike + 1}" if alike else key, line=line, start=start, end=end, sources=held, sure=sure))
    return terms


def _overlaps(terms: Sequence[_Term]) -> list[tuple[_Term, _Term]]:
    """Terms of one line that share more than a renewal day and may be one policy."""
    return [
        (one, other)
        for i, one in enumerate(terms) for other in terms[i + 1:]
        if one.line == other.line and one.start < other.end and other.start < one.end
        and not _unlike(one.deciding, other.deciding)
    ]


def _omitting_run(account: AccountRollup, history: ClaimHistory) -> Source | None:
    """The latest run that covers a dropped claim's loss without listing it.

    The account decides that a claim was dropped; this only finds which run to
    name, by the same comparison the account made.
    """
    last = history.appearances[-1]
    found = None
    seen = False
    for source in account.sources:
        if (source.document_id, source.run_id) == (last.document_id, last.run_id):
            seen = True
            continue
        if not source.claims:  # it gave no claims at all, so its silence says nothing
            continue
        loss = history.current.date_of_loss
        if not seen or loss is None or not any(s <= loss <= e for s, e in source.terms):
            continue
        probe = Appearance(source.document_id, source.source_filename, source.carrier,
                           source.valuation_date, history.current, source.run_id,
                           source.policy_number, source.term_of(history.current))
        if same_claim(last, probe) != DISTINCT:
            found = source
    return found


def _place_claims(account: AccountRollup, lines: Mapping[tuple[str, str | None], str],
                  terms: Sequence[_Term]) -> list[HistoryClaim]:
    """Every claim once, in the term its own latest run states for its loss."""
    by_run = {(s.document_id, s.run_id): s for s in account.sources}
    dropped = {id(history) for history in account.dropped}
    placed: list[HistoryClaim] = []
    for history in account.histories:
        latest = history.appearances[-1]
        source = by_run[(latest.document_id, latest.run_id)]
        line = lines[(latest.document_id, latest.run_id)]
        home = None
        if latest.term is not None:
            home = next(t for t in terms if t.line == line and (t.start, t.end) == latest.term
                        and any(s is source for s in t.sources))
        disputed = _disputes(account, history, source, lines)
        omitted_by = _omitting_run(account, history) if id(history) in dropped else None
        if any(d.claim is None and d.source is omitted_by for d in disputed):
            omitted_by = None  # it is no later than the run that lists the claim
        loss = latest.claim.date_of_loss
        covered = loss is not None and any(s <= loss <= e for s, e in source.terms)
        claim = HistoryClaim(
            history=history, line=line, source=source,
            term_key=home.key if home else None,
            stray=None if home else UNRESOLVED if covered else OUTSIDE,
            policy_year=home.start.year if home else None,
            dropped=omitted_by is not None, omitted_by=omitted_by, disputed=disputed,
        )
        placed.append(claim)
    return placed


def _disputes(account: AccountRollup, history: ClaimHistory, source: Source,
              lines: Mapping[tuple[str, str | None], str]) -> tuple[Dispute, ...]:
    """Runs valued the same day as a claim's latest one that say something else of it.

    Neither is the newer, and the account keeps whichever file sorts last.
    An amount only one of them prints is not a difference.
    """
    now = history.current
    found = []
    for other in account.sources:
        if other is source or other.valuation_date != source.valuation_date or not other.claims:
            continue
        rows = [a.claim for a in history.appearances
                if (a.document_id, a.run_id) == (other.document_id, other.run_id)]
        if rows:
            field = next((name for name in _COMPARED
                          if (one := getattr(now, name)) not in (None, ClaimStatus.UNKNOWN)
                          and (two := getattr(rows[-1], name)) not in (None, ClaimStatus.UNKNOWN)
                          and one != two), None)
            if field is not None:
                found.append(Dispute(other, rows[-1], field))
            continue
        loss = now.date_of_loss
        if (loss is None or not any(s <= loss <= e for s, e in other.terms)
                or not _one_line(lines[(source.document_id, source.run_id)],
                                 lines[(other.document_id, other.run_id)])
                or any(_marks(c.claim_number) == _marks(now.claim_number) for c in other.claims)):
            continue
        probe = Appearance(other.document_id, other.source_filename, other.carrier,
                           other.valuation_date, now, other.run_id, other.policy_number,
                           other.term_of(now))
        if same_claim(history.appearances[-1], probe) != DISTINCT:
            found.append(Dispute(other, None))
    return tuple(found)


_COMPARED = ("incurred_total", "paid_total", "reserve_total", "recovery_total", "claim_status",
             "date_of_loss")


def _one_line(one: str, other: str) -> bool:
    return one == other or UNSTATED_LINE in (one, other)


def _twice(claims: Sequence[HistoryClaim], terms: Mapping[str, _Term]) -> dict[int, str]:
    """Claims that may be one claim counted twice, by identity, with why.

    The account keeps two rows apart when their runs name different carriers,
    policies or terms, compared letter by letter. One number with one date of
    loss on two runs is still very likely one claim: a name written two ways,
    a policy renumbered, a loss on the day one term ends and the next begins.
    It is never merged here; the figures it is in are withheld.
    """
    numbered: dict[str, list[HistoryClaim]] = {}
    for claim in claims:
        if (number := _marks(claim.history.claim_number)) is not None:
            numbered.setdefault(number, []).append(claim)
    found: dict[int, str] = {}
    for held in numbered.values():
        for i, one in enumerate(held):
            for other in held[i + 1:]:
                if one.source is other.source or not _one_line(one.line, other.line):
                    continue
                if one.history.uncertain and other.history.uncertain:
                    continue  # the account has said so already
                mine, theirs = terms.get(one.term_key or ""), terms.get(other.term_key or "")
                shared = (mine is None or theirs is None
                          or (mine.start < theirs.end and theirs.start < mine.end))
                dates = one.claim.date_of_loss, other.claim.date_of_loss
                alike = not _unlike(one.source, other.source)
                if None in dates or dates[0] != dates[1]:
                    # Some carriers number each term from one, so without the
                    # date it takes the same policy and the same time.
                    if not alike or not (shared or None in dates):
                        continue
                why = ("renewal" if not shared else
                       "overlap" if mine is not None and theirs is not None
                       and (mine.start, mine.end) != (theirs.start, theirs.end) and alike
                       else "names")
                found.setdefault(id(one), why)
                found.setdefault(id(other), why)
    return found


def _finish_term(term: _Term, request: HistoryRequest, currencies: Mapping[int, str],
                 listed_elsewhere: int) -> TermRow:
    """Decide what a term's figures are worth, saying each reason."""
    source = term.deciding
    notes = list(term.notes)
    review = term.unsettled
    drawn = {id(c.source): c.source for c in term.claims}
    drawn[id(source)] = source
    untrusted = [s for s in drawn.values() if s.status is not DocumentStatus.CLEAN]
    if untrusted:
        review = True
        notes.append("The run needs review." if source in untrusted
                     else "Some claims come from an earlier run that needs review.")
    if not term.sure:
        review = True
        notes.append("A run of this term does not name its carrier or policy.")
    if any(c.history.uncertain for c in term.claims):
        review = True
        notes.append("Some claims may be counted twice: a run leaves its carrier or "
                     "policy unsaid.")
    if listed_elsewhere:
        review = True
        notes.append(f"{_plural(listed_elsewhere, 'claim')} on this run counted under "
                     f"another line or term, where a later run puts "
                     f"{'it' if listed_elsewhere == 1 else 'them'}.")
    age = None
    if source.valuation_date is None:
        review = True
        notes.append("The run prints no valuation date.")
    else:
        age = (request.as_of - source.valuation_date).days
        if age < 0:
            review = True
            notes.append(f"Valued {day(source.valuation_date)}, after the date this "
                         f"history is as of.")
    stale = age is not None and age > request.max_age_days
    if stale:
        notes.append(f"Valued {day(source.valuation_date)}, {age} days before "
                     f"{day(request.as_of)}.")
    gone = sum(1 for c in term.claims if c.dropped)
    if gone:
        notes.append(f"Includes {_plural(gone, 'claim')} the latest run no longer lists, "
                     f"at the last value seen.")
    disputed = [c for c in term.claims if c.disputed]
    if disputed:
        review = True
        when = (f"valued {day(disputed[0].source.valuation_date)}"
                if disputed[0].source.valuation_date else "with no valuation date")
        notes.append(f"Two runs {when} disagree on "
                     f"{listed([c.history.claim_number for c in disputed[:4]])}"
                     f"{'' if len(disputed) <= 4 else f' and {len(disputed) - 4} more'}.")
    totals = total_claims(term.claims, currencies, () if source.claims else (source,))
    if not source.claims:
        review = True
    if "incurred" in totals.why:
        notes.append(totals.why["incurred"])
    premium = request.premiums.get(term.key)
    if premium == 0:
        notes.append("The premium entered is zero, so there is no loss ratio.")
    in_force = term.start <= request.as_of < term.end
    if review and not in_force and loss_ratio(totals.incurred, premium) is not None:
        notes.append("The loss ratio uses figures still under review.")
    named = [s for s in reversed(term.sources) if s.carrier]
    policies = [s for s in reversed(term.sources) if s.policy_number]
    row = TermRow(
        key=term.key, line=term.line, start=term.start, end=term.end,
        carrier=named[0].carrier if named else None,
        policy=policies[0].policy_number if policies else None,
        source=source, sources=tuple(term.sources),
        state=REVIEW if review else STALE if stale else CURRENT,
        age_days=age, stale=stale, claims=tuple(term.claims), totals=totals,
        premium=premium, in_force=in_force, expired=term.end <= request.as_of,
        notes=tuple(notes), overlaps=term.overlaps,
    )
    if not in_force or row.months is None or row.loss_ratio is None:
        return row
    return replace(row, notes=(*notes, f"The premium is for the full term, and the losses are "
                                       f"for {_plural(row.months, 'month')} of it."))


# --------------------------------------------------------------------------
# Years
# --------------------------------------------------------------------------


def _anchor(terms: Sequence[_Term], request: HistoryRequest) -> tuple[_Term, int]:
    """The newest policy year a line is asked for, and the term its dates follow.

    The term in force at ``as_of``; failing that the last one to expire, when
    it expired recently enough that the next has no history to report. A line
    whose last stated term ended long ago is asked for every year since: the
    silence of the file is a question, not evidence that cover stopped.
    """
    in_force = [t for t in terms if t.start <= request.as_of <= t.end]
    if in_force:
        term = max(in_force, key=lambda t: t.start)
        return term, term.start.year
    past = [t for t in terms if t.end < request.as_of]
    term = max(past, key=lambda t: t.end) if past else min(terms, key=lambda t: t.start)
    if past and (request.as_of - term.end).days <= request.max_age_days:
        return term, term.start.year
    year = request.as_of.year
    return term, year if _shift(term.start, year) <= request.as_of else year - 1


def _year_label(start: date | None, end: date | None, year: int) -> str:
    if start is not None and end is not None and end.year == start.year:
        return str(year)
    return f"{year}–{(year + 1) % 100:02d}"


def _expected_span(terms: Sequence[_Term], year: int) -> tuple[date, date] | None:
    """Where a line's term for ``year`` would sit, going by its nearest stated term.

    Used only to see whether another term already covers it and to label it. It
    is never reported as a term.
    """
    if not terms:
        return None
    near = min(terms, key=lambda t: (abs(t.start.year - year), -t.start.year))
    return _shift(near.start, year), _shift(near.end, near.end.year + year - near.start.year)


def _line_gaps(terms: Sequence[_Term]) -> list[Gap]:
    """Stretches between a line's stated terms that none of them covers."""
    gaps: list[Gap] = []
    until: date | None = None
    for term in sorted(terms, key=lambda t: (t.start, t.end)):
        if until is not None and (term.start - until).days > 1:
            gaps.append(Gap(term.line, until, term.start))
        until = term.end if until is None else max(until, term.end)
    return gaps


def _cell(line: str, terms: Sequence[TermRow], currencies: Mapping[int, str]) -> Cell:
    claims = tuple(c for term in terms for c in term.claims)
    totals = total_claims(claims, currencies, [t.source for t in terms if t.unread])
    premium, ratio = _ratio_over(terms, totals)
    notes = list(dict.fromkeys(note for term in terms for note in term.notes))
    if len(terms) > 1:
        notes.insert(0, f"{len(terms)} terms start in this year.")
        if premium is not None and ratio is None:
            notes.append("No loss ratio: not every term has a premium and an incurred total.")
    return Cell(
        line=line, state=next(s for s in _WORST if any(t.state == s for t in terms)),
        terms=tuple(terms), claims=claims, totals=totals,
        premium=premium, loss_ratio=ratio, notes=tuple(notes),
    )


def build_loss_history(account: AccountRollup, request: HistoryRequest) -> LossHistory:
    """Lay a merged account out by policy year and line.

    Every claim the account holds appears once: in the term its own latest run
    states for its date of loss, or in a row of its own when that run states
    no such term, or two.
    """
    lines_by_run = lines_of_runs(account)
    present = set(lines_by_run.values())
    lines = tuple(line for line in LINE_ORDER if line in present)
    documents = {d.document_id: d for d in account.documents}

    drafts = _assemble_terms(account, lines_by_run)
    overlaps = _overlaps(drafts)
    for one, other in overlaps:
        for term, against in ((one, other), (other, one)):
            term.unsettled = term.overlaps = True
            term.notes.append(
                "The same term is stated again under another name that may be the same policy."
                if (term.start, term.end) == (against.start, against.end) else
                f"Overlaps the term {day(against.start)} to {day(against.end)}, "
                f"which may be the same policy.")
    claims = _place_claims(account, lines_by_run, drafts)
    doubled = _twice(claims, {term.key: term for term in drafts})
    claims = [replace(c, twice=doubled[id(c)]) if id(c) in doubled else c for c in claims]
    currencies = {id(c): c.currency or documents[c.source.document_id].currency for c in claims}
    by_key = {term.key: term for term in drafts}
    home: dict[int, str | None] = {}
    for claim in claims:
        home[id(claim.history)] = claim.term_key
        if claim.term_key is not None:
            by_key[claim.term_key].claims.append(claim)
            by_key[claim.term_key].unsettled |= claim.twice is not None

    def elsewhere(term: _Term) -> int:
        """Claims the deciding run lists in this term that are counted in another."""
        source = term.deciding
        return sum(
            1 for history in account.histories
            if home[id(history)] != term.key and any(
                (a.document_id, a.run_id) == (source.document_id, source.run_id)
                and a.term == (term.start, term.end) for a in history.appearances)
        )

    # Which policy years each line is asked for.
    stated = {line: [t for t in drafts if t.line == line] for line in lines}
    termless = {line: [s for s in account.sources if not s.terms
                       and lines_by_run[(s.document_id, s.run_id)] == line] for line in lines}
    asked: dict[str, range] = {}
    for line in lines:
        if line != UNSTATED_LINE and stated[line]:
            newest = _anchor(stated[line], request)[1]
            asked[line] = range(newest - request.lookback_years + 1, newest + 1)
    newest = max((years[-1] for years in asked.values()), default=request.as_of.year)
    for line in lines:
        if line != UNSTATED_LINE and line not in asked:  # runs that print no term at all
            asked[line] = range(newest - request.lookback_years + 1, newest + 1)

    def absent(line: str, year: int) -> tuple[str, str]:
        """The state of a year no stated term of this line starts in, and why."""
        if year not in asked.get(line, ()):
            return NOT_EXPECTED, ""
        span = _expected_span(stated[line], year)
        across = next((t for t in stated[line]
                       if span and t.start <= span[0] and span[1] <= t.end), None)
        if across is not None:
            return NOT_EXPECTED, (f"Covered by the term {day(across.start)} to "
                                  f"{day(across.end)}.")
        if termless[line]:
            return REVIEW, "A run in the file prints no policy term, so it may cover this year."
        note = "No run in the file covers this year."
        if any(t.line == UNSTATED_LINE and t.start.year == year for t in drafts):
            note += " A run that does not state its line has a term in it."
        return MISSING, note

    # A gap no missing year accounts for sits inside the year it starts in.
    missing = {line: [y for y in asked.get(line, ())
                      if not any(t.start.year == y for t in stated[line])
                      and absent(line, y)[0] == MISSING] for line in lines}
    gaps: list[Gap] = []
    for line in lines:
        if line not in asked:
            continue
        for gap in _line_gaps(stated[line]):
            spans = [_expected_span(stated[line], y) for y in missing[line]]
            if gap.end.year < asked[line][0] or any(
                    s and s[0] < gap.end and gap.start < s[1] for s in spans):
                continue
            gaps.append(gap)
            before = max((t for t in stated[line] if t.end == gap.start), key=lambda t: t.start)
            before.unsettled = True
            before.notes.append(f"No run covers {day(gap.start)} to {day(gap.end)}.")

    terms = sorted(
        (_finish_term(term, request, currencies, elsewhere(term)) for term in drafts),
        key=lambda t: (-t.start.toordinal(), LINE_ORDER.index(t.line), t.key),
    )

    years: list[YearRow] = []
    numbers = {t.policy_year for t in terms} | {y for asked_for in asked.values() for y in asked_for}
    for number in sorted(numbers, reverse=True):
        mine = [t for t in terms if t.policy_year == number]
        cells: dict[str, Cell] = {}
        for line in lines:
            held = [t for t in mine if t.line == line]
            if held:
                cells[line] = _cell(line, held, currencies)
            else:
                state, note = absent(line, number)
                cells[line] = Cell(line=line, state=state, notes=(note,) if note else ())
        spans = [(t.start, t.end) for t in mine] or [
            span for line in lines if (span := _expected_span(stated[line], number))]
        within = tuple(c for t in mine for c in t.claims)
        totals = (total_claims(within, currencies, [t.source for t in mine if t.unread])
                  if mine else None)
        premium, ratio = _ratio_over(mine, totals)
        notes = []
        silent = [LINE_SHORT[line] for line, cell in cells.items() if cell.state == MISSING]
        if silent:
            notes.append(f"Leaves out {listed(silent)}: not in the file.")
        notes += [totals.why["incurred"]] if totals and "incurred" in totals.why else []
        years.append(YearRow(
            key=str(number),
            label=_year_label(*(max(spans, key=lambda s: s[1]) if spans else (None, None)), number),
            year=number,
            start=min((t.start for t in mine), default=None),
            end=max((t.end for t in mine), default=None),
            required=any(number in asked_for for asked_for in asked.values()),
            cells=cells, claims=within, totals=totals, premium=premium, loss_ratio=ratio,
            notes=tuple(notes),
        ))
    for stray in (OUTSIDE, UNRESOLVED):
        held = tuple(c for c in claims if c.stray == stray)
        if not held:
            continue
        why = ("The run they are on states no policy term covering the date of loss."
               if stray == OUTSIDE else
               "The date of loss falls in two terms the run states, so which one is not settled.")
        years.append(YearRow(
            key=stray, label=_STRAY_LABELS[stray], year=None, start=None, end=None,
            required=False,
            cells={line: Cell(
                line=line, state=REVIEW, claims=mine, notes=(why,),
                totals=total_claims(mine, currencies),
            ) if (mine := tuple(c for c in held if c.line == line)) else Cell(line, NOT_EXPECTED)
                for line in lines},
            claims=held, totals=total_claims(held, currencies), premium=None, loss_ratio=None,
            notes=(why,),
        ))

    unread = {line: [*(t.source for t in terms if t.line == line and t.unread),
                     *(s for s in termless[line] if not s.claims)] for line in lines}
    line_totals = {line: _line_total(
        [t for t in terms if t.line == line], [c for c in claims if c.line == line],
        currencies, years, [line], unread[line]) for line in lines}
    keys = {term.key for term in terms}
    return LossHistory(
        name=account.name, request=request, lines=lines, years=tuple(years),
        terms=tuple(terms), claims=tuple(claims), line_totals=line_totals,
        account_total=_line_total(terms, claims, currencies, years, lines,
                                  [s for line in lines for s in unread[line]]),
        years_required=sum(1 for year in years if year.required),
        years_complete=sum(1 for year in years if year.complete),
        gaps=tuple(gaps),
        requests=tuple(_requests(request, lines, asked, missing, gaps, termless, terms,
                                 claims, years, account.sources)),
        unused_premiums=tuple(sorted(
            key for key, value in request.premiums.items()
            if value is not None and key not in keys)),
    )


# --------------------------------------------------------------------------
# What to ask the broker for
# --------------------------------------------------------------------------


def _who(line: str, carrier: str | None = None, policy: str | None = None) -> str:
    parts = [LINE_FULL[line]]
    if carrier:
        parts.append(" ".join(carrier.split()))
    if policy:
        parts.append(f"policy {' '.join(policy.split())}")
    return ", ".join(parts)


def _either_side(terms: Sequence[TermRow], line: str, years: Sequence[int]) -> list[str]:
    """The carriers with a stated term before and after every one of these years.

    Empty unless each year has a named carrier on both sides.
    """
    found: dict[str, str] = {}
    mine = [t for t in terms if t.line == line]
    for number in years:
        before = max((t for t in mine if t.policy_year < number), default=None,
                     key=lambda t: t.start)
        after = min((t for t in mine if t.policy_year > number), default=None,
                    key=lambda t: t.start)
        for term in (before, after):
            if term is None or not term.carrier:
                return []
            found.setdefault(_carrier_marks(term.carrier) or term.carrier,
                             " ".join(term.carrier.split()))
    return list(found.values())


def _requests(request: HistoryRequest, lines: Sequence[str], asked: Mapping[str, range],
              missing: Mapping[str, list[int]], gaps: Sequence[Gap],
              termless: Mapping[str, list[Source]], terms: Sequence[TermRow],
              claims: Sequence[HistoryClaim], years: Sequence[YearRow],
              sources: Sequence[Source]) -> list[BrokerRequest]:
    labels = {year.year: year.label for year in years if year.year is not None}
    found: list[BrokerRequest] = []
    for line in lines:
        wanted = missing[line]
        if wanted:
            term = year_spans(wanted, labels.get)
            one = len(wanted) == 1
            writers = _either_side(terms, line, wanted)
            found.append(BrokerRequest(
                id=f"missing:{line}", kind="missing", line=line, term=term, years=tuple(wanted),
                label=f"{LINE_SHORT[line]} {term} loss run{'' if one else 's'}",
                text=(f"{_who(line)}: did {' or '.join(writers)} write {term}? If so please send "
                      f"{'that term' if one else 'those terms'}, currently valued. If not, please "
                      f"name the carrier or confirm no coverage was in force.") if writers else (
                      f"{_who(line)}, policy {'year' if len(wanted) == 1 else 'years'} {term}: "
                      f"please send a currently valued loss run or written confirmation that "
                      f"no coverage was in force."),
            ))
        for gap in (g for g in gaps if g.line == line):
            term = f"{day(gap.start)} to {day(gap.end)}"
            found.append(BrokerRequest(
                id=f"gap:{line}:{gap.start.isoformat()}", kind="missing", line=line, term=term,
                years=(gap.start.year,), label=f"{LINE_SHORT[line]} {term} loss run",
                text=(f"{_who(line)}, {term}: please send a currently valued loss run or "
                      f"written confirmation that no coverage was in force."),
            ))
        for source in termless[line]:
            found.append(BrokerRequest(
                id=f"term:{source.document_id}:{source.run_id or ''}", kind="missing",
                carrier=source.carrier, line=line, policy=source.policy_number, source=source,
                label=f"Terms on the {LINE_SHORT[line]} run"
                      + (f" from {' '.join(source.carrier.split())}" if source.carrier else ""),
                text=(f"{_who(line, source.carrier, source.policy_number)}: the loss run does "
                      f"not print a policy term. Please confirm which terms it covers."),
            ))

    # One line per run that is too old or undated, however many terms it holds.
    aged: dict[tuple[str, str | None, str], list[TermRow]] = {}
    for term in terms:
        if term.policy_year in asked.get(term.line, ()) and (term.stale or term.valued_at is None):
            aged.setdefault((term.source.document_id, term.source.run_id, term.line), []).append(term)
    # The run with claims still open is the one whose figures have moved most.
    for (document_id, run_id, line), held in sorted(
            aged.items(), key=lambda entry: not any(t.totals.open for t in entry[1])):
        held = sorted(held, key=lambda t: t.start)
        first, source = held[0], held[0].source
        label = year_spans((t.policy_year for t in held), labels.get)
        has = (f"the loss run we have is valued {day(source.valuation_date)}"
               if source.valuation_date else "the loss run we have prints no valuation date")
        found.append(BrokerRequest(
            id=f"stale:{document_id}:{run_id or ''}:{line}", kind="stale",
            carrier=first.carrier, line=line, policy=first.policy, term=label,
            years=tuple(dict.fromkeys(t.policy_year for t in held)), source=source,
            label=f"Current {LINE_SHORT[line]} {label} run{'' if len(held) == 1 else 's'}",
            text=(f"{_who(line, first.carrier, first.policy)}, {label}: {has}. Please send one "
                  f"valued on or after {day(request.oldest_valuation)}."),
        ))

    # One line per run that left claims off.
    gone: dict[tuple[str, str | None, str, str | None], list[HistoryClaim]] = {}
    for claim in claims:
        if claim.dropped and claim.omitted_by is not None:
            later = claim.omitted_by
            gone.setdefault((claim.source.document_id, claim.source.run_id,
                             later.document_id, later.run_id), []).append(claim)
    for (old, old_run, new, new_run), held in gone.items():
        first, later = held[0], held[0].omitted_by
        named = [f"{c.history.claim_number}" + (
            f" (loss {day(c.claim.date_of_loss)}"
            + (f", incurred {money(c.claim.incurred_total)}"
               if c.claim.incurred_total is not None else "") + ")") for c in held]
        many = len(held) > 1
        seen_on = (f"the run valued {day(first.source.valuation_date)}"
                   if first.source.valuation_date else "an earlier run with no valuation date")
        gone_from = (f"the one valued {day(later.valuation_date)}"
                     if later.valuation_date else "a later one")
        found.append(BrokerRequest(
            id=f"dropped:{old}:{old_run or ''}:{new}:{new_run or ''}", kind="dropped",
            carrier=first.source.carrier, line=first.line, policy=first.source.policy_number,
            term=", ".join(sorted({labels[c.policy_year] for c in held
                                   if c.policy_year is not None})) or None,
            years=tuple(sorted({c.policy_year for c in held if c.policy_year is not None})),
            source=later, claims=tuple(held),
            label="What happened to " + (listed([c.history.claim_number for c in held])
                                         if len(held) < 4 else
                                         f"{len(held)} {LINE_SHORT[first.line]} claims"),
            text=(f"{_who(first.line, first.source.carrier, first.source.policy_number)}: "
                  f"{'claims' if many else 'claim'} {listed(named)} {'are' if many else 'is'} on "
                  f"{seen_on} but not on {gone_from}. Please ask the carrier whether "
                  f"{'they were' if many else 'it was'} closed, renumbered or left off."),
        ))
    found += _basis_request(sources)
    rank = {"missing": 0, "stale": 1, "dropped": 2, "basis": 3}
    return sorted(found, key=lambda r: rank[r.kind])


def stated_basis(claims: Iterable[Claim]) -> tuple[AlaeTreatment, DeductibleBasis]:
    """What a run's claims all say about expense and the deductible.

    UNKNOWN unless every one says the same thing: half a run stating it is a
    run that does not.
    """
    claims = list(claims)
    alae = {c.alae_treatment for c in claims}
    deductible = {c.deductible_basis for c in claims}
    return (alae.pop() if len(alae) == 1 else AlaeTreatment.UNKNOWN,
            deductible.pop() if len(deductible) == 1 else DeductibleBasis.UNKNOWN)


def expense_in_paid(claims: Iterable[Claim]) -> str | None:
    """How a run's own figures show that its paid total includes expense, or None.

    Only where it prints an expense column and the paid parts add to the paid
    total on every row, one of them with an expense above zero. It says
    nothing of reserves, and it is evidence shown beside the run: the claims
    keep saying the treatment is not stated.
    """
    claims = list(claims)
    parts = [name for name in ("paid_indemnity", "paid_medical", "paid_expense")
             if any(getattr(c, name) is not None for c in claims)]
    if "paid_expense" not in parts or len(parts) < 2 or not any(c.paid_expense for c in claims):
        return None
    for claim in claims:
        amounts = [getattr(claim, name) for name in parts]
        if claim.paid_total is None or None in amounts or sum(amounts) != claim.paid_total:
            return None
    names = listed([name.removeprefix("paid_") for name in parts])
    return (f"Paid {names} add to total paid on "
            f"{'its one row' if len(claims) == 1 else f'all {len(claims)} rows'}.")


def _basis_request(sources: Sequence[Source]) -> list[BrokerRequest]:
    """One question for the account, naming the carriers whose runs do not say."""
    alae: dict[str, None] = {}
    deductible: dict[str, None] = {}
    for source in sources:
        who = " ".join((source.carrier or source.source_filename).split())
        says_alae, says_deductible = stated_basis(source.claims)
        if says_alae is AlaeTreatment.UNKNOWN and expense_in_paid(source.claims) is None:
            alae[who] = None
        if says_deductible is DeductibleBasis.UNKNOWN:
            deductible[who] = None
    expense, net = ("the amounts include allocated loss adjustment expense (ALAE)",
                    "the amounts are gross or net of the deductible")
    if list(alae) == list(deductible):
        asks = [(alae, f"{expense}, and whether they are gross or net of the deductible")]
    elif alae and set(alae) < set(deductible):
        asks = [(deductible, f"{net}, and for {listed(list(alae))} whether they include "
                             f"allocated loss adjustment expense (ALAE)")]
    else:
        asks = [(alae, expense), (deductible, net)]
    said = [f"{listed(list(who))}: please confirm whether {what}." for who, what in asks if who]
    if not said:
        return []
    named = {" ".join(s.carrier.split()) for s in sources if s.carrier}
    return [BrokerRequest(
        id="basis", kind="basis", text=" ".join(said),
        label=("ALAE and deductible basis" if alae and deductible else
               "ALAE basis" if alae else "Deductible basis"),
        carrier=", ".join(who for who in {**alae, **deductible} if who in named) or None)]


#: Words that make a sender's display name a business or a mailbox, not a person.
_NOT_A_PERSON = _COMPANY_WORDS | frozenset(
    "AGENCY AGENCIES AND ASSOCIATES BROKERAGE BROKERS BROKER CLIENT COMMERCIAL DESK LINES "
    "MAIL OFFICE PARTNERS REPLY RISK SERVICE SERVICES SOLUTIONS SUBMISSIONS SUPPORT TEAM "
    "UNDERWRITING".split())


def first_name(sender: str | None) -> str | None:
    """The sender's first name, where the email gives a person's name. Never guessed."""
    said = " ".join(parseaddr(sender or "")[0].split())
    last, comma, first = said.partition(",")
    words = said.split() if not comma else [*first.split(), *last.split()]
    if not 2 <= len(words) <= 4 or any(
            not re.fullmatch(r"[^\W\d_](?:[^\W\d_]|['\u2019.-])*", word) or word.upper() in _NOT_A_PERSON
            for word in words):
        return None
    name = words[0]
    if len(name) < 2 or "." in name:  # an initial or a title
        return None
    return name.title() if name.isupper() else name


def request_message(insured: str | None, requests: Sequence[BrokerRequest],
                    name: str | None = None) -> str:
    """The list as a message to paste into a reply. Empty when nothing is needed."""
    if not requests:
        return ""
    whose = f" for {' '.join(insured.split())}" if insured else ""
    items = "\n\n".join(f"{n}. {' '.join(r.text.split())}"
                        for n, r in enumerate(requests, start=1))
    return (f"Hello{f' {name}' if name else ''},\n\nThank you for the submission{whose}. To "
            f"complete the loss history, could you please help with the following:\n\n{items}"
            f"\n\nThank you.")
