"""A synthetic account built from objects, for the workspace tests and samples.

One paving contractor, three lines, five policy years, shaped like
``docs/account-workspace.md`` describes: an auto run with one amount misread by
50,000.00, an older GL run holding 2022 and 2024 and nothing for 2023, a prior
valuation of GL 2025 that shows one claim developing and one that later went
missing, a second copy of one file and a spreadsheet that is not a loss run.

No PDF is built and none is read, so nothing here needs the PDF library. Every
name, number and amount is invented.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from core.eml_intake import REASON_UNSUPPORTED
from core.loss_history import HistoryRequest, term_key
from core.reconcile import reconcile
from core.schema import (
    Claim,
    ClaimStatus,
    ExtractionMethod,
    LineOfBusiness,
    LossRunDocument,
    RawRow,
    RawTable,
    SourceMethod,
)
from core.submission import Attachment, IntakeOutcome, ProcessingState, Submission

INSURED = "Marlowick Grading & Paving LLC"
AS_OF = date(2026, 12, 14)
MONEY = ("paid_total", "reserve_total", "recovery_total", "incurred_total")


def year(start: int, *, month: int = 1) -> tuple[date, date]:
    return date(start, month, 1), date(start + 1, month, 1)


def claim(number: str, loss: date | None, paid="0", reserve="0", recovery="0", incurred=None,
          *, status=None, page: int = 1, row: int | None = None, **fields) -> Claim:
    """One claim whose figures add up unless ``incurred`` is given."""
    def amount(value):
        return None if value is None else Decimal(value)

    paid, reserve, recovery = amount(paid), amount(reserve), amount(recovery)
    if incurred is None and None not in (paid, reserve):
        incurred = paid + reserve - (recovery or 0)
    if status is None:
        status = ClaimStatus.OPEN if reserve else ClaimStatus.CLOSED
    return Claim(claim_number=number, date_of_loss=loss, claim_status=status, paid_total=paid,
                 reserve_total=reserve, recovery_total=recovery, incurred_total=amount(incurred),
                 source_page=page, source_row=row, **fields)


def document(name: str, claims, *, line=LineOfBusiness.GL, terms=(), valued=None,
             insured=INSURED, carrier="Ostermead Indemnity", policy="OGL-1", totals=None,
             **fields) -> LossRunDocument:
    """A loss run printing its own totals: the true ones unless told otherwise."""
    claims = list(claims)
    if totals is None:
        totals = {field: sum((getattr(c, field) or Decimal(0) for c in claims), Decimal(0))
                  for field in MONEY}
    pages = fields.pop("page_count", max((c.source_page or 1 for c in claims), default=1))
    return LossRunDocument(
        document_id=fields.pop("document_id", name), source_filename=name,
        file_sha256=hashlib.sha256(name.encode()).hexdigest(), carrier=carrier,
        named_insured=insured, policy_number=policy, line_of_business=line,
        policy_periods=list(terms), policy_period_start=min((t[0] for t in terms), default=None),
        policy_period_end=max((t[1] for t in terms), default=None), valuation_date=valued,
        claims=claims, printed_totals=totals, page_count=pages,
        processed_pages=fields.pop("processed_pages", list(range(1, pages + 1))), **fields)


def result(doc: LossRunDocument, *, needs_mapping: bool = False, tables=()) -> SimpleNamespace:
    """What the pipeline hands over, with the real reconciliation run on it."""
    return SimpleNamespace(document=doc, reconciliation=reconcile(doc), tables=list(tables),
                           needs_mapping=needs_mapping)


def results(*documents: LossRunDocument) -> dict[str, SimpleNamespace]:
    return {doc.document_id: result(doc) for doc in documents}


def total_table(doc: LossRunDocument, page: int, row: int) -> RawTable:
    cells = ["Report Totals", *(f"{doc.printed_totals[field]:,.2f}" for field in MONEY)]
    return RawTable(page=page, headers=["Claim", "Paid", "Reserve", "Recovery", "Incurred"],
                    total_rows=[RawRow(cells=cells, page=page, line_index=row, kind="total",
                                       bbox=(40.0, 500.0, 750.0, 510.0))])


# (number, loss, days to report, paid, reserve, recovery, claimant, description)
WC_CLAIMS = (
    ("QW22-0107", (2022, 2, 9), 1, 1240, 0, 0, "Bram Ostrow", "Strained lower back lifting curb form"),
    ("QW22-0231", (2022, 5, 17), 0, 684.5, 0, 0, "Teo Lindqvist", "Asphalt splash, burn to left forearm"),
    ("QW22-0342", (2022, 8, 3), 2, 18975.2, 0, 0, "Nils Ferrante", "Fell from lowboy trailer, fractured wrist"),
    ("QW22-0418", (2022, 10, 21), 1, 412, 0, 0, "Oda Castellan", "Foreign body in eye while saw cutting"),
    ("QW23-0055", (2023, 1, 30), 3, 2310.75, 0, 0, "Ivo Marchetti", "Slipped on ice in equipment yard"),
    ("QW23-0148", (2023, 4, 12), 0, 965, 0, 0, "Pell Granger", "Finger pinched in paver screed extension"),
    ("QW23-0263", (2023, 7, 6), 1, 3120.4, 0, 0, "Rune Adebayo", "Heat exhaustion during night paving"),
    ("QW23-0317", (2023, 9, 14), 4, 41860, 0, 2500, "Anselm Koury", "Struck by reversing loader, knee surgery"),
    ("QW24-0082", (2024, 3, 5), 1, 540.25, 0, 0, "Teo Lindqvist", "Laceration to hand from wire mesh"),
    ("QW24-0129", (2024, 4, 23), 2, 7415, 0, 0, "Marit Szabo", "Shoulder strain operating plate compactor"),
    ("QW24-0208", (2024, 6, 18), 0, 1088, 0, 0, "Dov Hallinan", "Burn to ankle, tack coat overspray"),
    ("QW24-0290", (2024, 9, 9), 6, 12640.6, 0, 0, "Bram Ostrow", "Twisted knee stepping off roller"),
    ("QW24-0351", (2024, 11, 19), 1, 230, 0, 0, "Ivo Marchetti", "Insect sting, clinic visit only"),
    ("QW25-0044", (2025, 2, 11), 1, 1875.3, 0, 0, "Pell Granger", "Bruised foot, dropped jack stand"),
    ("QW25-0170", (2025, 5, 28), 2, 9320, 6500, 0, "Halle Brandvold", "Herniated disc shoveling hot mix"),
    ("QW25-0226", (2025, 8, 15), 0, 455.8, 0, 0, "Rune Adebayo", "Dehydration, treated and released"),
    ("QW26-0039", (2026, 2, 24), 1, 760, 0, 0, "Dov Hallinan", "Cut to forearm changing cutting edge"),
    ("QW26-0118", (2026, 5, 7), 3, 5210.45, 14000, 0, "Emeric Vance", "Fractured ankle in open trench"),
    ("QW26-0205", (2026, 9, 2), 1, 325, 900, 0, "Marit Szabo", "Wrist strain, hand raking asphalt"),
)
#: Indemnity and expense paid on a WC claim; the rest of its paid amount is medical.
WC_SPLIT = {
    "QW22-0342": ("6320.00", "815.20"), "QW23-0317": ("17450.00", "2310.00"),
    "QW24-0129": ("1980.00", "0"), "QW24-0290": ("4210.60", "390.00"),
    "QW25-0170": ("3640.00", "275.00"), "QW26-0118": ("1755.45", "0"),
}
AUTO_CLAIMS = (
    ("BA-220418-01", (2022, 4, 18), 2, 3480, 0, 0, "Lorna Tisdale", "Dump truck backed into parked car", 1),
    ("BA-220907-01", (2022, 9, 7), 1, 6125.9, 0, 1200, "Velmora Produce", "Sideswipe merging on interstate", 1),
    ("BA-221130-01", (2022, 11, 30), 0, 890, 0, 0, "Rhea Penhallow", "Tailgate chain cracked windshield", 1),
    ("BA-230314-01", (2023, 3, 14), 3, 11240, 0, 0, "Wendell Aoki", "Rear-ended sedan at work zone taper", 1),
    ("BA-230622-01", (2023, 6, 22), 1, 2075.6, 0, 0, "Hollis Reyna", "Loose aggregate damaged following car", 2),
    ("BA-231011-01", (2023, 10, 11), 5, 4310, 0, 0, "Insured", "Service truck struck bollard at supplier", 2),
    ("BA-240208-01", (2024, 2, 8), 1, 27950, 0, 4000, "Farrah Quist", "Tractor and lowboy jackknifed on ramp", 2),
    ("BA-240530-01", (2024, 5, 30), 2, 1360, 0, 0, "Milo Trent", "Mirror strike on delivery van", 2),
    ("BA-240816-01", (2024, 8, 16), 1, 18400, 0, 0, "Greta Holloway", "Left turn collision hauling to plant", 3),
    ("BA-241205-01", (2024, 12, 5), 0, 975.25, 0, 0, "Insured", "Backed into guardrail in fog", 3),
    ("BA-250319-01", (2025, 3, 19), 4, 5640, 0, 0, "Ansel Whitcombe", "Pickup rolled into retaining wall", 3),
    ("BA-250721-01", (2025, 7, 21), 1, 2210, 3500, 0, "Corinne Baptiste", "Lane change contact with motorcycle", 4),
    ("BA-251014-01", (2025, 10, 14), 2, 1480, 0, 0, "Merrowby Foods", "Spilled load, two cars damaged", 4),
    ("BA-260226-01", (2026, 2, 26), 1, 3895.4, 0, 0, "Tobin Marsh", "Rear-ended at a red light", 4),
    ("BA-260811-01", (2026, 8, 11), 0, 6500, 40000, 0, "Ines Fairweather", "Water truck struck cyclist, broken collarbone", 4),
)
GL_OLD_CLAIMS = (
    ("OGL-22-311", (2022, 3, 29), 9, 2650, 0, 0, "Larkmere HOA", "Tack coat overspray on parked vehicles"),
    ("OGL-22-347", (2022, 7, 12), 14, 14200, 0, 0, "Delphine Orr", "Trip on temporary asphalt ramp"),
    ("OGL-22-402", (2022, 10, 4), 3, 5875.5, 0, 0, "Cobble Lane Dental", "Severed irrigation line, flooded entry"),
    ("OGL-24-118", (2024, 4, 2), 6, 31400, 0, 0, "Corrin Valley Utilities", "Cut communications conduit while milling"),
    ("OGL-24-156", (2024, 6, 25), 21, 0, 0, 0, "Marguerite Sole", "Dust damage to pool and patio"),
    ("OGL-24-203", (2024, 9, 17), 2, 6420, 11500, 0, "Ephraim Stroud", "Fell at unmarked grade change"),
)
GL_2025_CLAIMS = (
    ("FC-25-0088", (2025, 3, 11), 5, 1925, 0, 0, "Saltmarsh Storage", "Gate damaged by skid steer"),
    ("FC-25-0131", (2025, 5, 20), 30, 18500, 110000, 0, "Odette Rainier", "Drainage alleged to flood basement"),
    ("FC-25-0174", (2025, 8, 6), 2, 4480, 0, 0, "Pinegate Plaza", "Fresh sealcoat tracked into stores"),
    ("FC-25-0219", (2025, 11, 13), 8, 2760, 3000, 0, "Lucan Pryor", "Trip over traffic cone base"),
)
GL_2026_CLAIMS = (
    ("FC-26-0047", (2026, 3, 18), 4, 3140, 0, 0, "Wrenhollow HOA", "Mailbox cluster struck by grader"),
    ("FC-26-0102", (2026, 6, 9), 11, 850, 9500, 0, "Imogen Farrow", "Wheel damage at raised manhole"),
    ("FC-26-0139", (2026, 9, 22), 1, 0, 2500, 0, "Tarnwick School", "Fence damaged by excavator swing"),
)
#: The prior valuation of GL 2025: one claim since grown, one since gone.
GL_2025_PRIOR = (
    ("FC-25-0088", (2025, 3, 11), 5, 1925, 0, 0, "Saltmarsh Storage", "Gate damaged by skid steer"),
    ("FC-25-0131", (2025, 5, 20), 30, 5000, 40000, 0, "Odette Rainier", "Drainage alleged to flood basement"),
    ("FC-25-0152", (2025, 6, 27), 7, 0, 12500, 0, "Basil Thorne", "Stepped in uncured concrete, ankle"),
    ("FC-25-0174", (2025, 8, 6), 2, 2100, 1900, 0, "Pinegate Plaza", "Fresh sealcoat tracked into stores"),
    ("FC-25-0219", (2025, 11, 13), 8, 0, 5000, 0, "Lucan Pryor", "Trip over traffic cone base"),
)
MISREAD = "BA-240816-01"


def _read(rows, *, scanned: int | None = None, per_page: int = 12) -> list[Claim]:
    claims = []
    for index, (number, loss, lag, paid, reserve, recovery, who, what, *page) in enumerate(rows):
        lost = date(*loss)
        page = page[0] if page else 1 + index // per_page
        vision = page == scanned
        claims.append(claim(
            number, lost, *(f"{Decimal(str(v)):.2f}" for v in (paid, reserve, recovery)),
            page=page, row=8 + index % per_page, claimant_name=who, loss_description=what,
            date_reported=lost + timedelta(days=lag),
            source_method=SourceMethod.VISION if vision else SourceMethod.DIGITAL,
            source_bbox=None if vision else (40.0, 120.0 + 12 * (index % per_page), 750.0,
                                             129.0 + 12 * (index % per_page)),
            raw_cells={"claim_number": number, "paid_total": f"{Decimal(str(paid)):,.2f}",
                       "reserve_total": f"{Decimal(str(reserve)):,.2f}"},
        ))
    return claims


def wc_claims() -> list[Claim]:
    """The WC claims, whose carrier prints medical, indemnity and expense apart."""
    claims = _read(WC_CLAIMS)
    for one in claims:
        one.paid_indemnity, one.paid_expense = map(Decimal, WC_SPLIT.get(
            one.claim_number, ("0", "0")))
        one.paid_medical = one.paid_total - one.paid_indemnity - one.paid_expense
    return claims


def correct(claim: Claim, field: str, value: Decimal) -> None:
    """What ``pipeline.apply_edits`` leaves on a claim after a person fixes one amount."""
    claim.original_values = {**claim.original_values, field: str(getattr(claim, field))}
    claim.edited_fields = [*claim.edited_fields, field]
    claim.read_method, claim.source_method = claim.source_method, SourceMethod.MANUAL
    setattr(claim, field, value)


def scenario_documents(*, corrected: bool = False) -> list[LossRunDocument]:
    """The five loss runs. ``corrected`` is the account after a person fixes the cell."""
    auto_claims = _read(AUTO_CLAIMS, scanned=3)
    truth = {field: sum((getattr(c, field) for c in auto_claims), Decimal(0)) for field in MONEY}
    misread = next(c for c in auto_claims if c.claim_number == MISREAD)
    misread.incurred_total = Decimal("68400.00")
    misread.raw_cells["incurred_total"] = "68,400.00"
    if corrected:
        correct(misread, "incurred_total", Decimal("18400.00"))
    five = [year(y) for y in range(2022, 2027)]
    return [
        document("Quillhaven WC loss run 2022-2026.pdf", wc_claims(), document_id="doc-wc",
                 line=LineOfBusiness.WC, terms=five, valued=date(2026, 11, 30),
                 carrier="Quillhaven Mutual", policy="QWC-7741902", page_count=2),
        document("Dunmarrow auto losses.pdf", auto_claims, document_id="doc-auto",
                 line=LineOfBusiness.AUTO, terms=five, valued=date(2026, 11, 30),
                 carrier="Dunmarrow Casualty", policy="BAP-20-55310", totals=truth, page_count=4,
                 extraction_method=ExtractionMethod.MIXED, scanned_pages=[3]),
        document("GL loss run - prior carrier.pdf", _read(GL_OLD_CLAIMS), document_id="doc-gl-old",
                 terms=[year(2022), year(2024)], valued=date(2026, 6, 30),
                 carrier="Ostermead Indemnity", policy="OGL-338814", page_count=1),
        document("Fennick GL 2025-2026.pdf", _read(GL_2025_CLAIMS + GL_2026_CLAIMS),
                 document_id="doc-gl-now", terms=[year(2025), year(2026)],
                 valued=date(2026, 11, 30), carrier="Fennick Casualty", policy="FCG-0091265",
                 page_count=1),
        document("Fennick GL 2025 at year end.pdf", _read(GL_2025_PRIOR), document_id="doc-gl-prior",
                 terms=[year(2025)], valued=date(2025, 12, 31), carrier="Fennick Casualty",
                 policy="FCG-0091265", page_count=1),
    ]


def scenario(*, corrected: bool = False, aside: bool = False):
    """The submission and its results, as intake and the pipeline would leave them."""
    found = {doc.document_id: result(doc, tables=[total_table(doc, doc.page_count, 40)])
             for doc in scenario_documents(corrected=corrected)}
    submission = Submission(
        submission_id="sub-sample", uploaded_at=datetime(2026, 12, 14, 15, 2, tzinfo=timezone.utc),
        email_date=datetime(2026, 12, 14, 9, 41, tzinfo=timezone(timedelta(hours=-5))),
        sender="Dana Whitlock <dana.whitlock@hallowmere.example>",
        subject="Marlowick Grading & Paving - 1/1/27 renewal submission")
    for position, (document_id, one) in enumerate(found.items(), start=1):
        submission.attachments.append(Attachment(
            attachment_id=f"att-{position}", position=position,
            display_filename=one.document.source_filename, declared_mime="application/pdf",
            size_bytes=84000 + 1111 * position, sha256=one.document.file_sha256,
            outcome=IntakeOutcome.ACCEPTED, processing=ProcessingState.PROCESSED,
            document_id=document_id))
    submission.attachments.append(Attachment(
        attachment_id="att-6", position=6, display_filename="WC loss run (copy).pdf",
        declared_mime="application/pdf", size_bytes=85111,
        sha256=submission.attachments[0].sha256, outcome=IntakeOutcome.DUPLICATE,
        reason="The same file as attachment 1; it is read once.", duplicate_of="att-1"))
    submission.attachments.append(Attachment(
        attachment_id="att-7", position=7, display_filename="Schedule of values 2027.xlsx",
        declared_mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=23118, sha256="0" * 64, outcome=IntakeOutcome.REJECTED,
        reason=REASON_UNSUPPORTED,
        set_aside=aside))
    return submission, found


def scenario_premiums() -> dict[str, Decimal]:
    """Typed premiums for every term but GL 2026."""
    amounts = {
        "GL": {2022: 61200, 2024: 68900, 2025: 74300},
        "AUTO": {2022: 78400, 2023: 81250, 2024: 84900, 2025: 88300, 2026: 91750},
        "WC": {2022: 52800, 2023: 55400, 2024: 57950, 2025: 60300, 2026: 63100},
    }
    return {term_key(line, *year(y)): Decimal(f"{value}.00")
            for line, by_year in amounts.items() for y, value in by_year.items()}


#: How the sample is labelled wherever it is loaded.
SAMPLE = {"account_label": "sample",
          "sample_note": "Synthetic sample. The scan was read from a recorded answer with "
                         "one figure changed."}


def scenario_request(**settings) -> HistoryRequest:
    settings.setdefault("as_of", AS_OF)
    return HistoryRequest(**settings)
