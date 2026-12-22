"""Build the sample account: one broker email, its attachments, and a scan.

    python -m demo.account_sample [--out DIR] [--check]

An invented paving contractor's renewal submission: five loss runs from four
invented carriers, a second copy of one of them and a schedule of values. Each
PDF is laid out the way a different carrier's system prints, and all of them
are read by the ordinary reader (``core.eml_intake.read_submission`` and
``core.pipeline.run_pipeline``); nothing in ``core`` knows this file exists.

One page of the auto run is a scan. No model is called for it: a recorded
answer is replayed, as the test suite does. One amount in that answer is
planted wrong, 68,400.00 where the page prints 18,400.00, so the carrier's own
total has something to catch.

The claims are the ones in ``tests/workspace_fixtures.py``, which the screens
were designed around. ``--check`` reads the built email and compares the whole
account with that scenario, figure by figure. PDFs are never committed.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator, Mapping, Sequence

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.eml_intake import read_submission  # noqa: E402
from core.extract_vision import DEFAULT_MODEL, recording_extractor, replay_extractor  # noqa: E402
from core.ingest import discard  # noqa: E402
from core.pipeline import edit_claims, run_pipeline, to_records  # noqa: E402
from core.workspace import build_view, evidence_payload  # noqa: E402
from tests import workspace_fixtures as story_of  # noqa: E402

DEFAULT_OUT = Path(__file__).resolve().parent / "out"

INSURED = story_of.INSURED
SUBJECT = "Marlowick Grading & Paving - 1/1/27 renewal submission"
BROKER, BROKER_FIRM = "Dana Whitlock", "Hallowmere Risk Partners"
BROKER_ADDRESS = "dana.whitlock@hallowmere.example"
UNDERWRITER = "submissions@underwriting.example"
SENT = datetime(2026, 12, 14, 9, 41, tzinfo=timezone(timedelta(hours=-5)))

WC, AUTO = "Quillhaven WC loss run 2022-2026.pdf", "Dunmarrow auto losses.pdf"
GL_OLD, GL_NOW = "GL loss run - prior carrier.pdf", "Fennick GL 2025-2026.pdf"
GL_PRIOR, WC_COPY = "Fennick GL 2025 at year end.pdf", "WC loss run (copy).pdf"
SCHEDULE = "Schedule of values 2027.xlsx"
EMAIL = "Marlowick renewal submission.eml"
RECORDINGS = "recordings"

#: The page of the auto run that is a scan, and the amount misread on it.
SCANNED_PAGE = 3
PLANTED = {"document": AUTO, "page": SCANNED_PAGE, "claim_number": story_of.MISREAD,
           "field": "incurred_total", "printed": "18,400.00", "read": "68,400.00"}

LANDSCAPE = (792, 612)
Color = tuple[float, float, float]
BLACK: Color = (0, 0, 0)


@dataclass(frozen=True)
class Sample:
    email_path: Path
    recordings_dir: Path
    #: Typed premiums by term key: every term but GL 2026.
    premiums: dict[str, Decimal]
    note: str
    #: What the intake screen shows before anything is read.
    preview: dict[str, Any]
    #: The one amount planted wrong: document, page, claim, field, printed, read.
    planted: dict[str, Any]


# --------------------------------------------------------------------------
# Claims
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    number: str
    loss: date
    reported: date
    paid: Decimal
    reserve: Decimal
    recovery: Decimal
    who: str
    what: str
    page: int

    @property
    def incurred(self) -> Decimal:
        return self.paid + self.reserve - self.recovery

    @property
    def open(self) -> bool:
        return bool(self.reserve)

    @property
    def amounts(self) -> tuple[Decimal, ...]:
        return self.paid, self.reserve, self.recovery, self.incurred


def _rows(raw: Sequence[tuple]) -> list[Row]:
    rows = []
    for number, loss, lag, paid, reserve, recovery, who, what, *page in raw:
        lost = date(*loss)
        rows.append(Row(number, lost, lost + timedelta(days=lag),
                        *(Decimal(str(value)) for value in (paid, reserve, recovery)),
                        who, what, page[0] if page else 1))
    return rows


def _by_term(rows: Sequence[Row]) -> list[tuple[int, list[Row]]]:
    years = sorted({row.loss.year for row in rows})
    return [(year, [row for row in rows if row.loss.year == year]) for year in years]


def _sum(rows: Sequence[Row]) -> tuple[Decimal, ...]:
    return tuple(sum(column, Decimal(0)) for column in zip(*(row.amounts for row in rows)))


def _us(day: date) -> str:
    return f"{day:%m/%d/%Y}"


def _term(year: int) -> str:
    return f"01/01/{year} to 01/01/{year + 1}"


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _short(name: str) -> str:
    """A person as a claims system lists one: ``Ostrow, B.``"""
    first, _, last = name.rpartition(" ")
    return f"{last}, {first[0]}."


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------


class Sheet:
    """One page being drawn, in the PDF standard fonts."""

    def __init__(self, document: pymupdf.Document, size: tuple[float, float] = LANDSCAPE,
                 font: str = "helv", bold: str = "hebo", points: float = 7.5) -> None:
        self.page = document.new_page(width=size[0], height=size[1])
        self.font, self.heavy, self.points = font, bold, points

    def write(self, x: float, y: float, text: str, *, size: float | None = None,
              bold: bool = False, color: Color = BLACK, align: str = "left",
              font: str | None = None) -> None:
        if not text:
            return
        size, name = size or self.points, font or (self.heavy if bold else self.font)
        width = pymupdf.get_text_length(text, fontname=name, fontsize=size)
        x -= {"left": 0.0, "right": width, "center": width / 2}[align]
        self.page.insert_text((x, y), text, fontname=name, fontsize=size, color=color)

    def rule(self, x0: float, x1: float, y: float, width: float = 0.5, color: Color = BLACK,
             dashes: str | None = None) -> None:
        self.page.draw_line((x0, y), (x1, y), width=width, color=color, dashes=dashes)

    def fill(self, x0: float, y0: float, x1: float, y1: float, color: Color) -> None:
        self.page.draw_rect((x0, y0, x1, y1), color=None, fill=color)

    def box(self, x0: float, y0: float, x1: float, y1: float, width: float = 0.5,
            color: Color = BLACK) -> None:
        self.page.draw_rect((x0, y0, x1, y1), color=color, width=width)


def _save(document: pymupdf.Document) -> bytes:
    """The same build is the same bytes: no dates, no random identifier."""
    document.set_metadata({})
    if document.xref_get_key(-1, "ID")[0] != "null":
        document.xref_set_key(-1, "ID", "null")
    data = document.tobytes(garbage=3, deflate=True, no_new_id=True)
    document.close()
    return data


@dataclass(frozen=True)
class Column:
    x: float
    label: str
    right: bool = False
    upper: str = ""

    @property
    def align(self) -> str:
        return "right" if self.right else "left"


def _heads(sheet: Sheet, columns: Sequence[Column], y: float, pitch: float, **style: Any) -> None:
    for column in columns:
        sheet.write(column.x, y, column.upper, align=column.align, **style)
        sheet.write(column.x, y + pitch, column.label, align=column.align, **style)


def _cells(sheet: Sheet, columns: Sequence[Column], values: Sequence[str], y: float,
           **style: Any) -> None:
    for column, value in zip(columns, values):
        sheet.write(column.x, y, value, align=column.align, **style)


# --------------------------------------------------------------------------
# Quillhaven Mutual: workers compensation, one section per term
# --------------------------------------------------------------------------

#: Indemnity and expense paid; the rest of the paid amount is medical.
_WC_SPLIT = {
    "QW22-0342": ("6320.00", "815.20"), "QW23-0317": ("17450.00", "2310.00"),
    "QW24-0129": ("1980.00", "0"), "QW24-0290": ("4210.60", "390.00"),
    "QW25-0170": ("3640.00", "275.00"), "QW26-0118": ("1755.45", "0"),
}
_NORTH_CAROLINA = {"QW22-0231", "QW23-0148", "QW24-0082", "QW24-0290", "QW25-0170", "QW26-0205"}

_WC_COLUMNS = (
    Column(36, "Number", upper="Claim"), Column(92, "Employee"),
    Column(184, "Date", upper="Injury"), Column(229, "Date", upper="Reported"),
    Column(274, "State"), Column(298, "Status"), Column(328, "Description of Accident"),
    Column(502, "Paid", True, "Medical"), Column(544, "Paid", True, "Indemnity"),
    Column(585, "Paid", True, "Expense"), Column(629, "Paid", True, "Total"),
    Column(675, "Reserve", True, "Outstanding"), Column(712, "Recovery", True),
    Column(756, "Incurred", True, "Total"),
)
_TEAL, _PALE, _INK = (0.05, 0.31, 0.35), (0.90, 0.945, 0.945), (0.13, 0.16, 0.18)


def _wc_amounts(row: Row) -> tuple[Decimal, ...]:
    indemnity, expense = (Decimal(value) for value in _WC_SPLIT.get(row.number, ("0", "0")))
    return row.paid - indemnity - expense, indemnity, expense, *row.amounts


def workers_compensation() -> bytes:
    rows = _rows(story_of.WC_CLAIMS)
    terms = _by_term(rows)
    pages = (terms[:3], terms[3:])
    document = pymupdf.open()
    for number, sections in enumerate(pages, start=1):
        sheet = Sheet(document, points=7.2)
        # A quill, drawn: the mark beside the name.
        for step in range(5):
            sheet.page.draw_line((40 + step * 2.4, 48 - step * 3.4),
                                 (51 + step * 1.6, 47 - step * 4.6), width=1.3, color=_TEAL)
        sheet.page.draw_line((37, 52), (57, 25), width=1.1, color=_TEAL)
        sheet.write(66, 42, "Quillhaven Mutual", size=17, bold=True, color=_TEAL)
        sheet.write(756, 36, "Workers Compensation Loss Run", size=12, bold=True, color=_INK,
                    align="right")
        sheet.write(756, 49, "Valuation Date: 11/30/2026", size=8.5, color=_INK, align="right")
        sheet.rule(36, 756, 60, 1.6, _TEAL)
        for x, y, label, value in (
            (36, 74, "Named Insured:", INSURED), (36, 86, "Policy Number:", "QWC-7741902"),
            (328, 74, "Line of Business:", "Workers Compensation"),
            (328, 86, "Agency:", f"{BROKER_FIRM} (44-0917)"),
            (630, 86, "Report Run:", "12/02/2026"),
        ):
            sheet.write(x, y, label, size=8, bold=True, color=_INK)
            sheet.write(x + {36: 65, 328: 72, 630: 52}[x], y, value, size=8, color=_INK)
        sheet.fill(32, 98, 760, 121, _TEAL)
        _heads(sheet, _WC_COLUMNS, 107, 9, bold=True, color=(1, 1, 1))
        y = 139.0
        for year, claims in sections:
            sheet.write(36, y, "Policy Period:", bold=True, color=_TEAL)
            sheet.write(92, y, _term(year), bold=True, color=_TEAL)
            y += 15
            for row in claims:
                _cells(sheet, _WC_COLUMNS, (
                    row.number, _short(row.who), _us(row.loss), _us(row.reported),
                    "NC" if row.number in _NORTH_CAROLINA else "VA",
                    "Open" if row.open else "Closed", row.what,
                    *(_money(value) for value in _wc_amounts(row))), y)
                y += 16
            sums = [sum(column, Decimal(0)) for column in zip(*map(_wc_amounts, claims))]
            sheet.fill(32, y - 10, 760, y + 4.5, _PALE)
            sheet.write(36, y, "Term Totals:", bold=True)
            sheet.write(328, y, f"# Claims: {len(claims)}", bold=True)
            _cells(sheet, _WC_COLUMNS[7:], [_money(value) for value in sums], y, bold=True)
            y += 27
        if number == len(pages):
            sums = [sum(column, Decimal(0)) for column in zip(*map(_wc_amounts, rows))]
            sheet.rule(32, 760, y - 11, 1.0, _TEAL)
            sheet.write(36, y, "Report Totals:", size=7.6, bold=True)
            sheet.write(328, y, f"# Claims: {len(rows)}", bold=True)
            _cells(sheet, _WC_COLUMNS[7:], [_money(value) for value in sums], y, bold=True)
            sheet.rule(32, 760, y + 5, 0.5, _TEAL)
            sheet.rule(32, 760, y + 7, 0.5, _TEAL)
        sheet.rule(36, 756, 566, 0.5, _TEAL)
        sheet.write(36, 577, "Quillhaven Mutual Insurance Company   Claim Reporting Services",
                    size=7, color=_INK)
        sheet.write(396, 577, "Confidential. For the named insured and its agent only.", size=7,
                    color=_INK, align="center")
        sheet.write(756, 577, f"Page {number} of {len(pages)}", size=7, color=_INK, align="right")
    return _save(document)


# --------------------------------------------------------------------------
# Dunmarrow Casualty: commercial auto, four printed lines in a box per claim
# --------------------------------------------------------------------------

#: number: (loss type, state, vehicle, cause, driver, adjuster, days open)
_AUTO_FACTS = {
    "BA-220418-01": ("Property Damage", "VA", "Unit 14 dump truck",
                    "Backing", "C. Dunleavy", 214, 61),
    "BA-220907-01": ("Property Damage", "VA", "Unit 22 lowboy tractor",
                    "Lane change", "P. Ruiz-Hale", 209, 148),
    "BA-221130-01": ("Property Damage", "NC", "Unit 11 dump truck",
                    "Falling object", "C. Dunleavy", 214, 22),
    "BA-230314-01": ("Bodily Injury", "VA", "Unit 31 crew cab pickup",
                    "Rear end", "K. Osterberg", 231, 203),
    "BA-230622-01": ("Property Damage", "VA", "Unit 14 dump truck",
                    "Falling object", "M. Tanaka", 214, 35),
    "BA-231011-01": ("Collision", "VA", "Unit 40 service truck",
                    "Fixed object", "L. Weatherby", 209, 49),
    "BA-240208-01": ("Bodily Injury", "VA", "Unit 22 lowboy tractor",
                    "Loss of control", "P. Ruiz-Hale", 231, 317),
    "BA-240530-01": ("Property Damage", "NC", "Unit 33 crew cab pickup",
                    "Sideswipe", "K. Osterberg", 214, 28),
    "BA-240816-01": ("Bodily Injury", "VA", "Unit 16 dump truck",
                    "Left turn", "M. Tanaka", 231, 226),
    "BA-241205-01": ("Collision", "VA", "Unit 31 crew cab pickup",
                    "Backing", "K. Osterberg", 209, 41),
    "BA-250319-01": ("Property Damage", "NC", "Unit 33 crew cab pickup",
                    "Unattended vehicle", "J. Fairbairn", 214, 57),
    "BA-250721-01": ("Bodily Injury", "VA", "Unit 16 dump truck",
                    "Lane change", "M. Tanaka", 231, 0),
    "BA-251014-01": ("Property Damage", "VA", "Unit 11 dump truck",
                    "Falling object", "C. Dunleavy", 209, 33),
    "BA-260226-01": ("Property Damage", "VA", "Unit 40 service truck",
                    "Rear end", "L. Weatherby", 214, 70),
    "BA-260811-01": ("Bodily Injury", "VA", "Unit 27 water truck",
                    "Struck cyclist", "J. Fairbairn", 231, 0),
}
_AUTO_X = (44, 168, 282)
_AUTO_MONEY = (536, 610, 676, 746)
_AUTO_HEADS = (("Claimant Name", "Loss Type", "Accident Description"),
               ("Claim Number", "State", "Insured Vehicle"),
               ("Loss Date", "Report Date", "Cause of Loss"),
               ("Close Date", "Adjuster", "Driver"))
_AUTO_MONEY_HEADS = ("Total Paid", "Outstanding", "Recovery", "Total Incurred")
_AUTO_PITCH = 11.5


def _auto_lines(row: Row) -> tuple[tuple[str, ...], ...]:
    kind, state, vehicle, cause, driver, adjuster, days = _AUTO_FACTS[row.number]
    return ((row.who.upper(), kind, row.what),
            (row.number, state, vehicle, "Open" if row.open else "Closed"),
            (_us(row.loss), _us(row.reported), cause),
            ("" if row.open else _us(row.reported + timedelta(days=days)), f"ADJ {adjuster}",
             driver, *map(_money, row.amounts)))


def _auto_page(document: pymupdf.Document, number: int, pages: int, rows: Sequence[Row]) -> None:
    grey, light = (0.35, 0.35, 0.35), (0.88, 0.88, 0.88)
    sheet = Sheet(document, points=8)
    sheet.write(36, 40, "Dunmarrow Casualty", size=16, font="tibo")
    sheet.write(756, 34, "COMMERCIAL AUTOMOBILE LOSS RUN", size=10.5, bold=True, align="right")
    sheet.write(756, 47, "Valuation Date: 11/30/2026", size=8, align="right")
    sheet.rule(36, 756, 54, 0.8)
    sheet.rule(36, 756, 56.5, 0.8)
    sheet.write(36, 69, f"Named Insured: {INSURED}", size=8)
    sheet.write(330, 69, "Policy Number: BAP-20-55310", size=8)
    sheet.write(756, 69, "Run Date: 12/01/2026", size=8, align="right")
    sheet.write(36, 81, "Producer Code: 08-3316", size=8)
    sheet.write(330, 81, "Report: CL-118", size=8)
    sheet.write(756, 81, "Line of Business: Commercial Auto", size=8, align="right")
    top, deep = 92.0, len(_AUTO_HEADS) * _AUTO_PITCH + 6
    sheet.fill(36, top, 756, top + deep, light)
    sheet.box(36, top, 756, top + deep, 0.6)
    y = top + 12
    for index, labels in enumerate(_AUTO_HEADS):
        for x, label in zip(_AUTO_X, labels):
            sheet.write(x, y, label, bold=True, size=7.5)
        if index == 1:
            sheet.write(420, y, "Status", bold=True, size=7.5)
        if index == 3:
            for x, label in zip(_AUTO_MONEY, _AUTO_MONEY_HEADS):
                sheet.write(x, y, label, bold=True, size=7.5, align="right")
        y += _AUTO_PITCH
    y = top + deep + 20
    for year, claims in _by_term(rows):
        sheet.write(44, y, f"Policy Period: {_term(year)}", bold=True)
        y += 22
        for row in claims:
            sheet.box(36, y - 12, 756, y + 3 * _AUTO_PITCH + 6, 0.5, grey)
            for index, values in enumerate(_auto_lines(row)):
                for x, value in zip(_AUTO_X, values):
                    sheet.write(x, y, value, bold=index == 1 and x == _AUTO_X[0])
                if index == 1:
                    sheet.write(420, y, values[3])
                if index == 3:
                    for x, value in zip(_AUTO_MONEY, values[3:]):
                        sheet.write(x, y, value, align="right")
                y += _AUTO_PITCH
            y += 22
        y += 4
    if number == pages:
        every = _rows(story_of.AUTO_CLAIMS)
        sheet.fill(36, y - 11, 756, y + 6, light)
        sheet.box(36, y - 11, 756, y + 6, 0.6)
        sheet.write(44, y, "Report Totals:", bold=True)
        sheet.write(168, y, f"Claim Count: {len(every)}", bold=True)
        for x, value in zip(_AUTO_MONEY, map(_money, _sum(every))):
            sheet.write(x, y, value, bold=True, align="right")
    sheet.rule(36, 756, 572, 0.4)
    sheet.write(36, 582, "Dunmarrow Casualty Company, Commercial Lines Claims", size=7, color=grey)
    sheet.write(756, 582, f"Page {number} of {pages}", size=7, color=grey, align="right")


def _scan(source: pymupdf.Page) -> bytes:
    """The page as an office scanner returns it: grey, a little crooked, grainy."""
    import numpy as np
    from PIL import Image, ImageFilter

    pixmap = source.get_pixmap(dpi=170, colorspace=pymupdf.csGRAY)
    paper = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
    paper = paper.rotate(0.55, resample=Image.Resampling.BICUBIC, fillcolor=255)
    paper = paper.filter(ImageFilter.GaussianBlur(0.55))
    ink = np.asarray(paper, dtype=np.float32)
    height, width = ink.shape
    chance = np.random.RandomState(20261201)
    grain = chance.normal(0.0, 7.0, ink.shape)
    # Uneven light: the sheet lifts off the glass along its left edge.
    shade = np.linspace(-16, 0, width, dtype=np.float32) + np.linspace(
        0, -7, height, dtype=np.float32)[:, None]
    page = 26 + ink * (222 / 255) + shade + grain
    for _ in range(70):  # dust
        y, x = chance.randint(0, height - 3), chance.randint(0, width - 3)
        page[y:y + chance.randint(1, 3), x:x + chance.randint(1, 3)] -= chance.randint(40, 120)
    out = io.BytesIO()
    Image.fromarray(np.clip(page, 0, 255).astype(np.uint8), "L").save(out, "JPEG", quality=68)
    return out.getvalue()


def commercial_auto() -> bytes:
    rows = _rows(story_of.AUTO_CLAIMS)
    pages = max(row.page for row in rows)
    document = pymupdf.open()
    for number in range(1, pages + 1):
        mine = [row for row in rows if row.page == number]
        if number != SCANNED_PAGE:
            _auto_page(document, number, pages, mine)
            continue
        with pymupdf.open() as paper:
            _auto_page(paper, number, pages, mine)
            picture = _scan(paper[0])
        page = document.new_page(width=LANDSCAPE[0], height=LANDSCAPE[1])
        image = page.insert_image(page.rect, stream=picture)
        # The library names the image at random; name it, so a rebuild is the same file.
        document.xref_set_key(page.xref, "Resources", f"<</XObject<</Im0 {image} 0 R>>>>")
        document.update_stream(page.get_contents()[-1], b"q 792 0 0 612 0 0 cm /Im0 Do Q")
    return _save(document)


def scanned_answer() -> str:
    """What the vision model is recorded as answering for the scanned page.

    Every line is what the page prints, with one amount wrong.
    """
    rows = [row for row in _rows(story_of.AUTO_CLAIMS) if row.page == SCANNED_PAGE]
    headers = [*_AUTO_HEADS[0], *_AUTO_HEADS[1], "Status", *_AUTO_HEADS[2], *_AUTO_HEADS[3],
               *_AUTO_MONEY_HEADS]
    lines = []
    for year, claims in _by_term(rows):
        lines.append({"cells": ["", "", "", f"Policy Period: {_term(year)}",
                                *[""] * (len(headers) - 4)], "kind": "data"})
        for row in claims:
            cells = [value for line in _auto_lines(row) for value in line]
            if row.number == PLANTED["claim_number"]:
                assert cells[-1] == PLANTED["printed"]
                cells[-1] = PLANTED["read"]
            lines.append({"cells": cells, "kind": "data"})
    return json.dumps({
        "headers": headers, "rows": lines, "printed_claim_count": None,
        "valuation_date": "11/30/2026",
        "page_label": {"text": f"Page {SCANNED_PAGE} of 4", "number": SCANNED_PAGE, "of": 4,
                       "position": "footer"},
        "report_heading": "Dunmarrow Casualty COMMERCIAL AUTOMOBILE LOSS RUN",
    })


def _record(pdf: Path, recordings: Path) -> None:
    """Keep the answer under the key the app's own vision reader looks up."""
    answer = SimpleNamespace(text=scanned_answer())
    client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **_: answer))
    recording_extractor(recordings, client=client, model=DEFAULT_MODEL)(pdf, [SCANNED_PAGE])


