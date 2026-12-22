"""The account workspace as one JSON-ready view, and answers to what it asks.

``build_view`` puts three readings of one account side by side -- what arrived
(``core.submission``), the merged history (``core.loss_history``) and the open
questions -- in the shape ``docs/account-workspace.md`` fixes for the screen.
The screen draws it and holds no rules of its own.

Nothing here decides trust. A document's status is
``core.review.canonical_status``, the submission's is
``core.submission.summarise_submission``; the workspace may hold an account
back further because a year is missing or a run is old, and never lets one
through that those do not.

A packet can hold two insureds' runs. Each run goes to the account of the insured
it names (``_by_insured``), exactly as if it had arrived in a file of its own.

One question is one item. A run that does not tie usually raises several
findings about the same figure, so they are merged into the item for that run
and every one of them is kept in its ``findings``.
"""

from __future__ import annotations

import base64
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from core.account import UNNAMED_ACCOUNT, AccountRollup, build_accounts
from core.eml_intake import REASON_UNSUPPORTED
from core.loss_history import (
    LINE_SHORT,
    MISSING,
    OUTSIDE,
    TWICE,
    UNRESOLVED,
    UNSTATED_LINE,
    BrokerRequest,
    Cell,
    HistoryClaim,
    HistoryRequest,
    LineTotal,
    LossHistory,
    TermRow,
    Totals,
    build_loss_history,
    day,
    expense_in_paid,
    first_name,
    lines_of_runs,
    listed,
    money,
    request_message,
    stated_basis,
    year_spans,
)
from core.normalize import parse_money
from core.review import blocks_trust, canonical_run_status, canonical_status
from core.schema import (
    AlaeTreatment,
    Claim,
    DeductibleBasis,
    DocumentStatus,
    Finding,
    FindingCategory,
    FindingScope,
    LossRunDocument,
    RawRow,
    SourceMethod,
)
from core.submission import (
    Attachment,
    IntakeOutcome,
    ProcessingState,
    Submission,
    status_label,
    summarise_submission,
)

BLOCKING, ASK, WATCH = "blocking", "ask", "watch"
_LEVELS = (BLOCKING, ASK, WATCH)
#: The order to deal with them in: figures that do not tie, then what else stops
#: the account being used, then what to ask for, then what to know. A file that is
#: not a format loss runs come in is last, though it too waits for a decision.
_KINDS = ("mismatch", "", "missing", "stale", "dropped", "development", "finding", "basis")
_OTHER_FILE = "file:"

#: Which finding names a run's item when it raised several: the check against
#: the carrier's own total first, then pages and rows not accounted for.
_RULE_ORDER = ("R-04", "R-25", "R-05", "R-01", "R-02", "R-03", "R-22", "R-20", "R-28",
               "R-23", "R-29", "R-19", "R-06", "R-21", "R-26", "R-27", "R-11", "R-12",
               "R-07", "R-15")
#: Checks of one claim's own figures against each other.
_CLAIM_ARITHMETIC = ("R-01", "R-02", "R-03")
_TOTAL_ORDER = ("incurred_total", "paid_total", "reserve_total", "recovery_total")

_FINDING_TITLES = {
    "R-04": "does not tie to the carrier's total",
    "R-25": "does not tie to the carrier's subtotal",
    "R-05": "does not match the carrier's claim count",
    "R-01": "has a claim that does not add up",
    "R-02": "has a claim that does not add up",
    "R-03": "has a claim that does not add up",
    "R-06": "prints no valuation date",
    "R-07": "has a claim with a required value missing",
    "R-11": "lists a claim number twice",
    "R-12": "lists a claim number twice",
    "R-15": "has a value that could not be read",
    "R-19": "may have rows that were not read",
    "R-20": "gave no claims",
    "R-21": "has a column whose meaning is not settled",
    "R-22": "has a page that was not fully read",
    "R-23": "has amounts no claim could take",
    "R-26": "has a printed total that could not be read",
    "R-27": "has claim counts that could not be checked",
    "R-28": "may not be the whole report",
    "R-29": "has rows that may be claims",
}


# --------------------------------------------------------------------------
# Small conversions
# --------------------------------------------------------------------------


