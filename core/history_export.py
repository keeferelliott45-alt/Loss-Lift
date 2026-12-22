"""The account's loss history as files: a workbook, a one-page summary, a message.

Everything here is drawn from the view ``core.workspace.build_view`` made, so a
file can never say something the screen did not. Nothing is added up again:
a figure the view withholds is an empty cell with the reason beside it.

Every value passes ``core.xlsx_safety.TextPolicy``: strings are stored as
strings, anything a spreadsheet could take for a formula is marked as text.
There are no formulas, hyperlinks, hidden sheets or external references.

``redact=True`` follows the submission workbook's policy. The sender, the
subject, file names, the named insured, policy numbers, claimant names and loss
descriptions are replaced whole where they stand alone, and scrubbed from any
sentence that quotes them. Hashes, carriers and claim numbers are kept.

"Loss history for application" is a table in the order an application's
loss-history section asks for. It is not a form and does not fill one in.
"""

from __future__ import annotations

import io
import math
import re
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from core.loss_history import (
    LINE_SHORT, BrokerRequest, day, first_name, listed, request_message, year_spans,
)
from core.plain_text import whole_text
from core.xlsx_safety import REDACTED_VALUE, RedactionPolicy, TextPolicy

SHEETS = ("Loss history", "Claims", "Loss history for application", "Open items",
          "Broker request", "Sources")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NOT_PRINTED = "not printed"
_EXPIRED = "Expired terms"

MONEY_FORMAT = "#,##0.00;[Red]-#,##0.00"
DATE_FORMAT = "yyyy-mm-dd"
RATIO_FORMAT = "0.0%"

_FONT = "Calibri"
_INK, _QUIET, _RED = "1B1F1D", "5D6661", "A3211B"
_BAND = PatternFill("solid", fgColor="EEF4EC")
_HEAD = PatternFill("solid", fgColor="DCE7D9")
_RULE = Side(style="thin", color="8A958D")
_HAIR = Side(style="hair", color="C3CBC4")

_STATES = {"current": "Current", "stale": "Not currently valued", "review": "Needs review",
           "missing": "Not in the file", "not_expected": ""}
_LEVELS = {"blocking": "Settle first", "ask": "Ask the broker", "watch": "Keep in view"}
_STATUSES = {"clean": "Reconciled", "needs_review": "Needs review",
             "mapping": "Columns to match", "not_read": "Not read"}
_CLAIM_STATUS = {"OPEN": "Open", "REOPENED": "Reopened", "CLOSED": "Closed",
                 "CLOSED_PAID": "Closed, paid", "REPORT_ONLY": "Report only",
                 "UNKNOWN": NOT_PRINTED}
_PAID_PARTS = (("paid_medical", "Paid medical"), ("paid_indemnity", "Paid indemnity"),
               ("paid_expense", "Paid expense"))
_WITHHELD_FIELDS = ("claimant_name", "loss_description")


# --------------------------------------------------------------------------
# Redaction and conversion
# --------------------------------------------------------------------------


class _Words:
    """The one place a value becomes text or is withheld."""

    def __init__(self, view: Mapping[str, Any], results: Mapping[str, Any], redact: bool):
        self.redact = redact
        self.sample_note = view["sample_note"]
        documents = [r.document for r in results.values()]
        self.policy = TextPolicy(
            redaction=RedactionPolicy.from_documents(documents) if redact else None)
        self._identity = RedactionPolicy(values=identifying_values(view, documents)
                                         if redact else ())

    def hidden(self, value: Any) -> Any:
        """A cell that is itself identifying: withheld whole."""
        return REDACTED_VALUE if self.redact and value not in (None, "") else value

    def quoted(self, value: Any) -> Any:
        """A sentence that may quote a name, a file or a policy number."""
        if not self.redact or not isinstance(value, str):
            return value
        text = self._identity.scrub(value)
        return self.policy.redaction.scrub_name_tokens(text)

    def message(self, value: str) -> str:
        """The message to the broker. Its greeting is a name no document prints."""
        if self.redact:
            value = re.sub(r"^(Hello|Hi|Dear)\b[^,\n]*,", r"\1,", value.lstrip())
        return self.quoted(value)

    def line(self, value: Any) -> str:
        """Text for the printed page, under the same policy as a cell."""
        return " ".join(self.policy.prepare_text(whole_text(str(value))).split())


def identifying_values(view: Mapping[str, Any], documents: Iterable[Any]) -> tuple[str, ...]:
    """The email, file, insured and policy values to scrub from quoted text.

    The same set as ``core.submission_export._identifying``, which cannot be
    imported here without the PDF library; a test holds the two together.
    """
    values = {view["account"]["sender"], view["account"]["subject"], view["account"]["name"]}
    values |= {entry["filename"] for entry in view["documents"]}
    for document in documents:
        values |= {document.source_filename, document.named_insured, document.policy_number}
        for run in document.runs:
            values |= {run.named_insured, run.policy_number}
    kept = {value.strip() for value in values if value and value.strip()}
    kept |= {" ".join(value.split()) for value in kept}
    return tuple(sorted(kept, key=len, reverse=True))