# --------------------------------------------------------------------------
# Ostermead Indemnity: general liability, an old system's line printer listing
# --------------------------------------------------------------------------

_LISTING = (
    Column(36, "CLAIM NO"), Column(114, "DATE", upper="LOSS"), Column(184, "DATE", upper="REPORT"),
    Column(242, "CLAIMANT"), Column(358, "DESCRIPTION"), Column(552, "ST"),
    Column(626, "PAID", True, "TOTAL"), Column(676, "RESERVE", True, "O/S"),
    Column(712, "RECOV", True), Column(766, "INCURRED", True, "TOTAL"),
)


def general_liability_listing() -> bytes:
    rows = _rows(story_of.GL_OLD_CLAIMS)
    document = pymupdf.open()
    sheet = Sheet(document, font="cour", bold="cobo", points=7.6)
    sheet.write(36, 38, "Ostermead Indemnity", size=11, bold=True)
    sheet.write(400, 38, "GENERAL LIABILITY LOSS EXPERIENCE", size=9, align="center")
    sheet.write(766, 38, "PAGE 1 OF 1", align="right")
    sheet.write(36, 52, "RPT GLX0410R")
    sheet.write(766, 52, "RUN DATE 07/08/2026", align="right")
    sheet.write(36, 72, f"NAMED INSURED: {INSURED}")
    sheet.write(470, 72, "VALUATION DATE: 06/30/2026")
    sheet.write(36, 84, "POLICY NUMBER: OGL-338814")
    sheet.write(470, 84, "LINE OF BUSINESS: GENERAL LIABILITY")
    sheet.rule(36, 766, 94, 0.6, dashes="[3 2] 0")
    _heads(sheet, _LISTING, 104, 10)
    sheet.rule(36, 766, 119, 0.6, dashes="[3 2] 0")
    y = 135.0
    for year, claims in _by_term(rows):
        sheet.write(36, y, "POLICY PERIOD:")
        sheet.write(114, y, f"01/01/{year} TO")
        sheet.write(184, y, f"01/01/{year + 1}")
        y += 18
        for row in claims:
            _cells(sheet, _LISTING, (
                row.number, _us(row.loss), _us(row.reported), row.who.upper(), row.what.upper(),
                "O" if row.open else "C", *map(_money, row.amounts)), y)
            y += 12
        sheet.rule(560, 766, y - 7, 0.4, dashes="[3 2] 0")
        y += 4
        sheet.write(36, y, "TERM TOTALS:")
        sheet.write(358, y, f"# CLAIMS: {len(claims)}")
        _cells(sheet, _LISTING[6:], [_money(value) for value in _sum(claims)], y)
        y += 28
    sheet.rule(560, 766, y - 10, 0.4, dashes="[3 2] 0")
    sheet.write(36, y, "REPORT TOTALS:", bold=True)
    sheet.write(358, y, f"# CLAIMS: {len(rows)}", bold=True)
    _cells(sheet, _LISTING[6:], [_money(value) for value in _sum(rows)], y, bold=True)
    sheet.write(400, 570, "*** END OF REPORT ***", align="center")
    return _save(document)