def _amount(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def _plain(value: Any) -> str | None:
    """A finding's expected or actual value, or a claim's field, as text."""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal):
        return _amount(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(getattr(value, "value", value))


def _field(name: str) -> str:
    return name.replace("_", " ")


def _sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    return text[0].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")


def _join(notes: Sequence[str]) -> str | None:
    return " ".join(dict.fromkeys(note for note in notes if note)) or None


def email_day(submission: Submission | None) -> date | None:
    """The day the email says it was sent, in the sender's own time zone."""
    return submission.email_date.date() if submission and submission.email_date else None


def default_request(submission: Submission | None = None, **settings: Any) -> HistoryRequest:
    """The questions asked by default: five years, ninety days, as of the email."""
    settings.setdefault("as_of", email_day(submission) or date.today())
    return HistoryRequest(**settings)


def parse_premium(text: Any) -> Decimal | None:
    """A typed premium. Blank clears it; anything unclear is refused, not guessed."""
    if text is None or not str(text).strip():
        return None
    parsed = parse_money(str(text), "us")
    if parsed.value is None:
        raise ValueError("Enter the premium as an amount, such as 48,500.")
    if parsed.value < 0:
        raise ValueError("A premium cannot be negative.")
    return parsed.value


# --------------------------------------------------------------------------
# What the carrier printed as its total
# --------------------------------------------------------------------------


def _printed_rows(result: Any, field: str, run: Any = None) -> list[RawRow]:
    """The printed total rows that state every total the document was read with.

    A subtotal can repeat one figure of the report total; a row that carries
    all of them is the row the totals came from. Several such rows are all
    returned, and the caller must not choose between them.
    """
    document = result.document
    facts = run or document
    wanted = {name: value for name, value in facts.printed_totals.items() if value is not None}
    if field not in wanted:
        return []
    found = []
    for table in getattr(result, "tables", None) or ():
        for row in table.total_rows:
            if run is not None and not run.holds(row.page):
                continue
            read = {abs(value) for cell in row.cells
                    if (value := parse_money(cell, document.locale_hint).value) is not None}
            if all(abs(value) in read for value in wanted.values()):
                found.append(row)
    return found


def _tie(result: Any) -> dict[str, Any] | None:
    """The carrier's printed total beside ours. None when it printed none.

    Whether the two agree is rule R-04's answer, tolerance included, not a
    comparison made again here.
    """
    document = result.document
    failed = {(f.run_id, f.field): f for f in result.reconciliation.findings
              if f.rule_id == "R-04"}
    options = []
    for run in (document.runs if document.is_packet else [None]):
        facts = run or document
        claims = document.run_claims(run) if run else document.claims
        for field, printed in facts.printed_totals.items():
            if printed is None:
                continue
            finding = failed.get((run.run_id if run else None, field)) or failed.get((None, field))
            extracted = sum((value for claim in claims
                             if (value := getattr(claim, field, None)) is not None), Decimal("0"))
            rank = _TOTAL_ORDER.index(field) if field in _TOTAL_ORDER else len(_TOTAL_ORDER)
            options.append(((finding is None, rank, field), run, field, printed, extracted, finding))
    if not options:
        return None
    _, run, field, printed, extracted, finding = min(options, key=lambda option: option[0])
    pages = {row.page for row in _printed_rows(result, field, run)}
    return {
        "field": field, "printed": _amount(printed), "extracted": _amount(extracted),
        "delta": _amount(extracted - printed), "ties": finding is None,
        "page": pages.pop() if len(pages) == 1 else None,
    }


# --------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------


def _agreed(values: Sequence[Any]) -> str | None:
    """What every run states, or each different answer, in order."""
    return ", ".join(dict.fromkeys(str(value) for value in values if value)) or None


def _method(document: LossRunDocument) -> str:
    if document.claims and all((c.read_method or c.source_method) is SourceMethod.SHEET
                               for c in document.claims):
        return "sheet"
    return document.extraction_method.value


NOT_STATED = "not stated"
EXPENSE_IN_PAID = "paid expense included"


def _basis(document: LossRunDocument) -> dict[str, str | None]:
    """What the document says of its basis, or what its own columns show of it."""
    alae, deductible = stated_basis(document.claims)
    said, evidence = alae.value, None
    if alae is AlaeTreatment.UNKNOWN:
        runs = ([document.run_claims(run) for run in document.runs] if document.is_packet
                else [document.claims])
        shown = [expense_in_paid(claims) for claims in runs]
        said, evidence = ((EXPENSE_IN_PAID, " ".join(dict.fromkeys(shown)))
                          if shown and all(shown) else (NOT_STATED, None))
    return {"alae": said, "alae_evidence": evidence,
            "deductible": NOT_STATED if deductible is DeductibleBasis.UNKNOWN
            else deductible.value}


def _recovery_column(document: LossRunDocument) -> str | None:
    """What the carrier calls the column its recoveries were read from."""
    named = {" ".join(record.source_header_raw.split()) for record in document.column_mapping
             if record.canonical_field == "recovery_total"} - {""}
    return named.pop() if len(named) == 1 else None


def _document(attachment: Attachment, result: Any | None, request: HistoryRequest) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": attachment.document_id or attachment.attachment_id,
        "attachment_id": attachment.attachment_id,
        "position": attachment.position,
        "filename": attachment.display_filename,
        "sha256": attachment.sha256,
        "outcome": attachment.outcome.value,
        "reason": attachment.reason or attachment.processing_reason or None,
        "set_aside": attachment.set_aside,
        "status": "not_read", "carrier": None, "line": None, "policy": None, "terms": [],
        "valued_at": None, "age_days": None, "current": None, "method": None, "pages": None,
        "runs": 0, "claims": 0, "tie": None, "basis": None,
        "recovery_column": None, "blocking": 0,
    }
    if result is None:
        return entry
    document = result.document
    status = canonical_status(result.reconciliation, needs_mapping=result.needs_mapping)
    runs = document.runs if document.is_packet else [document]
    terms = ([(run.policy_period_start, run.policy_period_end) for run in document.runs
              if run.policy_period_start and run.policy_period_end]
             if document.is_packet else document.policy_periods)
    # A packet is only as current as its oldest run, and one undated run
    # leaves the question open.
    dates = [run.valuation_date for run in runs]
    valued = min(dates) if dates and None not in dates else None
    age = (request.as_of - valued).days if valued else None
    entry.update({
        "status": ("mapping" if result.needs_mapping
                   else "clean" if status is DocumentStatus.CLEAN else "needs_review"),
        "carrier": _agreed([run.carrier for run in runs]),
        "line": _agreed([run.line_of_business.value for run in runs if run.line_of_business]),
        "policy": _agreed([run.policy_number for run in runs]),
        "terms": [[_iso(start), _iso(end)] for start, end in sorted(set(terms))],
        "valued_at": _iso(valued), "age_days": age,
        "current": None if age is None else 0 <= age <= request.max_age_days,
        "method": _method(document), "pages": document.page_count,
        "runs": len(runs), "claims": len(document.claims), "tie": _tie(result),
        "basis": _basis(document), "recovery_column": _recovery_column(document),
        "blocking": sum(1 for f in result.reconciliation.findings if blocks_trust(f)),
    })
    return entry


# --------------------------------------------------------------------------
# Years and claims
# --------------------------------------------------------------------------


def _figures(totals: Totals | None) -> dict[str, Any]:
    if totals is None:
        return dict.fromkeys(("claims", "open", "paid", "reserve", "recovery", "incurred",
                              "recovery_note"))
    return {"claims": totals.claims, "open": totals.open, "paid": _amount(totals.paid),
            "reserve": _amount(totals.reserve), "recovery": _amount(totals.recovery),
            "incurred": _amount(totals.incurred), "recovery_note": totals.why.get("recovery")}


def _ratio(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.1f}"


def _term_facts(terms: Sequence[TermRow], claims: Sequence[HistoryClaim],
                suspects: set[tuple[str, str]]) -> dict[str, Any]:
    """What a cell, or one term of it, says beyond its sums."""
    gone = [c.claim.incurred_total for c in claims if c.dropped]
    return {
        "in_force": any(t.in_force for t in terms),
        "months": terms[0].months if len(terms) == 1 else None,
        "suspect": any((c.source.document_id, c.claim.row_id) in suspects for c in claims),
        "dropped_count": len(gone),
        "dropped_incurred": (_amount(sum(gone, Decimal("0"))) if gone and None not in gone
                             else None),
        "corrected": sum(1 for c in claims if c.changed),
    }


def _cell(cell: Cell, suspects: set[tuple[str, str]]) -> dict[str, Any]:
    terms = cell.terms
    one = terms[0] if len(terms) == 1 else None
    dated = [t for t in terms if t.valued_at is not None]
    oldest = (min(dated, key=lambda t: t.valued_at)
              if dated and len(dated) == len(terms) else None)
    return {
        "state": cell.state,
        "term_key": one.key if one else None,
        "carrier": _agreed([t.carrier for t in terms]),
        "policy": _agreed([t.policy for t in terms]),
        "start": _iso(min((t.start for t in terms), default=None)),
        "end": _iso(max((t.end for t in terms), default=None)),
        "valued_at": _iso(oldest.valued_at) if oldest else None,
        "age_days": oldest.age_days if oldest else None,
        **_figures(cell.totals), "largest": _amount(cell.totals.largest) if cell.totals else None,
        "premium": _amount(cell.premium), "loss_ratio": _ratio(cell.loss_ratio),
        **_term_facts(terms, cell.claims, suspects),
        "note": _join(cell.notes),
        "document_ids": list(dict.fromkeys(
            [s.document_id for t in terms for s in reversed(t.sources)]
            + [c.source.document_id for c in cell.claims])),
        # A year can hold two terms (a carrier change, a second policy); each
        # takes its own premium, so each is named.
        "terms": [{"term_key": t.key, "state": t.state, "carrier": t.carrier, "policy": t.policy,
                   "start": _iso(t.start), "end": _iso(t.end), "valued_at": _iso(t.valued_at),
                   "age_days": t.age_days, **_figures(t.totals),
                   "largest": _amount(t.totals.largest), "premium": _amount(t.premium),
                   "loss_ratio": _ratio(t.loss_ratio), **_term_facts([t], t.claims, suspects),
                   "note": _join(t.notes)}
                  for t in terms],
    }


def _suspects(attention: Sequence[Mapping[str, Any]]) -> set[tuple[str, str]]:
    """The rows an open mismatch points at. One that names no claim adds none."""
    found = set()
    for item in attention:
        if item["kind"] != "mismatch":
            continue
        rows = [item["claim_row_id"]]
        if item["rule"] in _CLAIM_ARITHMETIC:  # the item leads with one; each is its own
            rows += [f["claim_row_id"] for f in item["findings"]
                     if f["blocks"] and f["rule"] in _CLAIM_ARITHMETIC]
        found |= {(item["document_id"], row) for row in rows if row}
    return found