def _money(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _date(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _cents(value: str) -> str:
    return f"{Decimal(value):,.2f}"


def _percent(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value) / 100


def _checked(value: str | None) -> Any:
    """A check's expected or actual value: a number where it is one."""
    if value is None:
        return None
    if re.fullmatch(r"-?\d+\.\d+", value):
        return Decimal(value)
    return int(value) if re.fullmatch(r"-?\d{1,9}", value) else value


def _line(value: str | None) -> str | None:
    return LINE_SHORT.get(value, value) if value else None


def _state(cell: Mapping[str, Any]) -> str:
    if cell["state"] == "stale" and cell["age_days"] is not None:
        return f"Not currently valued ({cell['age_days']} days)"
    if not cell["in_force"]:
        return _STATES[cell["state"]]
    held = "" if cell["state"] == "current" else f"{_STATES[cell['state']]}, "
    months = "" if cell["months"] is None else (
        f", {cell['months']} month{'' if cell['months'] == 1 else 's'}")
    return f"{held}{'in' if held else 'In'} force{months}"


def _counted(view: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The account's own claims: those of another insured are listed, not counted."""
    return [claim for claim in view["claims"] if claim["year"] is not None]


def _heading(view: Mapping[str, Any], words: _Words) -> str:
    return words.hidden(view["account"]["name"]) or "Insured not established"


def _basis(view: Mapping[str, Any]) -> str:
    """What the history covers, the age a run may be, and the terms past it."""
    settings = view["settings"]
    late, count = [], 0
    for line in view["lines"]:
        years = {int(year["key"]) for year in view["years"] for term in year["cells"][line]["terms"]
                 if term["age_days"] is None or term["age_days"] > settings["max_age_days"]}
        if years:
            late.append(f"{_line(line)} {year_spans(years)}")
            count += len(years)
    return (f"Loss history as of {day(date.fromisoformat(settings['as_of']))}. "
            f"{settings['lookback_years']} policy years. Valuation standard: "
            f"{settings['max_age_days']} days."
            + (f" {listed(late)} {'does' if count == 1 else 'do'} not meet it." if late else ""))


def _due_ratio(part: Mapping[str, Any]) -> Decimal | None:
    """A term's loss ratio once it is over. Part of a term's losses has none in a file."""
    return None if part["in_force"] else _percent(part["loss_ratio"])


def _ratio_basis(view: Mapping[str, Any]) -> str:
    as_of = day(date.fromisoformat(view["settings"]["as_of"]))
    return (f"Loss ratio is incurred to premium, not developed. Expired terms are those that "
            f"ended by {as_of} and have a premium.")


# --------------------------------------------------------------------------
# Sheet building
# --------------------------------------------------------------------------


class _Table:
    """One printed table: a title, a header row, and rows of typed columns.

    ``columns`` is (heading, width, kind); kind is one of text, wrap, money,
    count, date, ratio, or value for a column holding figures and words both.
    """

    def __init__(self, sheet: Worksheet, words: _Words, title: str, lines: Sequence[str],
                 columns: Sequence[tuple[str, float, str]]):
        self.sheet, self.words, self.columns = sheet, words, columns
        self._put(1, 1, title, Font(name=_FONT, size=14, bold=True, color=_INK))
        self.row = 2
        for text in (words.sample_note, *lines):
            if text:
                self._put(self.row, 1, text, Font(name=_FONT, size=10, color=_QUIET))
                self.row += 1
        self.row += 1
        self.head = self.row
        for index, (heading, width, kind) in enumerate(columns, start=1):
            cell = self._put(self.row, index, heading,
                             Font(name=_FONT, size=10, bold=True, color=_INK))
            cell.fill = _HEAD
            cell.border = Border(bottom=_RULE)
            cell.alignment = self._align(kind in ("money", "count", "ratio", "value"), "bottom")
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.row_dimensions[self.row].height = 30
        self.row += 1
        sheet.freeze_panes = sheet.cell(row=self.row, column=2)

    @staticmethod
    def _align(right: bool, vertical: str, wrap: bool = True) -> Alignment:
        """Words are set in a little, so they never touch the figure to their left."""
        return Alignment(horizontal="right" if right else "left", vertical=vertical,
                         wrap_text=wrap, indent=0 if right else 1)

    @staticmethod
    def _lines(text: str, width: float) -> int:
        return math.ceil(len(text) * 0.88 / (width - 1.5))

    def _put(self, row: int, column: int, value: Any, font: Font) -> Any:
        cell = self.sheet.cell(row=row, column=column)
        value = whole_text(value) if isinstance(value, str) else value
        self.words.policy.write(cell, value)
        cell.font = font
        return cell

    def add(self, values: Sequence[Any], *, strong: bool = False, quiet: bool = False,
            red: Iterable[int] = ()) -> None:
        red = set(red)
        lines = 1
        for index, ((_, width, kind), value) in enumerate(zip(self.columns, values, strict=True),
                                                          start=1):
            color = _RED if index in red else _QUIET if quiet else _INK
            cell = self._put(self.row, index, value,
                             Font(name=_FONT, size=10, bold=strong, color=color))
            numeric = not isinstance(cell.value, str) and cell.value is not None
            if kind in ("money", "value") and numeric:
                cell.number_format = "0" if isinstance(cell.value, int) else MONEY_FORMAT
            elif kind == "date" and numeric:
                cell.number_format = DATE_FORMAT
            elif kind == "ratio" and numeric:
                cell.number_format = RATIO_FORMAT
            wrap = kind in ("wrap", "value")
            cell.alignment = self._align(
                kind in ("money", "count", "ratio") or (kind == "value" and numeric), "top", wrap)
            cell.border = Border(top=_RULE if strong else None, bottom=_HAIR)
            if strong:
                cell.fill = _BAND
            if wrap and isinstance(cell.value, str):
                lines = max(lines, self._lines(cell.value, width))
        # Excel does not always refit wrapped rows on opening, so they are sized here.
        self.sheet.row_dimensions[self.row].height = 14 * lines + 2
        self.row += 1

    def prose(self, text: str) -> None:
        """A paragraph across the table, for words that are not a row of anything."""
        last = len(self.columns)
        self._put(self.row, 2, text, Font(name=_FONT, size=10, color=_INK)).alignment = (
            self._align(False, "top"))
        self.sheet.merge_cells(start_row=self.row, end_row=self.row, start_column=2,
                               end_column=last)
        room = sum(width for _, width, _ in self.columns[1:])
        self.sheet.row_dimensions[self.row].height = 14 * self._lines(text, room) + 6
        self.row += 1

    def finish(self, *, portrait: bool = False, filters: bool = False) -> None:
        sheet = self.sheet
        last = get_column_letter(len(self.columns))
        if filters and self.row > self.head + 1:
            sheet.auto_filter.ref = f"A{self.head}:{last}{self.row - 1}"
        sheet.sheet_view.showGridLines = False
        sheet.print_title_rows = f"{self.head}:{self.head}"
        sheet.print_area = f"A1:{last}{max(self.row - 1, self.head)}"
        sheet.page_setup.orientation = "portrait" if portrait else "landscape"
        sheet.page_setup.paperSize = sheet.PAPERSIZE_LETTER
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_margins.left = sheet.page_margins.right = 0.4
        sheet.page_margins.top, sheet.page_margins.bottom = 0.5, 0.75
        sheet.page_margins.footer = 0.35
        # LossLift's own words only: a name in a footer would escape redaction,
        # and an ampersand in one is a formatting code.
        sheet.oddFooter.left.text = "LossLift"
        sheet.oddFooter.center.text = "&A"
        sheet.oddFooter.right.text = "Page &P of &N"


def _history_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    table = _Table(sheet, words, _heading(view, words),
                   [_basis(view), words.quoted(view["account"]["status_label"]) + ".",
                    _ratio_basis(view)], [
        ("Policy year", 13, "wrap"), ("Line", 11, "wrap"), ("Carrier", 23, "wrap"),
        ("Policy", 16, "wrap"), ("Term start", 12, "date"), ("Term end", 12, "date"),
        ("Valued", 12, "date"), ("Claims", 7, "count"), ("Open", 6, "count"),
        ("Paid", 13, "money"), ("Reserve", 13, "money"), ("Recovery", 12, "money"),
        ("Incurred", 13, "money"), ("Largest claim", 13, "money"), ("Premium", 13, "money"),
        ("Loss ratio", 8, "ratio"), ("State", 24, "wrap"), ("Note", 42, "wrap")])

    def figures(entry: Mapping[str, Any]) -> list[Any]:
        return [entry["claims"], entry["open"],
                *(_money(entry[name]) for name in ("paid", "reserve", "recovery", "incurred"))]

    for year in view["years"]:
        for line in view["lines"]:
            cell = year["cells"][line]
            if cell["state"] == "not_expected" and not cell["note"]:
                continue
            for part in (cell["terms"] or [cell]):
                table.add([year["label"], _line(line), part["carrier"],
                           words.hidden(part["policy"]), _date(part["start"]), _date(part["end"]),
                           _date(part["valued_at"]), *figures(part),
                           _money(part["largest"]), _money(part["premium"]), _due_ratio(part),
                           _state(part),
                           words.quoted(part["note"])],
                          red=(17,) if part["state"] in ("review", "missing", "stale") else ())
        table.add([year["label"], "All lines", None, None, _date(year["start"]),
                   _date(year["end"]), None, *figures(year), _money(year["largest"]),
                   None, None, None, words.quoted(year["note"])], strong=True)

    # Two rows a line: every claim, then the expired terms a ratio can be
    # taken over, with the incurred and the premium it is taken from.
    blank = [None] * 5
    metrics = view["metrics"]
    totals = [(_line(line), view["line_totals"][line]) for line in view["lines"]]
    for name, total in (*totals, ("All lines", view["account_total"])):
        whole = name == "All lines"
        note = " ".join(filter(None, (metrics["incurred_note"], metrics["recovery_note"])))
        gone = total["dropped_incurred"] and (
            f"Latest runs {_cents(total['latest_runs_incurred'])} + "
            f"{_cents(total['dropped_incurred'])} no longer listed.")
        table.add(["All years", name, *blank, *figures(total), _money(total["largest"]),
                   None, None, None, words.quoted(" ".join(filter(None, (
                       gone, note if whole else None)))) or None], strong=whole)
        table.add([_EXPIRED, name, *blank, *[None] * 5, _money(total["incurred_expired"]), None,
                   _money(total["premium_expired"]), _percent(total["loss_ratio_expired"]), None,
                   words.quoted(total["note"])], strong=whole)
    table.finish()


def _edits(claim: Mapping[str, Any], words: _Words) -> str | None:
    said = []
    for name, edit in claim["edits"].items():
        before, after = edit["from"], edit["to"]
        if words.redact and name in _WITHHELD_FIELDS:
            before = after = REDACTED_VALUE
        said.append(f"{name.replace('_', ' ')}: read as {before or 'blank'}, "
                    f"changed to {after or 'blank'}")
    return "; ".join(said) or None


def _claims_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    files = {entry["id"]: entry["filename"] for entry in view["documents"]}
    labels = {year["key"]: year["label"] for year in view["years"]}
    columns = [
        ("Claim number", 17, "wrap"), ("Line", 11, "wrap"), ("Policy year", 13, "wrap"),
        ("Carrier", 22, "wrap"), ("Policy", 16, "wrap"), ("Date of loss", 12, "date"),
        ("Reported", 12, "date"), ("Status", 13, "text")]
    # Redacted, the two personal columns are dropped, as in the document workbook.
    personal = [] if words.redact else [("Claimant", 22, "wrap"), ("Description", 38, "wrap")]
    # A comp carrier prints what it paid in three parts. Others print none of them.
    parts = [(name, heading) for name, heading in _PAID_PARTS
             if any(claim[name] is not None for claim in view["claims"])]
    columns += personal + [(heading, 12, "money") for _, heading in parts] + [
        ("Paid", 12, "money"), ("Reserve", 12, "money"), ("Recovery", 11, "money"),
        ("Incurred", 12, "money"), ("Valued", 12, "date"),
        ("Change since first valuation", 14, "money"), ("Source file", 36, "wrap"),
        ("Page", 6, "count"), ("Read", 9, "text"), ("Changed by a person", 28, "wrap"),
        ("Note", 34, "wrap")]
    table = _Table(sheet, words, "Claims", [
        "Each claim once, at its latest valuation, with the page it was read from."], columns)
    for claim in view["claims"]:
        table.add([
            claim["number"], _line(claim["line"]), labels.get(claim["year"], "Not counted"),
            claim["carrier"], words.hidden(claim["policy"]), _date(claim["date_of_loss"]),
            _date(claim["date_reported"]), _CLAIM_STATUS[claim["status"]],
            *([] if words.redact else [claim["claimant"], claim["description"]]),
            *(_money(claim[name]) for name, _ in parts),
            *(_money(claim[name]) for name in ("paid", "reserve", "recovery", "incurred")),
            _date(claim["valued_at"]), _money(claim["development"]),
            words.hidden(files.get(claim["document_id"])), claim["page"], claim["method"],
            _edits(claim, words), words.quoted(claim["note"])])
    table.finish(filters=True)


def _application_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    files = {entry["id"]: entry["filename"] for entry in view["documents"]}
    table = _Table(sheet, words, "Loss history for application", [
        _basis(view),
        "Subrogation is Y only where the carrier's own column is called subrogation and shows "
        "an amount. Any other recovery is under Recovery printed. Check each row against the current application before use."], [
        ("Date of occurrence", 13, "date"), ("Line", 11, "wrap"),
        ("Type or description of occurrence", 42, "wrap"), ("Date of claim", 13, "date"),
        ("Amount paid", 13, "money"), ("Amount reserved", 13, "money"),
        ("Subrogation", 13, "text"), ("Recovery printed", 13, "money"), ("Open or closed", 13, "text"),
        ("Claim number", 17, "wrap"), ("Source file", 40, "wrap"), ("Source page", 8, "count"),
        ("Check", 34, "wrap")])
    subrogation = {entry["id"] for entry in view["documents"]
                   if "subrog" in (entry["recovery_column"] or "").lower()}
    order = {line: index for index, line in enumerate(view["lines"])}
    for claim in sorted(_counted(view), key=lambda c: (order[c["line"]], c["date_of_loss"] or "",
                                                       c["number"])):
        recovery = _money(claim["recovery"])
        status = {"OPEN": "Open", "REOPENED": "Open", "CLOSED": "Closed",
                  "CLOSED_PAID": "Closed"}.get(claim["status"], _CLAIM_STATUS[claim["status"]])
        table.add([
            _date(claim["date_of_loss"]) or NOT_PRINTED, _line(claim["line"]),
            words.hidden(claim["description"]) or NOT_PRINTED,
            _date(claim["date_reported"]) or NOT_PRINTED,
            _missing(_money(claim["paid"])), _missing(_money(claim["reserve"])),
            "Y" if recovery and claim["document_id"] in subrogation else None,
            _missing(recovery), status,
            claim["number"], words.hidden(files.get(claim["document_id"])), claim["page"],
            words.quoted(claim["note"])])
    table.finish()


def _missing(value: Decimal | None) -> Any:
    return NOT_PRINTED if value is None else value


def _items_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    files = {entry["id"]: entry["filename"] for entry in view["documents"]}
    table = _Table(sheet, words, "Open items", [
        "In the order to deal with them. The checks behind each item are listed under it. "
        "Notes ask for nothing."], [
        ("#", 4, "count"), ("Priority", 15, "text"), ("Item", 50, "wrap"), ("Detail", 54, "wrap"),
        ("File", 36, "wrap"), ("Page", 6, "count"), ("Rule", 8, "text"),
        ("Printed or expected", 18, "value"), ("Read", 16, "value"), ("Difference", 13, "money")])
    for number, item in enumerate(view["attention"], start=1):
        table.add([number, _LEVELS[item["level"]], words.quoted(item["title"]),
                   words.quoted(" ".join(filter(None, (item["detail"], item["proof"])))) or None,
                   words.hidden(files.get(item["document_id"])),
                   item["page"], item["rule"], _checked(item["expected"]),
                   _checked(item["actual"]), _checked(item["delta"])], strong=True)
        # The same thing said of several runs is one row naming each of them.
        alike: dict[tuple, list[Mapping[str, Any]]] = {}
        for finding in item["findings"]:
            alike.setdefault(tuple(str(finding[key]) for key in (
                "rule", "message", "claim_row_id", "page", "reviewed")), []).append(finding)
        for group in alike.values():
            finding = group[0]
            claim = f"Claim {finding['claim_number']}" if finding["claim_number"] else None
            named = dict.fromkeys(files.get(f["document_id"]) for f in group)
            table.add([None, "Reviewed" if finding["reviewed"] else None,
                       words.quoted(finding["message"]), claim,
                       words.hidden("; ".join(filter(None, named))), finding["page"],
                       finding["rule"], words.quoted(_checked(finding["expected"])),
                       words.quoted(_checked(finding["actual"])), _checked(finding["delta"])],
                      quiet=True)
    if not view["attention"]:
        table.add([None, None, "Nothing is open.", *[None] * 7])
    for index, note in enumerate(view["notes"]):
        table.add([None, None if index else "Notes", words.quoted(note["text"]), None,
                   words.hidden("; ".join(filter(None, map(files.get, note["document_ids"])))),
                   note["findings"][0]["page"] if len(note["findings"]) == 1 else None,
                   note["rule"], None, None, None], quiet=True)
    table.finish()


def _request_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    kinds = {"missing": "Not in the file", "stale": "Not currently valued",
             "dropped": "Claim no longer listed", "basis": "Basis not stated",
             "unread": "Could not be opened"}
    table = _Table(sheet, words, "Broker request", ["What to ask the broker for."], [
        ("#", 4, "count"), ("Why", 23, "text"), ("Line", 11, "wrap"), ("Carrier", 22, "wrap"),
        ("Policy", 16, "wrap"), ("Policy years", 22, "wrap"), ("Request", 74, "wrap")])
    for number, request in enumerate(view["requests"], start=1):
        table.add([number, kinds[request["kind"]], _line(request["line"]), request["carrier"],
                   words.hidden(request["policy"]), request["term"], words.quoted(request["text"])])
    if not view["requests"]:
        table.add([None, "Nothing to ask.", *[None] * 5])
    table.finish()
    if view["request_message"]:
        table.row += 1
        table.add([None, "Message to send", *[None] * 5], strong=True)
        for text in filter(None, words.message(view["request_message"]).split("\n")):
            table.prose(text)
        sheet.print_area = f"A1:G{table.row - 1}"


def _sources_sheet(sheet: Worksheet, view: Mapping[str, Any], words: _Words) -> None:
    table = _Table(sheet, words, "Sources", [
        "Every attachment received, whether or not it was used."], [
        ("#", 4, "count"), ("File", 38, "wrap"), ("Received as", 12, "text"),
        ("Status", 17, "text"), ("Carrier", 22, "wrap"), ("Line", 11, "wrap"),
        ("Policy", 16, "wrap"), ("Valued", 12, "date"), ("Days old", 6, "count"),
        ("Pages", 6, "count"), ("Loss runs", 6, "count"), ("Claims", 7, "count"),
        ("Read", 9, "text"), ("Carrier's total", 13, "money"), ("Our total", 13, "money"),
        ("Total checked", 15, "text"), ("ALAE", 14, "wrap"), ("Deductible", 11, "text"),
        ("Note", 36, "wrap"), ("SHA-256", 36, "wrap")])
    for entry in view["documents"]:
        tie = entry["tie"] or {"printed": None, "extracted": None, "field": None, "ties": True}
        note = " ".join(filter(None, [entry["reason"],
                                      "Set aside by a reviewer." if entry["set_aside"] else None,
                                      (entry["basis"] or {}).get("alae_evidence")]))
        read = entry["status"] != "not_read"
        basis = entry["basis"] or {"alae": None, "deductible": None}
        table.add([
            entry["position"], words.hidden(entry["filename"]), entry["outcome"].capitalize(),
            _STATUSES[entry["status"]], entry["carrier"], _line(entry["line"]),
            words.hidden(entry["policy"]), _date(entry["valued_at"]), entry["age_days"],
            entry["pages"], entry["runs"] if read else None, entry["claims"] if read else None,
            entry["method"], _money(tie["printed"]), _money(tie["extracted"]),
            (tie["field"] or "").replace("_", " ") or None,
            (basis["alae"] or "").capitalize() or None,
            (basis["deductible"] or "").capitalize() or None, words.quoted(note) or None,
            entry["sha256"]], red=() if tie["ties"] else (15,))
    table.finish()


_BUILDERS = {
    "Loss history": _history_sheet, "Claims": _claims_sheet,
    "Loss history for application": _application_sheet, "Open items": _items_sheet,
    "Broker request": _request_sheet, "Sources": _sources_sheet,
}


def build_history_workbook(view: Mapping[str, Any], results: Mapping[str, Any], *,
                           redact: bool = False, sheets: Sequence[str] = SHEETS) -> Workbook:
    """The account workbook. ``results`` supplies the names redaction has to remove."""
    words = _Words(view, _shown(view, results), redact)
    workbook = Workbook()
    workbook.remove(workbook.active)
    workbook.properties.creator = "LossLift"
    workbook.properties.title = "Loss history"
    workbook.properties.created = datetime.now(timezone.utc).replace(tzinfo=None)
    for name in sheets:
        _BUILDERS[name](workbook.create_sheet(name), view, words)
    return workbook


def _shown(view: Mapping[str, Any], results: Mapping[str, Any]) -> dict[str, Any]:
    wanted = {entry["id"] for entry in view["documents"]}
    return {key: result for key, result in results.items() if key in wanted}


def history_to_bytes(view: Mapping[str, Any], results: Mapping[str, Any], *,
                     redact: bool = False) -> bytes:
    """The whole account workbook."""
    buffer = io.BytesIO()
    build_history_workbook(view, results, redact=redact).save(buffer)
    return buffer.getvalue()


def application_to_bytes(view: Mapping[str, Any], results: Mapping[str, Any], *,
                         redact: bool = False) -> bytes:
    """Only the table laid out for an application's loss-history section."""
    buffer = io.BytesIO()
    build_history_workbook(view, results, redact=redact,
                           sheets=("Loss history for application",)).save(buffer)
    return buffer.getvalue()


def request_text(view: Mapping[str, Any], results: Mapping[str, Any], *, redact: bool = False,
                 exclude: Iterable[str] = (), message: str | None = None,
                 subject: str | None = None) -> str:
    """The message for the broker, as plain text.

    ``exclude`` leaves requests out by id. ``message`` is the text as a person
    edited it, and is then the whole message; ``subject`` goes on a line above.
    """
    words = _Words(view, _shown(view, results), redact)
    exclude = set(exclude)
    if message is None:
        message = view["request_message"]
        if exclude:
            # The message names the insured only where the runs agree on one.
            named = not any(item["id"] == "identity:insured" for item in view["attention"])
            message = request_message(view["account"]["name"] if named else None, [
                BrokerRequest(id=r["id"], kind=r["kind"], text=r["text"])
                for r in view["requests"] if r["id"] not in exclude],
                first_name(view["account"]["sender"]))
    message = words.message(whole_text(message))
    if message and subject and subject.strip():
        message = f"Subject: {words.quoted(whole_text(' '.join(subject.split())))}\n\n{message}"
    return words.policy.prepare_text(message)


def export_name(kind: str, view: Mapping[str, Any]) -> str:
    """A file name with nothing in it from the email or the documents."""
    stem, suffix = {"workbook": ("loss-history", "xlsx"),
                    "acord": ("loss-history-for-application", "xlsx"),
                    "summary": ("account-summary", "pdf"),
                    "request": ("broker-request", "txt")}[kind]
    stem = f"sample-{stem}" if view["account_label"] == "sample" else stem
    return f"losslift-{stem}-{view['settings']['as_of']}.{suffix}"


# --------------------------------------------------------------------------
# The one-page summary
# --------------------------------------------------------------------------

_PAGE = (792.0, 612.0)  # Letter, landscape
_MARGIN = 42.0
_MAX_YEARS, _MAX_LARGE = 11, 6


class _Page:
    """Text and rules on one page, measured before it is placed."""

    def __init__(self, page: Any, pymupdf: Any):
        self.page, self.pymupdf = page, pymupdf
        self.fonts = {False: pymupdf.Font("helv"), True: pymupdf.Font("hebo")}

    def width(self, text: str, size: float, bold: bool = False) -> float:
        return self.fonts[bold].text_length(text, fontsize=size)

    def fit(self, text: str, room: float, size: float, bold: bool = False) -> str:
        """The text, cut with an ellipsis where it does not fit. Never for figures."""
        if self.width(text, size, bold) <= room:
            return text
        while text and self.width(text + "…", size, bold) > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def write(self, x: float, y: float, text: str, size: float = 9, *, bold: bool = False,
              color: tuple = (0.106, 0.122, 0.114), right: bool = False) -> None:
        if not text:
            return
        writer = self.pymupdf.TextWriter(self.page.rect)
        start = x - self.width(text, size, bold) if right else x
        writer.append((start, y), text, font=self.fonts[bold], fontsize=size)
        writer.write_text(self.page, color=color)

    def wrap(self, text: str, room: float, size: float) -> list[str]:
        lines, current = [], ""
        for word in text.split():
            trial = f"{current} {word}".strip()
            if current and self.width(trial, size) > room:
                lines.append(current)
                current = word
            else:
                current = trial
        return lines + [current] if current else lines

    def rule(self, y: float, weight: float = 0.6) -> None:
        self.page.draw_line((_MARGIN, y), (_PAGE[0] - _MARGIN, y), color=(0.54, 0.58, 0.55),
                            width=weight)

    def band(self, top: float, bottom: float) -> None:
        self.page.draw_rect((_MARGIN, top + 0.6, _PAGE[0] - _MARGIN, bottom), color=None,
                            fill=(0.933, 0.957, 0.925))


def _shown_money(value: str | None) -> str:
    return "—" if value is None else (
        f"{Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP):,}")


def _shown_count(value: int | None) -> str:
    return "—" if value is None else str(value)


def summary_table(view: Mapping[str, Any]) -> list[list[str]]:
    """The totals under the year table: rows of text, one column a line and one for all.

    Each ratio stands under the two figures it is worked from.
    """
    totals = [view["line_totals"][line] for line in view["lines"]] + [view["account_total"]]
    return [
        ["All years, incurred", *(_shown_money(t["incurred"]) for t in totals)],
        *([["  on the latest runs", *(_shown_money(t["latest_runs_incurred"]) for t in totals)],
           ["  no longer listed", *(
               _shown_money(t["dropped_incurred"]) if t["dropped_incurred"] else "" for t in totals)],
           ] if any(t["dropped_incurred"] for t in totals) else []),
        ["Expired terms, incurred", *(_shown_money(t["incurred_expired"]) for t in totals)],
        ["Expired terms, premium", *(_shown_money(t["premium_expired"]) for t in totals)],
        ["Expired terms, loss ratio", *(
            f"{t['loss_ratio_expired']}%" if t["loss_ratio_expired"] else "—" for t in totals)],
    ]


def summary_pdf(view: Mapping[str, Any], results: Mapping[str, Any], *,
                redact: bool = False) -> bytes:
    """The account on one printed page: years by line, large losses, open questions.

    Whole dollars, for reading across a table; the workbook has the cents.
    Whatever does not fit is counted on the page, never left off unsaid.
    """
    import pymupdf

    words = _Words(view, _shown(view, results), redact)
    quiet, red = (0.365, 0.4, 0.38), (0.64, 0.13, 0.106)
    right = _PAGE[0] - _MARGIN
    document = pymupdf.open()
    try:
        sheet = _Page(document.new_page(width=_PAGE[0], height=_PAGE[1]), pymupdf)
        y = _MARGIN + 12
        sheet.write(_MARGIN, y, sheet.fit(words.line(_heading(view, words)), 500, 17, True), 17,
                    bold=True)
        sheet.write(right, y, "Account loss summary", 9, color=quiet, right=True)
        y += 16
        sheet.write(_MARGIN, y, sheet.fit(_basis(view), right - _MARGIN, 9), 9, color=quiet)
        y += 13
        usable = view["account"]["status"] == "ready"
        status = words.line(words.quoted(view["account"]["status_label"])) + "."
        sheet.write(_MARGIN, y, status, 9, bold=True, color=quiet if usable else red)
        if view["sample_note"]:
            room = right - _MARGIN - sheet.width(status, 9, True) - 16
            sheet.write(right, y, sheet.fit(words.line(view["sample_note"]), room, 8), 8,
                        color=quiet, right=True)

        # Years by line.
        lines = view["lines"]
        columns = [("Policy year", 118.0, False)] + [(_line(line), 104.0, True) for line in lines]
        columns += [("All lines", 92.0, True), ("Claims", 44.0, True), ("Open", 38.0, True)]
        scale = min(1.0, (right - _MARGIN) / sum(width for _, width, _ in columns))
        stretch = (right - _MARGIN) / sum(width * scale for _, width, _ in columns)
        edges, at = [], _MARGIN
        for _, width, _ in columns:
            edges.append((at, at + width * scale * stretch))
            at = edges[-1][1]
        size = 9 * max(scale, 0.72)

        def row(values: Sequence[tuple], base: float, **style: Any) -> None:
            for (left, stop), (_, _, numeric), (text, options) in zip(edges, columns, values):
                sheet.write(stop - 4 if numeric else left + 4, base, text, right=numeric,
                            **{"size": size, **style, **options})

        y += 24
        row([(heading, {}) for heading, _, _ in columns], y, bold=True)
        y += 5
        sheet.rule(y)
        years = view["years"][:_MAX_YEARS]
        for index, year in enumerate(years):
            top = y
            if index % 2 == 0:
                sheet.band(top, top + 25)
            values = [(sheet.fit(year["label"], edges[0][1] - edges[0][0] - 6, size), {})]
            for line in lines:
                cell = year["cells"][line]
                values.append(("" if cell["state"] in ("missing", "not_expected")
                               else _shown_money(cell["incurred"]), {}))
            values += [(_shown_money(year["incurred"]), {"bold": True}),
                       (_shown_count(year["claims"]), {}), (_shown_count(year["open"]), {})]
            row(values, top + 11)
            under = [("", {})]
            for line in lines:
                cell = year["cells"][line]
                under.append((_state(cell), {"color": quiet if cell["state"] == "current" else red}))
            row(under, top + 20.5, size=size * 0.78)
            y = top + 25
        sheet.rule(y)
        metrics = view["metrics"]
        counts = [str(metrics["claims"]), str(metrics["open"])]
        for index, texts in enumerate(summary_table(view)):
            y += 12
            row([(text, {}) for text in (*texts, *(counts if index == 0 else ("", "")))], y,
                bold=index == 0 or texts[0].endswith("ratio"))
        y += 14
        notes = [_ratio_basis(view), words.quoted(view["account_total"]["note"]),
                 "Whole dollars; the workbook has the cents."]
        if len(view["years"]) > len(years):
            notes.append(f"{len(view['years']) - len(years)} more rows are in the workbook.")
        for text in sheet.wrap(words.line(" ".join(dict.fromkeys(filter(None, notes)))),
                               right - _MARGIN, 8):
            sheet.write(_MARGIN, y, text, 8, color=quiet)
            y += 10

        # Two columns under the table: large losses, then what is open.
        y += 12
        half = (right - _MARGIN - 28) / 2
        floor = _PAGE[1] - _MARGIN - 16
        limit = Decimal(view["settings"]["large_loss"])
        rows = {(c["document_id"], c["row_id"]): c for c in view["claims"]}
        large = [(rows[ref["document_id"], ref["row_id"]], ref["movement"])
                 for ref in view["large_claims"]]
        base = y
        sheet.write(_MARGIN, base, f"Claims of {limit:,.0f} and over", 10, bold=True)
        base += 15
        shown = 0
        for claim, moved in large[:_MAX_LARGE]:
            if base + 10 > floor - 10:
                break
            lost = day(date.fromisoformat(claim["date_of_loss"])) if claim["date_of_loss"] else ""
            sheet.write(_MARGIN, base, sheet.fit(
                words.line(f"{_line(claim['line'])} {claim['number']}, {lost}, "
                           f"{_CLAIM_STATUS[claim['status']].lower()}"
                           f"{'' if claim['trusted'] else ', needs review'}"), half - 70, 9), 9)
            sheet.write(_MARGIN + half, base, _shown_money(claim["incurred"]), 9, bold=True,
                        right=True)
            what = words.line(words.hidden(claim["description"]) or "No description printed")
            since = ""
            if moved:
                since = f"was {_shown_money(moved['from'])} at " + day(
                    date.fromisoformat(moved["since"]))
                sheet.write(_MARGIN + half, base + 10, since, 8, color=quiet, right=True)
            sheet.write(_MARGIN, base + 10, sheet.fit(what, half - (
                sheet.width(since, 8) + 10 if since else 0), 8), 8, color=quiet)
            base += 25
            shown += 1
        if not large:
            sheet.write(_MARGIN, base, "None.", 9, color=quiet)
        elif len(large) > shown:
            sheet.write(_MARGIN, base, f"And {len(large) - shown} more in the workbook.", 8,
                        color=quiet)

        left = _MARGIN + half + 28
        base = y
        sheet.write(left, base, "Open questions", 10, bold=True)
        base += 15
        shown = 0
        for number, item in enumerate(view["attention"], start=1):
            text = sheet.wrap(words.line(words.quoted(item["title"])), half - 18, 9)
            if base + 11 * len(text) > floor - 10:
                break
            sheet.write(left, base, f"{number}.", 9,
                        color=red if item["level"] == "blocking" else quiet)
            for part in text:
                sheet.write(left + 18, base, part, 9)
                base += 11
            base += 4
            shown += 1
        rest = len(view["attention"]) - shown
        if not rest and view["notes"] and base + 8 < floor:
            count = len(view["notes"])
            sheet.write(left, base + 4, f"{count} note{'' if count == 1 else 's'} on runs that tie "
                        f"{'is' if count == 1 else 'are'} in the workbook.", 8, color=quiet)
        if not view["attention"]:
            sheet.write(left, base, "None.", 9, color=quiet)
        elif rest:
            sheet.write(left, base, f"And {rest} more in the workbook.", 8, color=quiet)

        read = [entry for entry in view["documents"] if entry["status"] != "not_read"]
        valued = sorted({entry["valued_at"] for entry in read if entry["valued_at"]})
        foot = f"LossLift. From {len(read)} loss run{'' if len(read) == 1 else 's'}"
        if valued:
            foot += f" valued {listed([day(date.fromisoformat(v)) for v in valued])}"
        sheet.rule(_PAGE[1] - _MARGIN - 10, 0.4)
        sheet.write(_MARGIN, _PAGE[1] - _MARGIN, sheet.fit(foot + ".", right - _MARGIN, 8), 8,
                    color=quiet)
        document.set_metadata({"title": "Account loss summary", "producer": "LossLift",
                               "creator": "LossLift"})
        return document.tobytes(garbage=3, deflate=True)
    finally:
        document.close()