# --------------------------------------------------------------------------
# Fennick Casualty: general liability, a typeset statement, two valuations
# --------------------------------------------------------------------------

_STATEMENT = (
    Column(48, "Claim No."), Column(110, "Loss Date"), Column(172, "Claimant"),
    Column(276, "Loss Description"), Column(444, "Status"), Column(484, "Reported"),
    Column(588, "Paid", True), Column(642, "Reserve", True), Column(690, "Recoveries", True),
    Column(744, "Incurred", True),
)


def general_liability_statement(raw: Sequence[tuple], valued: date, run: date) -> bytes:
    rows = _rows(raw)
    maroon, soft = (0.42, 0.09, 0.13), (0.965, 0.95, 0.935)
    document = pymupdf.open()
    sheet = Sheet(document, font="tiro", bold="tibo", points=8.6)
    sheet.write(396, 46, "Fennick Casualty", size=20, bold=True, color=maroon, align="center")
    sheet.write(396, 62, "General Liability Loss Run", size=11, font="tiit", align="center")
    sheet.rule(48, 744, 72, 0.5, maroon)
    sheet.rule(48, 744, 74, 1.4, maroon)
    for y, left, right in (
        (92, ("Insured:", INSURED), ("Policy Number:", "FCG-0091265")),
        (106, ("Line of Business:", "General Liability"), ("Valued as of:", _us(valued))),
        (120, ("Producer:", BROKER_FIRM), ("Prepared:", _us(run))),
    ):
        for x, indent, (label, value) in ((48, 82, left), (540, 78, right)):
            sheet.write(x, y, label, size=9.5, bold=True)
            sheet.write(x + indent, y, value, size=9.5)
    sheet.rule(48, 744, 138, 0.9)
    _heads(sheet, _STATEMENT, 139, 12, bold=True)
    sheet.rule(48, 744, 157, 0.5)
    y, terms = 176.0, _by_term(rows)
    for year, claims in terms:
        for x, text in ((48, "Policy Term:"), (110, f"01/01/{year} to"),
                        (172, f"01/01/{year + 1}")):
            sheet.write(x, y, text, bold=True, color=maroon, size=9)
        y += 17
        for index, row in enumerate(claims):
            if index % 2 == 0:
                sheet.fill(44, y - 10.5, 748, y + 4.5, soft)
            _cells(sheet, _STATEMENT, (
                row.number, _us(row.loss), row.who, row.what, "Open" if row.open else "Closed",
                _us(row.reported), *(f"${_money(value)}" for value in row.amounts)), y)
            y += 15
        if len(terms) == 1:  # the report total says the same
            y += 14
            break
        sheet.rule(48, 744, y - 8, 0.5)
        y += 5
        sheet.write(48, y, "Term Totals:", bold=True)
        sheet.write(276, y, f"# Claims: {len(claims)}", bold=True)
        _cells(sheet, _STATEMENT[6:], [f"${_money(value)}" for value in _sum(claims)], y,
               bold=True)
        y += 30
    sheet.rule(48, 744, y - 13, 0.9)
    sheet.write(48, y, "Report Totals:", bold=True)
    sheet.write(276, y, f"# Claims: {len(rows)}", bold=True)
    _cells(sheet, _STATEMENT[6:], [f"${_money(value)}" for value in _sum(rows)], y, bold=True)
    sheet.rule(48, 744, y + 6, 0.9)
    sheet.rule(48, 744, 562, 0.5, maroon)
    sheet.write(48, 574, "Fennick Casualty Company", size=8)
    sheet.write(396, 574, "Loss information is subject to change without notice.", size=8,
                font="tiit", align="center")
    sheet.write(744, 574, "Page 1 of 1", size=8, align="right")
    return _save(document)