def _line_total(total: LineTotal | None, withheld: str | None) -> dict[str, Any]:
    """The totals row under a line. Withheld whole where the account's total is."""
    money = total if total and not withheld else None
    sums = money.totals if money else None
    return {
        "claims": (total.totals.claims or 0) if total else 0,
        "open": (total.totals.open or 0) if total else 0,
        **{name: _amount(getattr(sums, name)) if sums else None
           for name in ("paid", "reserve", "recovery", "incurred", "largest")},
        "latest_runs_incurred": _amount(money.latest_runs_incurred) if money else None,
        "dropped_incurred": _amount(money.dropped_incurred) if money else None,
        "dropped_count": total.dropped_count if total else 0,
        "confirmed": bool(money and money.confirmed),
        "totals_final": bool(money and money.final),
        "premium_expired": _amount(money.premium) if money else None,
        "incurred_expired": _amount(money.incurred) if money else None,
        "loss_ratio_expired": _ratio(money.loss_ratio) if money else None,
        "note": withheld or (total.note if total else None) or None,
    }


def _large_claims(history: LossHistory) -> list[dict[str, Any]]:
    """Claims at or over the large-loss line, biggest first, and how each has moved."""
    large = [c for c in history.claims if c.claim.incurred_total is not None
             and c.claim.incurred_total >= history.request.large_loss]
    found = []
    for item in sorted(large, key=lambda c: c.claim.incurred_total, reverse=True):
        first = item.history.appearances[0]
        found.append({
            "document_id": item.source.document_id, "row_id": item.claim.row_id,
            "movement": {"from": _amount(first.claim.incurred_total),
                         "to": _amount(item.claim.incurred_total),
                         "delta": _amount(item.development),
                         "since": _iso(first.valuation_date)} if item.development else None})
    return found


def _years(history: LossHistory, suspects: set[tuple[str, str]]) -> list[dict[str, Any]]:
    return [{
        "key": year.key, "label": year.label, "start": _iso(year.start), "end": _iso(year.end),
        "cells": {line: _cell(cell, suspects) for line, cell in year.cells.items()},
        **_figures(year.totals),
        "largest": _amount(year.totals.largest) if year.totals else None,
        "premium": _amount(year.premium), "loss_ratio": _ratio(year.loss_ratio),
        "note": _join(year.notes),
    } for year in history.years]


def _shown(claim: Claim, field: str) -> str:
    """One value of a claim as a sentence writes it."""
    value = getattr(claim, field)
    if isinstance(value, Decimal):
        return money(value)
    if isinstance(value, date):
        return day(value)
    return "not printed" if value is None else str(
        getattr(value, "value", value)).lower().replace("_", " ")


def _claim_note(item: HistoryClaim) -> str | None:
    notes = []
    if item.history.uncertain:
        notes.append(_sentence(item.history.uncertain))
    elif item.twice:
        notes.append(_sentence(f"May be counted twice: {TWICE[item.twice]}"))
    elif not item.history.trusted:
        notes.append("Read from a run that needs review.")
    if item.dropped:
        later = item.omitted_by
        notes.append(f"Not on the run valued {day(later.valuation_date)}."
                     if later and later.valuation_date else "Not on a later run.")
    latest = item.history.appearances[-1]
    rows = sum(1 for a in item.history.appearances
               if (a.document_id, a.run_id) == (latest.document_id, latest.run_id))
    if rows > 1:
        notes.append(f"Printed on {rows} rows of one run and counted once.")
    for dispute in item.disputed:
        notes.append(f"{dispute.source.source_filename}, valued the same day, "
                     + ("does not list it." if dispute.claim is None else
                        f"has {_field(dispute.field)} {_shown(dispute.claim, dispute.field)}."))
    if item.stray == OUTSIDE:
        notes.append("No date of loss." if item.claim.date_of_loss is None
                     else "Its run states no policy term covering the date of loss.")
    elif item.stray == UNRESOLVED:
        notes.append("The date of loss falls in two stated terms.")
    return _join(notes)


def _claim(item: HistoryClaim) -> dict[str, Any]:
    claim, source = item.claim, item.source
    return {
        "row_id": claim.row_id, "document_id": source.document_id, "run_id": source.run_id,
        "number": claim.claim_number, "line": item.line, "carrier": source.carrier,
        "policy": source.policy_number, "year": item.year_key,
        "date_of_loss": _iso(claim.date_of_loss), "date_reported": _iso(claim.date_reported),
        "status": claim.claim_status.value, "description": claim.loss_description,
        "claimant": claim.claimant_name,
        "paid": _amount(claim.paid_total), "reserve": _amount(claim.reserve_total),
        "recovery": _amount(claim.recovery_total), "incurred": _amount(claim.incurred_total),
        "paid_indemnity": _amount(claim.paid_indemnity),
        "paid_medical": _amount(claim.paid_medical), "paid_expense": _amount(claim.paid_expense),
        "valued_at": _iso(item.history.valued_at),
        "history": [{"valued_at": _iso(a.valuation_date),
                     "incurred": _amount(a.claim.incurred_total),
                     "document_id": a.document_id} for a in item.history.appearances],
        "development": _amount(item.development),
        "page": claim.source_page,
        "method": (SourceMethod.MANUAL if claim.source_method is SourceMethod.MANUAL
                   and claim.read_method is None
                   else claim.read_method or claim.source_method).value,
        "trusted": item.trusted, "note": _claim_note(item), "dropped": item.dropped,
        "edits": {name: {"from": _plain(claim.original_values.get(name)),
                         "to": _plain(getattr(claim, name, None))}
                  for name in item.changed},
    }


# --------------------------------------------------------------------------
# Attention
# --------------------------------------------------------------------------


def _item(id: str, kind: str, level: str, title: str, detail: str | None = None,
          **facts: Any) -> dict[str, Any]:
    item = {"id": id, "kind": kind, "level": level, "title": title, "detail": detail or None,
            "document_id": None, "attachment_id": None, "claim_row_id": None, "field": None,
            "expected": None, "actual": None, "delta": None, "proof": None, "page": None,
            "rule": None, "request_id": None, "findings": []}
    item.update(facts)
    return item


def _ours(message: str) -> str:
    """A rule's sentence, saying whose reading a figure is.

    The rules compare what was read, and write "the document shows" of it. When
    the reading is what is wrong, the document shows something else.
    """
    return message.replace("the document shows", "we read")


def _finding(document: LossRunDocument, finding: Finding) -> dict[str, Any]:
    return {
        "document_id": document.document_id, "run_id": finding.run_id,
        "rule": finding.rule_id, "severity": finding.severity.value,
        "blocks": blocks_trust(finding),
        "reviewed": document.review_log.is_resolved(finding),
        "message": _ours(finding.message), "claim_number": finding.claim_number,
        "claim_row_id": finding.subject if finding.scope is FindingScope.CLAIM else None,
        "field": finding.field, "expected": _plain(finding.expected),
        "actual": _plain(finding.actual), "delta": _plain(finding.delta), "page": finding.page,
    }


def order_attention(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What does not tie, what else blocks, what to ask the broker, what to watch."""
    def place(item: Mapping[str, Any]) -> tuple[int, int]:
        if item["id"].startswith(_OTHER_FILE):
            return len(_KINDS), 0
        kind = item["kind"]
        if kind not in _KINDS or (kind == "finding" and item["level"] == BLOCKING):
            kind = "" if item["level"] != WATCH else "finding"
        return _KINDS.index(kind), _LEVELS.index(item["level"])

    return [dict(item) for item in sorted(items, key=place)]


def _primary(findings: Sequence[Finding]) -> Finding:
    def rank(finding: Finding) -> tuple:
        rule = (_RULE_ORDER.index(finding.rule_id) if finding.rule_id in _RULE_ORDER
                else len(_RULE_ORDER))
        field = (_TOTAL_ORDER.index(finding.field) if finding.field in _TOTAL_ORDER
                 else len(_TOTAL_ORDER))
        return rule, field

    return min(findings, key=rank)


def _suspect(primary: Finding, findings: Sequence[Finding]) -> Finding | None:
    """The one claim whose own arithmetic is out by exactly the document's difference.

    Two independent checks naming one amount is evidence. A claim that merely
    looks large is not, and none is named without it.
    """
    if primary.rule_id not in ("R-04", "R-25") or not primary.delta:
        return None
    rows = {f.subject: f for f in findings
            if f.scope is FindingScope.CLAIM and f.category is FindingCategory.FINANCIAL
            and f.delta is not None and abs(f.delta) == abs(primary.delta)}
    return next(iter(rows.values())) if len(rows) == 1 else None


def _proof(document: LossRunDocument, finding: Finding | None) -> str | None:
    """A claim's own figures worked out beside the incurred we read for it."""
    if finding is None or finding.rule_id != "R-01":
        return None
    claim = next((c for c in document.claims if c.row_id == finding.subject), None)
    if claim is None or claim.paid_total is None or claim.incurred_total is None:
        return None
    worked = f"Paid {money(claim.paid_total)}"
    total = claim.paid_total
    if claim.reserve_total is not None:
        worked += f" + reserve {money(claim.reserve_total)}"
        total += claim.reserve_total
    if claim.recovery_total is not None:
        worked += f" \u2212 recovery {money(claim.recovery_total)}"
        total -= claim.recovery_total
    if total != finding.expected:  # the rule worked it from other figures
        return None
    return f"{worked} = {money(total)}. We read {money(claim.incurred_total)}."


def _run_item(document: LossRunDocument, name: str, run_id: str | None,
              findings: Sequence[Finding]) -> dict[str, Any]:
    """One item for everything a run raised that stops it being used."""
    item_id = f"run:{document.document_id}:{run_id or ''}"
    blocking = [f for f in findings if blocks_trust(f)]
    raised = [_finding(document, f) for f in (*blocking, *(f for f in findings
                                                           if f not in blocking))]
    if not blocking:
        return _item(item_id, "finding", BLOCKING, f"{name} needs review",
                     "Its reconciliation did not come back clean.",
                     document_id=document.document_id, findings=raised)
    primary = _primary(blocking)
    kind = "mismatch" if primary.category is FindingCategory.FINANCIAL else "finding"
    title = f"{name} {_FINDING_TITLES.get(primary.rule_id, 'needs review')}"
    row = primary.subject if primary.scope is FindingScope.CLAIM else None
    explained, arithmetic = {id(primary)}, primary
    if primary.rule_id in ("R-04", "R-25"):
        over = "over" if primary.delta > 0 else "under"
        detail = (f"Our {_field(primary.field)} adds to {money(primary.actual)}; the carrier "
                  f"prints {money(primary.expected)}. We are {money(abs(primary.delta))} {over}.")
        suspect = _suspect(primary, blocking)
        if suspect is not None:
            row = suspect.subject
            explained.add(id(suspect))
            arithmetic = suspect
            detail += (f" Claim {suspect.claim_number}"
                       + (f" on page {suspect.page}" if suspect.page else "")
                       + " is out by the same amount"
                       + (f": we read {money(suspect.actual)}."
                          if isinstance(suspect.actual, Decimal) else "."))
    else:
        detail = _ours(primary.message)
        if primary.scope is FindingScope.CLAIM:
            detail = f"Claim {primary.claim_number}: {detail}"
    rest = [f for f in blocking if id(f) not in explained]
    if rest:
        detail += (f" {len(rest)} more check{'' if len(rest) == 1 else 's'} on this run "
                   f"{'is' if len(rest) == 1 else 'are'} open.")
    page = primary.page
    if page is None and row is not None:
        page = next((c.source_page for c in document.claims if c.row_id == row), None)
    return _item(item_id, kind, BLOCKING, title, detail, document_id=document.document_id,
                 claim_row_id=row, field=primary.field, expected=_plain(primary.expected),
                 actual=_plain(primary.actual), delta=_plain(primary.delta), page=page,
                 proof=_proof(document, arithmetic), rule=primary.rule_id, findings=raised)


def _run_names(accounts: Sequence[AccountRollup]) -> dict[tuple[str, str | None], str]:
    """How each run is called in a title: its line, told apart by date where two share it."""
    lines = {key: line for account in accounts for key, line in lines_of_runs(account).items()}
    sources = [source for account in accounts for source in account.sources]
    names: dict[tuple[str, str | None], str] = {}
    for source in sources:
        key = (source.document_id, source.run_id)
        same = [s for s in sources if lines[(s.document_id, s.run_id)] == lines[key]]
        if lines[key] == UNSTATED_LINE:
            names[key] = source.source_filename + (f" {source.run_id}" if source.run_id else "")
        elif len(same) == 1:
            names[key] = LINE_SHORT[lines[key]]
        else:
            names[key] = LINE_SHORT[lines[key]] + (
                f" valued {day(source.valuation_date)}" if source.valuation_date
                else f" ({source.source_filename})")
    return names


def _result_items(result: Any, names: Mapping[tuple[str, str | None], str]) -> list[dict[str, Any]]:
    document, reconciliation = result.document, result.reconciliation
    key = document.document_id
    if result.needs_mapping:
        return [_item(f"map:{key}", "finding", BLOCKING,
                      f"{document.source_filename} needs its columns matched",
                      "Its claims are not in the history until the columns are confirmed.",
                      document_id=key,
                      findings=[_finding(document, f) for f in reconciliation.findings])]
    if canonical_status(reconciliation) is DocumentStatus.CLEAN:
        return []
    if not document.is_packet:
        return [_run_item(document, names.get((key, None), document.source_filename), None,
                          reconciliation.findings)]
    items = []
    shared = [f for f in reconciliation.findings if f.run_id is None]
    if any(blocks_trust(f) for f in shared):
        items.append(_run_item(document, document.source_filename, None, shared))
    for run in document.runs:
        own = [f for f in reconciliation.findings if f.run_id == run.run_id]
        if canonical_run_status(reconciliation, run.run_id) is DocumentStatus.CLEAN:
            continue
        if items and not any(blocks_trust(f) for f in own) and (
                reconciliation.run_status.get(run.run_id) is DocumentStatus.CLEAN):
            continue  # held back only by what the packet's own item says
        items.append(_run_item(document, names.get((key, run.run_id), run.run_id), run.run_id, own))
    if not items:
        items.append(_run_item(document, document.source_filename, None, reconciliation.findings))
    return items


def _intake_items(submission: Submission, results: Mapping[str, Any]) -> list[dict[str, Any]]:
    items = []
    if not submission.inventory_complete or submission.intake_problems:
        items.append(_item(
            "intake", "attachment", BLOCKING, "The email could not be read completely",
            _join([*map(_sentence, submission.intake_problems),
                   "Some attachments may not be listed."])))
    for a in submission.attachments:
        facts = {"attachment_id": a.attachment_id, "document_id": a.document_id}
        if a.set_aside or a.outcome is IntakeOutcome.DUPLICATE:
            continue
        if a.outcome is IntakeOutcome.REJECTED and a.reason == REASON_UNSUPPORTED:
            items.append(_item(
                f"{_OTHER_FILE}{a.attachment_id}", "attachment", BLOCKING,
                f"{a.display_filename} not reviewed",
                _join([a.reason, "Set it aside if it is not a loss run."]), **facts))
        elif a.outcome in (IntakeOutcome.REJECTED, IntakeOutcome.FAILED):
            items.append(_item(
                f"attachment:{a.attachment_id}", "attachment", BLOCKING,
                f"{a.display_filename} was not read",
                _join([a.reason, "Set it aside if it is not a loss run."]), **facts))
        elif a.processing is not ProcessingState.PROCESSED:
            items.append(_item(
                f"attachment:{a.attachment_id}", "attachment", BLOCKING,
                f"{a.display_filename} was not read",
                a.processing_reason or "It has not been processed yet.", **facts))
        elif a.document_id not in results:
            items.append(_item(
                f"attachment:{a.attachment_id}", "attachment", BLOCKING,
                f"{a.display_filename} is no longer open here",
                "It was read, and has since been removed from this session.", **facts))
    return items


def _identity_items(history: LossHistory, account: AccountRollup,
                    others: Sequence[AccountRollup]) -> list[dict[str, Any]]:
    items = []
    if others:
        named = [a.name for a in (account, *others) if a.name != UNNAMED_ACCOUNT]
        unnamed = sum(len(a.documents) for a in (account, *others) if a.name == UNNAMED_ACCOUNT)
        away = sum(len(a.histories) for a in others)
        shared = list(dict.fromkeys(
            d.source_filename for a in others for d in a.documents if isinstance(d, _Part)))
        first = others[0].documents[0]
        title = (f"The loss runs name {len(named)} insureds" if len(named) > 1 else
                 f"{unnamed} loss run{' does' if unnamed == 1 else 's do'} not name the insured")
        items.append(_item(
            "identity:insured", "identity", BLOCKING, title,
            _join([f"Named: {listed(named)}." if len(named) > 1 else None,
                   f"{listed(shared)} {'holds' if len(shared) == 1 else 'hold'} loss runs of "
                   f"more than one." if shared and len(named) > 1 else None,
                   f"Only {account.name} is in the history; {away} other "
                   f"claim{' is' if away == 1 else 's are'} listed and not counted."
                   if account.name != UNNAMED_ACCOUNT else
                   f"{away} other claim{' is' if away == 1 else 's are'} listed and not counted."]),
            document_id=first.document_id,
            page=min((page for run in first.runs for page in run.pages), default=None)
            if isinstance(first, _Part) else None))
    elif account.name == UNNAMED_ACCOUNT:
        items.append(_item(
            "identity:insured", "identity", BLOCKING, "No loss run names the insured",
            "Confirm whose loss history this is before using the figures."))
    unsure = [c for c in history.claims if c.history.uncertain]
    if unsure:
        numbers = list(dict.fromkeys(c.history.claim_number for c in unsure))
        items.append(_item(
            "identity:claims", "identity", BLOCKING,
            f"{len(numbers)} claim number{'' if len(numbers) == 1 else 's'} may be counted twice",
            f"{listed(numbers)}: a run does not print its carrier or policy, so one claim "
            f"cannot be told from two that share a number.",
            document_id=unsure[-1].source.document_id, claim_row_id=unsure[-1].claim.row_id))
    items += _twice_items(history) + _dispute_items(history)
    # Where the two terms also share a claim, the item above has said it.
    twice = {c.term_key for c in history.claims if c.twice}
    overlapping = [t for t in history.terms if t.overlaps and t.key not in twice]
    if overlapping:
        first = overlapping[0]
        items.append(_item(
            "identity:terms", "identity", BLOCKING,
            f"{LINE_SHORT[first.line]} has policy terms that overlap",
            _join([f"{LINE_SHORT[t.line]} {day(t.start)} to {day(t.end)}"
                   + (f", {t.policy}." if t.policy else ".") for t in overlapping]
                  + ["They may be one policy printed two ways."]),
            document_id=first.source.document_id))
    for stray, level, says in (
            (UNRESOLVED, BLOCKING, "in more than one stated policy term"),
            (OUTSIDE, WATCH, "outside every stated policy term")):
        held = [c for c in history.claims if c.stray == stray and c.source.terms]
        if held:
            items.append(_item(
                f"identity:{stray}", "identity", level,
                f"{len(held)} claim{' falls' if len(held) == 1 else 's fall'} {says}",
                f"{listed([c.history.claim_number for c in held])}. Shown in a row of "
                f"{'its' if len(held) == 1 else 'their'} own and left out of every policy year.",
                document_id=held[0].source.document_id,
                claim_row_id=held[0].claim.row_id if len(held) == 1 else None,
                page=held[0].claim.source_page if len(held) == 1 else None))
    unstated = [s for s in account.sources
                if lines_of_runs(account)[(s.document_id, s.run_id)] == UNSTATED_LINE]
    if unstated:
        files = list(dict.fromkeys(s.source_filename for s in unstated))
        items.append(_item(
            "identity:line", "identity", ASK,
            f"{listed(files)} {'does' if len(files) == 1 else 'do'} not state a line of business",
            "Its claims are kept in a column of their own.",
            document_id=unstated[0].document_id))
    return items


def _twice_items(history: LossHistory) -> list[dict[str, Any]]:
    """Claims listed under two terms or two names, which are very likely one."""
    items = []
    for why in dict.fromkeys(c.twice for c in history.claims if c.twice):
        held = [c for c in history.claims if c.twice == why]
        numbers = list(dict.fromkeys(c.history.claim_number for c in held))
        policies = list(dict.fromkeys(
            " ".join(" ".join(filter(None, (c.source.carrier, c.source.policy_number))).split())
            or c.source.source_filename for c in held))
        told = listed(numbers) if len(numbers) < 5 else (
            f"{listed(numbers[:3])} and {len(numbers) - 3} more")
        told += " is" if len(numbers) == 1 else " are"
        if why == "renewal":
            detail = f"{told} listed under two terms, with a loss on the day one ends and the next starts."
        elif why == "overlap":
            detail = f"{told} listed under two terms that overlap."
        else:
            detail = f"{told} listed under {listed(policies)}."
        items.append(_item(
            f"identity:twice:{why}", "identity", BLOCKING,
            f"{len(numbers)} {listed(sorted({LINE_SHORT[c.line] for c in held}))} claim"
            f"{' is' if len(numbers) == 1 else 's are'} listed twice and may be counted twice",
            f"{detail} Nothing is merged, and the totals are withheld until it is settled.",
            document_id=held[-1].source.document_id,
            claim_row_id=held[-1].claim.row_id if len(numbers) == 1 else None,
            page=held[-1].claim.source_page if len(numbers) == 1 else None))
    return items


def _dispute_items(history: LossHistory) -> list[dict[str, Any]]:
    """Two runs of one policy with the same valuation date that say different things."""
    pairs: dict[tuple, list[tuple[HistoryClaim, Any]]] = {}
    for claim in history.claims:
        for dispute in claim.disputed:
            sides = sorted((claim.source, dispute.source), key=lambda s: (
                s.document_id, s.run_id or ""))
            pairs.setdefault(tuple((s.document_id, s.run_id or "") for s in sides),
                             []).append((claim, dispute))
    items = []
    for sides, held in pairs.items():
        said = []
        for claim, dispute in held[:3]:
            mine, other = claim.source, dispute.source
            number = claim.history.claim_number
            said.append(
                f"{number} is on {mine.source_filename} and not on {other.source_filename}."
                if dispute.claim is None else
                f"{number}: {_field(dispute.field)} is {_shown(claim.claim, dispute.field)} on "
                f"{mine.source_filename} and {_shown(dispute.claim, dispute.field)} on "
                f"{other.source_filename}.")
        if len(held) > 3:
            said.append(f"And {len(held) - 3} more.")
        claim = held[0][0]
        valued = claim.source.valuation_date
        count = len({c.history.claim_number for c, _ in held})
        items.append(_item(
            "identity:dispute:" + ":".join("/".join(side) for side in sides), "identity", BLOCKING,
            f"Two {LINE_SHORT[claim.line]} runs "
            f"{f'valued {day(valued)}' if valued else 'with no valuation date'} disagree on "
            f"{claim.history.claim_number if count == 1 else f'{count} claims'}",
            _join([*said, "Neither is the newer one, so which to use is yours to decide."]),
            document_id=claim.source.document_id,
            claim_row_id=claim.claim.row_id if count == 1 else None,
            page=claim.claim.source_page if count == 1 else None))
    return items


def _still_open(request: BrokerRequest, history: LossHistory) -> str:
    """Open claims on an old run, by year: those are the figures that have moved since."""
    parts = []
    for term in sorted(history.terms, key=lambda t: t.start, reverse=True):
        if (term.source is request.source and term.line == request.line
                and term.policy_year in request.years and term.totals.open):
            count = term.totals.open
            parts.append(f"{term.policy_year} has {count} claim{'' if count == 1 else 's'} "
                         f"still open")
    return listed(parts) + "." if parts else ""


def _basis_item(request: BrokerRequest, findings: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Worth asking, and no reason to hold the account: R-18 does not block trust either."""
    return _item("basis", "basis", WATCH, f"{request.label} not stated",
                 _sentence(request.text), request_id=request.id, findings=list(findings))


def _request_item(request: BrokerRequest, history: LossHistory, sent: date | None,
                  findings: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    line = LINE_SHORT.get(request.line or "", "")
    years = year_spans(request.years)
    asked = history.request
    source, claims = request.source, request.claims
    facts: dict[str, Any] = {"request_id": request.id}
    if request.id.startswith("missing:"):
        title = f"{line} {years} {'is' if len(request.years) == 1 else 'are'} not in the file"
        detail = (f"No run covers the {request.term} policy "
                  f"year{'' if len(request.years) == 1 else 's'}. Ask for a currently valued "
                  f"loss run, or written confirmation that no coverage was in force.")
    elif request.id.startswith("gap:"):
        title = f"{line} has no run for {request.term}"
        detail = "The terms either side do not meet."
    elif request.id.startswith("term:"):
        title = f"A {line} run prints no policy term"
        detail = "The years it covers cannot be confirmed from the file."
    elif request.kind == "stale" and source.valuation_date is not None:
        age = (asked.as_of - source.valuation_date).days
        until = "the submission" if asked.as_of == sent else day(asked.as_of)
        title = f"{line} {years} not currently valued"
        detail = (f"Valued {day(source.valuation_date)}, {age} days before {until}. The limit is {asked.max_age_days} days, "
                  f"so ask for one valued on or after {day(asked.oldest_valuation)}.")
        still = _still_open(request, history)
        detail = f"{still} {detail}" if still else detail
    elif request.kind == "stale":
        title, detail = f"{line} {years} has no valuation date", "The run does not print one."
    elif request.kind == "basis":
        return _basis_item(request, findings)
    else:  # dropped
        first = claims[0]
        later = (f"the run valued {day(source.valuation_date)}" if source.valuation_date
                 else "a later run")
        title = (f"{line} claim {first.history.claim_number} is missing from the later run"
                 if len(claims) == 1
                 else f"{len(claims)} {line} claims are missing from the later run")
        named = "It is" if len(claims) == 1 else (
            f"{listed([c.history.claim_number for c in claims])} are")
        since = first.history.valued_at
        amount = first.claim.incurred_total
        detail = (f"{named} not on {later}"
                  + (f", though the one valued {day(since)} lists "
                     f"{'it' if len(claims) == 1 else 'them'}" if since else "") + ". "
                  + ("Counted here at the last value seen"
                     + (f", {money(amount)}." if len(claims) == 1 and amount is not None else ".")))
        facts.update(document_id=first.source.document_id,
                     claim_row_id=first.claim.row_id if len(claims) == 1 else None,
                     page=first.claim.source_page if len(claims) == 1 else None)
    if source is not None:
        facts.setdefault("document_id", source.document_id)
    return _item(request.id, request.kind, ASK, title, detail, **facts)


def _watch_items(history: LossHistory) -> list[dict[str, Any]]:
    items = []
    for item in history.developed:
        if abs(item.development) < history.request.large_loss:
            continue
        first, last = item.history.appearances[0], item.history.appearances[-1]
        sign = "+" if item.development > 0 else "\u2212"
        items.append(_item(
            f"development:{item.source.document_id}:{item.claim.row_id}", "development", WATCH,
            f"{item.history.claim_number} developed {sign}{money(abs(item.development))}",
            f"From {money(first.claim.incurred_total)} at {day(first.valuation_date)} to "
            f"{money(last.claim.incurred_total)} at {day(last.valuation_date)}.",
            document_id=item.source.document_id, claim_row_id=item.claim.row_id,
            field="incurred_total", expected=_amount(first.claim.incurred_total),
            actual=_amount(last.claim.incurred_total), delta=_amount(item.development),
            page=item.claim.source_page))
    if history.unused_premiums:
        count = len(history.unused_premiums)
        items.append(_item(
            "premium:unused", "finding", WATCH,
            f"{count} premium{' is' if count == 1 else 's are'} for a term no longer in the file",
            "Not used in any loss ratio."))
    return items


def _noted(results: Sequence[Any]) -> list[dict[str, Any]]:
    """What the checks noticed on clean runs."""
    return [_finding(r.document, f) for r in results if not r.needs_mapping
            and canonical_status(r.reconciliation) is DocumentStatus.CLEAN
            for f in r.reconciliation.findings]


def _notes(noted: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the checks noticed on runs that tie. Worth knowing, and nobody has to act on it."""
    said: dict[str, list[dict[str, Any]]] = {}
    for finding in noted:
        said.setdefault(finding["message"], []).append(finding)
    notes = []
    for message, held in said.items():
        numbers = list(dict.fromkeys(f["claim_number"] for f in held if f["claim_number"]))
        whose = ("" if not numbers else
                 f"Claim{'' if len(numbers) == 1 else 's'} {listed(numbers)}: "
                 if len(numbers) < 4 else f"{len(numbers)} claims: ")
        notes.append({"text": whose + message, "rule": held[0]["rule"],
                      "document_ids": list(dict.fromkeys(f["document_id"] for f in held)),
                      "findings": held})
    return notes


def _attention(submission: Submission, results: Mapping[str, Any], history: LossHistory | None,
               account: AccountRollup | None, others: Sequence[AccountRollup],
               sent: date | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The open questions, and the notes nothing is asked about."""
    names = _run_names([a for a in (account, *others) if a is not None])
    noted = _noted(list(results.values()))
    items = _intake_items(submission, results)
    for result in results.values():
        items += _result_items(result, names)
    if history is not None:
        items += _identity_items(history, account, others)
        early = {}
        for term in history.terms:
            if term.age_days is not None and term.age_days < 0:
                early.setdefault((term.source.document_id, term.source.run_id), term)
        for (document_id, run_id), term in early.items():
            items.append(_item(
                f"early:{document_id}:{run_id or ''}", "finding", BLOCKING,
                f"{names[(document_id, run_id)]} is valued after {day(history.request.as_of)}",
                f"Valued {day(term.valued_at)}. Check the date this history is as of.",
                document_id=document_id, field="valuation_date"))
        for request in history.requests:
            # An undated run already has an item saying so; the ask joins it.
            holder = next((i for i in items if request.kind == "stale"
                           and request.source.valuation_date is None
                           and i["id"].startswith("run:")
                           and i["document_id"] == request.source.document_id
                           and any(f["rule"] == "R-06" for f in i["findings"])
                           and i["request_id"] is None), None)
            if holder is not None:
                holder["request_id"] = request.id
            else:
                basis = [f for f in noted if request.kind == "basis" and f["rule"] == "R-18"]
                noted = [f for f in noted if f not in basis]
                items.append(_request_item(request, history, sent, basis))
        items += _watch_items(history)
    return order_attention(items), _notes(noted)


# --------------------------------------------------------------------------
# The view
# --------------------------------------------------------------------------


class _Part(LossRunDocument):
    """One insured's runs of a packet, each keeping its own id, pages and status."""

    @property
    def is_packet(self) -> bool:
        return True


def _by_insured(document: LossRunDocument) -> list[LossRunDocument]:
    """A document as one per insured its runs name. Almost always just itself.

    A run that names nobody, in a packet that names several, goes to none of
    them: whose it is cannot be told.
    """
    named: dict[str | None, list[Any]] = {}
    for run in document.runs if document.is_packet else ():
        key = " ".join(run.named_insured.upper().split()) if run.named_insured else None
        named.setdefault(key or None, []).append(run)
    whose = " ".join((document.named_insured or "").upper().split())
    if not set(named) - {None, whose} or (len(set(named) - {None}) == 1 and not whose):
        return [document]
    whole = {name: getattr(document, name) for name in type(document).model_fields}
    return [_Part.model_construct(**{
        **whole, "runs": runs,
        "named_insured": document.named_insured if name == whose else runs[0].named_insured,
        "claims": [claim for run in runs for claim in document.run_claims(run)],
    }) for name, runs in named.items()]


def _as_submission(results: Mapping[str, Any]) -> Submission:
    """Files opened one by one, as a submission: the same policy then applies."""
    submission = Submission(submission_id="files", uploaded_at=datetime.now(timezone.utc))
    for position, (document_id, result) in enumerate(results.items(), start=1):
        submission.attachments.append(Attachment(
            attachment_id=f"file-{position}", position=position,
            display_filename=result.document.source_filename, declared_mime="", size_bytes=0,
            sha256=result.document.file_sha256, outcome=IntakeOutcome.ACCEPTED,
            processing=ProcessingState.PROCESSED, document_id=document_id))
    return submission


def _unread_requests(submission: Submission) -> list[BrokerRequest]:
    """Files that should have opened and did not: only the broker can resend those.

    A rejected attachment is not one. Its format is a decision for the person
    looking at it, who can open it and see what it is.
    """
    return [BrokerRequest(
        id=f"unread:{a.attachment_id}", kind="unread",
        label=f"{' '.join(a.display_filename.split())}, sent again",
        text=f"{' '.join(a.display_filename.split())}: we could not open this file. "
             f"Please send it again as a PDF.")
        for a in submission.attachments if not a.set_aside and (
            a.outcome is IntakeOutcome.FAILED or (
                a.outcome is IntakeOutcome.ACCEPTED and a.processing is ProcessingState.FAILED))]


def _status(summary: Any, documents: Sequence[Mapping[str, Any]],
            attention: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    """The submission's status, held back further by open questions, never forward."""
    blocking = sum(1 for item in attention if item["level"] == BLOCKING)
    asks = any(item["level"] == ASK for item in attention)
    questions = sum(1 for item in attention if item["level"] == ASK or item["request_id"])
    if summary.status == "incomplete":
        open_ = sum(1 for item in attention
                    if item["kind"] == "attachment" and item["level"] == BLOCKING)
        return "incomplete", ("Incomplete: " + (
            f"{open_} attachment{' is' if open_ == 1 else 's are'} not accounted for" if open_
            else "attachments are outstanding"))
    if blocking:
        return "needs_review", (f"Needs review: {blocking} thing"
                                f"{'' if blocking == 1 else 's'} to settle before use")
    if asks:
        return "needs_review", (f"Every run is reconciled; {questions} question"
                                f"{'' if questions == 1 else 's'} for the broker")
    if summary.status != "ready":
        return "needs_review", "Needs review"
    return "ready", status_label(summary)


def build_view(submission: Submission | None, results: Mapping[str, Any], *,
               request: HistoryRequest, premiums: Mapping[str, Decimal | None] | None = None,
               account_label: str | None = None, sample_note: str | None = None,
               ) -> dict[str, Any]:
    """The account as the screen draws it. See ``docs/account-workspace.md``.

    ``results`` maps document ids to ``ExtractionResult``. With no submission
    every result is taken as a file opened on its own. ``account_label`` and
    ``sample_note`` say what the account is when it is not a real one. Reads
    its arguments and changes none of them.
    """
    source = "email" if submission is not None else "files"
    if submission is None:
        submission = _as_submission(results)
    if premiums is not None:
        request = replace(request, premiums=dict(premiums))
    mine = {key: results[key] for key in submission.document_ids if key in results}
    summary = summarise_submission(submission, mine, large_claim_threshold=request.large_loss)
    mapped = [r for r in mine.values() if not r.needs_mapping]
    parts = [part for r in mapped for part in _by_insured(r.document)]
    accounts = build_accounts(parts, {r.document.document_id: r.reconciliation for r in mapped})
    # The named insured with the most runs leads, and the first to arrive of two
    # with as many; a run naming nobody never does while another names somebody.
    arrived = {id(part): index for index, part in enumerate(parts)}
    accounts.sort(key=lambda a: (a.name == UNNAMED_ACCOUNT, -len(a.sources),
                                 min(arrived[id(d)] for d in a.documents)))
    account = accounts[0] if accounts else None
    others = accounts[1:]
    history = build_loss_history(account, request) if account else None
    sent = email_day(submission)

    documents = [_document(a, mine.get(a.document_id), request) for a in submission.attachments]
    attention, notes = _attention(submission, mine, history, account, others, sent)
    requests = [*(history.requests if history else ()), *_unread_requests(submission)]
    asked = {r.id for r in requests}
    for item in attention:
        unread = f"unread:{item['attachment_id']}"
        if item["kind"] == "attachment" and unread in asked:
            item["request_id"] = unread
    status, label = _status(summary, documents, attention)

    # Totals are withheld for every reason the submission summary withholds
    # them: another insured, another currency, a document still to be mapped.
    withheld = next((a.incurred_unavailable for a in summary.accounts
                     if account and a.name == account.name), None)
    if others and not withheld:  # they came in one file, which the summary takes as one insured
        withheld = "not combined: this submission holds loss runs of more than one insured"
    totals = history.totals if history else None
    figures = _figures(totals)
    note = _sentence(withheld) if withheld else None
    if withheld:
        figures.update(paid=None, reserve=None, recovery=None, incurred=None)
    elif history:
        silent = [f"{LINE_SHORT[line]} {year_spans(years)}" for line in history.lines
                  if (years := [y.year for y in history.years if y.cells[line].state == MISSING])]
        note = _join([*totals.why.values(),
                      f"Leaves out {'; '.join(silent)}: not in the file." if silent else ""])
    claims = [_claim(c) for c in history.claims] if history else []
    for other in others:
        for claim in map(_claim, build_loss_history(other, replace(request, premiums={})).claims):
            whose = ("The run does not name the insured." if other.name == UNNAMED_ACCOUNT
                     else f"The run names another insured, {other.name}.")
            claims.append({**claim, "year": None,
                           "note": _join([whose, "Not counted.", claim["note"]])})
    account_total = _line_total(history.account_total if history else None, note if withheld else None)
    # A question that stops the account being used leaves its totals open, though
    # each line's own may be settled.
    account_total["totals_final"] &= not any(item["level"] == BLOCKING for item in attention)
    ratio_note = account_total["note"]
    if account_total["loss_ratio_expired"] is not None:
        ratio_note = _join(["Expired terms only.", ratio_note])
    return {
        "account_label": account_label, "sample_note": sample_note,
        "account": {
            "name": account.name if account and account.name != UNNAMED_ACCOUNT else None,
            "established": summary.named_insured is not None and not others,
            "status": status, "status_label": label,
            "sender": submission.sender, "subject": submission.subject,
            "received": submission.email_date.isoformat() if submission.email_date else None,
            "source": source,
        },
        "settings": {
            "as_of": request.as_of.isoformat(), "lookback_years": request.lookback_years,
            "max_age_days": request.max_age_days, "large_loss": _amount(request.large_loss),
        },
        "metrics": {
            **figures, "claims": (totals.claims or 0) if totals else 0,
            "open": (totals.open or 0) if totals else 0, "incurred_note": note,
            "premium": account_total["premium_expired"],
            "loss_ratio": account_total["loss_ratio_expired"], "loss_ratio_note": ratio_note,
            "years_complete": history.years_complete if history else 0,
            "years_required": history.years_required if history else request.lookback_years,
        },
        "lines": list(history.lines) if history else [],
        "documents": documents,
        "years": _years(history, _suspects(attention)) if history else [],
        "line_totals": {line: _line_total(total, note if withheld else None)
                        for line, total in (history.line_totals if history else {}).items()},
        "account_total": account_total,
        "large_claims": _large_claims(history) if history else [],
        "attention": attention, "notes": notes,
        "claims": claims,
        "requests": [{"id": r.id, "kind": r.kind, "carrier": r.carrier, "line": r.line,
                      "policy": r.policy, "term": r.term, "ask_label": r.label, "text": r.text}
                     for r in requests],
        "request_message": request_message(
            account.name if account and account.name != UNNAMED_ACCOUNT and not others else None,
            requests, first_name(submission.sender)),
    }


# --------------------------------------------------------------------------
# Evidence
# --------------------------------------------------------------------------


def _band(result: Any, field: str, page: int) -> tuple[float, float] | None:
    """The horizontal extent of a field's column on a page, where the reader has it."""
    columns = {record.source_index for record in result.document.column_mapping
               if record.canonical_field == field}
    tables = [t for t in getattr(result, "tables", None) or () if t.page == page]
    if len(columns) != 1 or len(tables) != 1:
        return None
    index, bounds = columns.pop(), tables[0].column_bounds
    if len(bounds) != len(tables[0].headers) or not 0 <= index < len(bounds):
        return None
    return tuple(bounds[index])


def evidence_payload(result: Any, staged_path: str | Path | None, *, row_id: str | None = None,
                     field: str | None = None, total_field: str | None = None,
                     page: int | None = None,
                     draw: Callable[[str | Path, int], str | None] | None = None,
                     ) -> dict[str, Any]:
    """The carrier's page behind one figure, with the place marked if it can be proved.

    Ask for a claim's row (and one ``field`` of it), for the printed total of a
    column, or for a page. Boxes are fractions of the page as displayed. A box
    is given only after the area was read back and the claim, the cell's text
    or the printed total was found inside it; otherwise it is None and the
    note says why. ``draw`` gives the picture of a page as a data URL, for a
    caller that keeps pages it has already drawn; it never decides a box.
    """
    from core.evidence import (  # imports the PDF library
        Evidence, EvidenceKind, claim_evidence, confirm_region, region_fractions,
        render_evidence)

    document = result.document
    expect, cell_text, printed = "", None, None
    if total_field is not None:
        evidence, printed = _total_evidence(result, total_field)
        expect = cell_text = printed or ""
    elif row_id is not None:
        claim: Claim | None = next((c for c in document.claims if c.row_id == row_id), None)
        if claim is None:
            raise ValueError("That claim is not in this document.")
        evidence = claim_evidence(claim, field)
        printed = claim.raw_cells.get(field) if field else None
        expect = claim.raw_cells.get("claim_number") or claim.original_values.get(
            "claim_number") or claim.claim_number
        cell_text = printed
        if evidence.kind is EvidenceKind.TYPED and claim.read_method is not None:
            # The value is a person's; the row it replaced is still on the page,
            # and seeing it is how a correction is checked.
            read = claim_evidence(claim)
            evidence = replace(read, method=evidence.method, note=evidence.note)
    else:
        if page is None or not 1 <= page <= max(document.page_count, 1):
            raise ValueError("That page is not in this document.")
        evidence = Evidence(kind=EvidenceKind.PAGE, method=SourceMethod.DIGITAL,
                            note=f"Page {page} of the document.", page=page)

    image = box = cell_box = None
    note = evidence.note
    if staged_path is not None and evidence.page is not None:
        if evidence.can_highlight:
            checked = confirm_region(staged_path, evidence, expect)
            if checked.can_highlight:
                name = field or total_field
                box, cell_box = region_fractions(
                    staged_path, checked, cell_text=cell_text,
                    band=_band(result, name, checked.page) if name else None)
            else:
                note = checked.note
        if draw is not None:
            image = draw(staged_path, evidence.page)
        else:
            clean = replace(evidence, kind=EvidenceKind.PAGE, bbox=None)
            data = render_evidence(staged_path, clean)
            if data is not None:
                image = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    if image is None:
        box = cell_box = None
        if evidence.page is not None:
            note += " The document is no longer available to show."
    return {
        "document_id": document.document_id, "row_id": row_id, "field": field or total_field,
        "page": evidence.page, "pages": document.page_count, "image": image,
        "box": list(box) if box else None, "cell_box": list(cell_box) if cell_box else None,
        "note": note, "printed_text": printed, "method": evidence.method.value,
    }


def _total_evidence(result: Any, field: str) -> tuple[Any, str | None]:
    """The one printed row a total came from, or an honest 'not recorded'."""
    from core.evidence import Evidence, EvidenceKind

    document = result.document
    found: list[tuple[RawRow, Decimal]] = []
    for run in (document.runs if document.is_packet else [None]):
        value = (run or document).printed_totals.get(field)
        if value is not None:
            found += [(row, value) for row in _printed_rows(result, field, run)]
    if len(found) != 1:
        why = ("The carrier prints no total for this column." if not found and not any(
            (run or document).printed_totals.get(field) is not None
            for run in (document.runs or [document]))
            else "The row this total was read from is not recorded, or is printed more than once.")
        return Evidence(kind=EvidenceKind.NONE, method=SourceMethod.DIGITAL, note=why), None
    row, value = found[0]
    texts = {cell.strip() for cell in row.cells
             if (read := parse_money(cell, document.locale_hint).value) is not None
             and abs(read) == abs(value)}
    text = texts.pop() if len(texts) == 1 else None
    scanned = row.page in document.scanned_pages
    return Evidence(
        kind=EvidenceKind.REGION if row.bbox and text else EvidenceKind.PAGE,
        method=SourceMethod.VISION if scanned else SourceMethod.DIGITAL,
        note=(f"The carrier's printed total, on page {row.page}."
              + ("" if row.bbox else " The row cannot be marked on it.")),
        page=row.page, bbox=row.bbox if text else None, lines=[row.line_index], text=text,
    ), text