# --------------------------------------------------------------------------
# The schedule of values, and the email
# --------------------------------------------------------------------------


def schedule_of_values() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "SOV 2027"
    sheet.append([INSURED])
    sheet.append(["Schedule of values, effective 01/01/2027"])
    sheet.append([])
    heads = ["Loc", "Description", "Address", "State", "Year built", "Construction", "Sq ft",
             "Building", "Contents", "Equipment", "Total"]
    sheet.append(heads)
    for number, (what, where, state, built, kind, area, *values) in enumerate((
        ("Main office and shop", "Lot 7, Haul Road", "VA", 1998, "Masonry", 14200,
         1850000, 240000, 310000),
        ("Equipment yard and wash bay", "Lot 9, Haul Road", "VA", 2006, "Metal", 6100,
         520000, 35000, 1475000),
        ("Asphalt lab trailer", "Lot 9, Haul Road", "VA", 2014, "Frame", 720, 88000, 61000, 0),
        ("Salt and aggregate shed", "Rail Spur 2", "VA", 2011, "Metal", 4800, 265000, 90000, 0),
        ("Satellite yard", "Mill Pond Lane", "NC", 2019, "Metal", 3900, 410000, 28000, 640000),
    ), start=1):
        row = number + 4
        sheet.append([number, what, where, state, built, kind, area, *values,
                      f"=SUM(H{row}:J{row})"])
    sheet.append(["Total", *[None] * 6, *(f"=SUM({c}5:{c}9)" for c in "HIJK")])
    sheet["A1"].font = Font(bold=True, size=14)
    for cell in sheet[4]:
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="E4E7EB")
    for cell in sheet[10]:
        cell.font = Font(bold=True)
    for letter, width in zip("ABCDEFGHIJK", (6, 30, 20, 7, 11, 14, 9, 13, 13, 13, 14)):
        sheet.column_dimensions[letter].width = width
    for row in sheet.iter_rows(min_row=5, max_row=10, min_col=7, max_col=11):
        for cell in row:
            cell.number_format = "#,##0"
    sheet.freeze_panes = "C5"
    raw = io.BytesIO()
    workbook.save(raw)
    # The library stamps the time of saving into the file; fix it.
    fixed = io.BytesIO()
    with zipfile.ZipFile(raw) as source, zipfile.ZipFile(fixed, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            if name == "docProps/core.xml":
                data = re.sub(rb"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", b"2026-12-11T16:05:00Z", data)
            entry = zipfile.ZipInfo(name, (2026, 12, 11, 16, 5, 0))
            entry.compress_type, entry.create_system = zipfile.ZIP_DEFLATED, 0
            target.writestr(entry, data)
    return fixed.getvalue()


_BODY = f"""\
Hi,

Attached is the renewal submission for {INSURED}, effective 1/1/2027. They are
a paving and grading contractor, about 60 field staff, working mostly in
Virginia with some North Carolina.

- Workers comp: Quillhaven, five years on one run
- Auto: Dunmarrow, five years. One page came to us as a scan
- GL: the prior carrier's run, and Fennick for 2025 and 2026. I also put in
  Fennick's run from last year end
- Schedule of values for 2027

We are looking for GL, auto and workers comp terms by Friday if you can.

Thanks,
{BROKER}
{BROKER_FIRM}
"""

#: The attachments in the order the broker sent them, with the intake screen's note.
_FILES = (
    (WC, "Workers\u2019 comp, five years"),
    (AUTO, "Auto, five years, one page a scan"),
    (GL_OLD, "General liability, 2022 and 2024"),
    (GL_NOW, "General liability, 2025 and 2026"),
    (GL_PRIOR, "The same policy, valued a year ago"),
    (WC_COPY, "The first file again"),
    (SCHEDULE, "Not a loss run"),
)


def _email(files: Mapping[str, bytes]) -> bytes:
    message = EmailMessage()
    message["From"] = f"{BROKER} <{BROKER_ADDRESS}>"
    message["To"] = UNDERWRITER
    message["Subject"] = SUBJECT
    message["Date"] = SENT
    message["Message-ID"] = "<20261214094100.renewal@hallowmere.example>"
    message.set_content(_BODY)
    for name, _ in _FILES:
        subtype = ("pdf" if name.endswith(".pdf")
                   else "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        message.add_attachment(files[name], maintype="application", subtype=subtype, filename=name)
    message.set_boundary("=_marlowick_renewal_2027")
    return message.as_bytes()


def build_files() -> dict[str, bytes]:
    """Every attachment by name."""
    comp = workers_compensation()
    return {
        WC: comp, AUTO: commercial_auto(), GL_OLD: general_liability_listing(),
        GL_NOW: general_liability_statement(
            story_of.GL_2025_CLAIMS + story_of.GL_2026_CLAIMS, date(2026, 11, 30),
            date(2026, 12, 3)),
        GL_PRIOR: general_liability_statement(
            story_of.GL_2025_PRIOR, date(2025, 12, 31), date(2026, 1, 9)),
        WC_COPY: comp, SCHEDULE: schedule_of_values(),
    }


def build_sample(out_dir: Path) -> Sample:
    """Write the email, its attachments and the recorded scan to ``out_dir``."""
    out = Path(out_dir)
    loose, recordings = out / "attachments", out / RECORDINGS
    loose.mkdir(parents=True, exist_ok=True)
    files = build_files()
    for name, data in files.items():
        (loose / name).write_bytes(data)
    for stale in recordings.glob("*.json"):  # an older build's scan
        stale.unlink()
    _record(loose / AUTO, recordings)
    email = out / EMAIL
    email.write_bytes(_email(files))
    return Sample(
        email_path=email, recordings_dir=recordings, premiums=story_of.scenario_premiums(),
        note=story_of.SAMPLE["sample_note"],
        preview={"from": BROKER, "subject": SUBJECT, "received": SENT.date().isoformat(),
                 "files": [{"name": name, "note": note} for name, note in _FILES]},
        planted=dict(PLANTED))


def sample_extractor(sample: Sample) -> Callable[..., Any]:
    """The vision reader for this sample: its recorded answer, never a model."""
    return replay_extractor(sample.recordings_dir, model=DEFAULT_MODEL)


# --------------------------------------------------------------------------
# Reading it back
# --------------------------------------------------------------------------


@dataclass
class Reading:
    """The sample as the app reads it: submission, results and staged files."""

    submission: Any
    results: dict[str, Any]
    staged: dict[str, Path]
    sample: Sample = field(repr=False)

    def named(self, filename: str) -> Any:
        return next(r for r in self.results.values()
                    if r.document.source_filename == filename)

    def view(self) -> dict[str, Any]:
        return build_view(self.submission, self.results, request=story_of.scenario_request(),
                          premiums=self.sample.premiums, account_label=story_of.SAMPLE[
                              "account_label"], sample_note=self.sample.note)

    def correct(self) -> None:
        """Put the printed amount in the one cell the scan got wrong."""
        planted = self.sample.planted
        result = self.named(planted["document"])
        records = to_records(result.document)
        for record in records:
            if record["claim_number"] == planted["claim_number"]:
                record[planted["field"]] = planted["printed"]
        edit_claims(result, records)


@contextlib.contextmanager
def read_sample(sample: Sample) -> Iterator[Reading]:
    """Read the saved email exactly as the app reads one, then delete the copies."""
    with tempfile.TemporaryDirectory() as profiles:
        submission, done = read_submission(
            sample.email_path.read_bytes(),
            lambda staged: run_pipeline(staged, profiles_dir=Path(profiles), use_vision=True,
                                        vision_extractor=sample_extractor(sample)))
        try:
            yield Reading(submission, {key: result for key, (_, result) in done.items()},
                          {key: staged.path for key, (staged, _) in done.items()}, sample)
        finally:
            for staged, _ in done.values():
                discard(staged)


def expected_view(*, corrected: bool = False) -> dict[str, Any]:
    """The account the screens were designed around, built from objects."""
    submission, results = story_of.scenario(corrected=corrected)
    return build_view(submission, results, request=story_of.scenario_request(),
                      premiums=story_of.scenario_premiums(), **story_of.SAMPLE)


def story(view: Mapping[str, Any]) -> dict[str, Any]:
    """What an account says, without the ids and pages that depend on the layout."""
    names = {entry["id"]: entry["filename"] for entry in view["documents"]}
    drop = {"id", "attachment_id", "sha256", "document_id", "claim_row_id", "request_id", "page",
            "row_id", "history"}

    def plain(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {key: ([names.get(one, one) for one in item] if key == "document_ids"
                          else plain(item)) for key, item in value.items() if key not in drop}
        return [plain(item) for item in value] if isinstance(value, list) else value

    kept = {key: plain(view[key]) for key in (
        "account_label", "sample_note", "account", "settings", "metrics", "lines", "documents",
        "years", "line_totals", "account_total", "request_message")}
    kept["attention"] = [
        {key: re.sub(r"on page \d+", "on its page", str(item[key]))
         for key in ("kind", "level", "title", "detail", "delta", "rule")}
        for item in view["attention"]]
    kept["large"] = sorted((
        next(c["number"] for c in view["claims"]
             if (c["document_id"], c["row_id"]) == (ref["document_id"], ref["row_id"])),
        str(ref["movement"] and (ref["movement"]["from"], ref["movement"]["to"])))
        for ref in view["large_claims"])
    kept["claims"] = sorted((
        {key: claim[key] for key in (
            "number", "line", "carrier", "policy", "year", "date_of_loss", "date_reported",
            "status", "paid", "reserve", "recovery", "incurred", "valued_at", "development",
            "method", "trusted", "dropped", "edits")}
        | {"description": (claim["description"] or "").upper()}
        for claim in view["claims"]), key=lambda claim: (claim["number"], claim["valued_at"]))
    return kept


def differences(real: Any, wanted: Any, where: str = "") -> list[str]:
    """Every place two stories disagree."""
    if isinstance(real, dict) and isinstance(wanted, dict):
        return [line for key in {**wanted, **real}
                for line in differences(real.get(key), wanted.get(key), f"{where}.{key}")]
    if isinstance(real, list) and isinstance(wanted, list) and len(real) == len(wanted):
        return [line for index, pair in enumerate(zip(real, wanted))
                for line in differences(*pair, f"{where}[{index}]")]
    return [] if real == wanted else [f"{where.lstrip('.')}: read {real!r}, expected {wanted!r}"]


def marked(reading: Reading) -> dict[str, tuple[int, int, int]]:
    """By file: claims, claims whose row is found again, and whose incurred cell is."""
    counts = {}
    for key, result in reading.results.items():
        rows = cells = 0
        for claim in result.document.claims:
            shown = evidence_payload(result, reading.staged[key], row_id=claim.row_id,
                                     field="incurred_total")
            rows += shown["box"] is not None
            cells += shown["cell_box"] is not None
        counts[result.document.source_filename] = (len(result.document.claims), rows, cells)
    return counts


def _report(view: Mapping[str, Any]) -> None:
    head = f"{'File':<38}{'Status':<14}{'Claims':>6}{'Printed':>14}{'Read':>14}{'Off by':>12}"
    print(head, "-" * len(head), sep="\n")
    for entry in view["documents"]:
        tie = entry["tie"]
        money = [f"{Decimal(tie[key]):,.2f}" for key in ("printed", "extracted", "delta")
                 ] if tie else ["", "", ""]
        status = entry["status"] if entry["status"] != "not_read" else entry["outcome"]
        print(f"{entry['filename']:<38}{status:<14}{entry['claims'] or '':>6}"
              f"{money[0]:>14}{money[1]:>14}{money[2]:>12}")
    print()
    print(f"{view['account']['name']}: {view['account']['status_label']}")
    print(f"{'':<12}" + "".join(f"{line:>24}" for line in view["lines"]))
    for year in view["years"]:
        cells = []
        for line in view["lines"]:
            cell = year["cells"][line]
            cells.append(cell["state"] if cell["incurred"] is None
                         else f"{Decimal(cell['incurred']):,.2f} {cell['state']}")
        print(f"{year['label']:<12}" + "".join(f"{cell:>24}" for cell in cells))
    print()
    for item in view["attention"]:
        print(f"  {item['level']:<9}{item['title']}")


def check(sample: Sample, *, quiet: bool = False) -> list[str]:
    """Read the built email and list everything that is not as designed."""
    problems: list[str] = []
    with read_sample(sample) as reading:
        for corrected in (False, True):
            if corrected:
                reading.correct()
            view = reading.view()
            if not quiet:
                print("\nAfter the misread amount is corrected\n" if corrected else "")
                _report(view)
            problems += [("corrected: " if corrected else "") + line for line in differences(
                story(view), story(expected_view(corrected=corrected)))]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true",
                        help="also read it back and compare it with the designed account")
    args = parser.parse_args(argv)
    sample = build_sample(args.out)
    print(f"Wrote {sample.email_path}")
    if not args.check:
        return 0
    problems = check(sample)
    print()
    for line in problems[:40]:
        print(f"MISMATCH  {line[:300]}")
    if len(problems) > 40:
        print(f"MISMATCH  and {len(problems) - 40} more")
    print("Not as designed." if problems else "Everything reads as designed.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
