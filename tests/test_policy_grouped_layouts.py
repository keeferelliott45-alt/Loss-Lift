"""Runs grouped by policy whose subtotals are worded and placed differently.

Found by reading loss runs their authors did not design for LossLift. Four
things common to many reports, none of them one carrier's:

* a liability run prints Paid Loss and Paid Expense and no paid total and no
  medical column. R-01 took the paid side as zero and reported every claim
  that carries a payment as an arithmetic error the page does not contain;
* a subtotal counts its claims as "Period Total: 3 claims" -- the number
  first -- so the count went unread, one term's subtotal stood in as the
  report's total, and the others were unchecked;
* a subtotal prints its amount inside its own wording ("POLICY TOTAL  CLAIMS 3
  INCURRED 9,100.00"), under text columns, so the figure was neither checked
  nor reported as unchecked -- a wrong printed total read CLEAN;
* the next policy's heading, and "No losses reported", were folded into the
  description of the claim above them.

Synthetic PDFs only.
"""

from __future__ import annotations

from decimal import Decimal

import pymupdf
import pytest

from core.extract_digital import extract_metadata
from core.pipeline import _SECTION_COUNT, _document_total, _line_of_business, build_mapping, is_section_heading, run_pipeline
from core.reconcile import reconcile
from core.review import canonical_status
from core.schema import ColumnMappingRecord, DocumentStatus, LineOfBusiness, RawRow, RawTable

LINE = 12.0
#: label, x, right-aligned
COLUMNS = (("Claim Number", 30, False), ("Date of Loss", 110, False), ("Status", 185, False),
           ("Description", 235, False), ("PAID", 470, True), ("EXPENSE", 540, True),
           ("Reserve", 610, True), ("Recovery", 680, True), ("Total Incurred", 760, True))

# number, date, status, description, paid loss, paid expense, reserve, recovery, incurred
TERM_A = (
    ("QT-40117", "03/14/2022", "Closed", "Ladder slid from roof rack", "4,150.00", "350.25", "0.00", "0.00", "4,500.25"),
    ("QT-40256", "07/02/2022", "Open", "Guest tripped on loose mat", "1,200.00", "410.00", "2,500.00", "0.00", "4,110.00"),
    ("QT-40391", "11/19/2022", "Closed", "Forklift scraped dock door", "900.00", "0.00", "0.00", "400.00", "500.00"),
)
TERM_B = (
    ("QT-51802", "02/08/2023", "Closed", "Pallet fell on parked van", "7,310.40", "615.10", "0.00", "0.00", "7,925.50"),
    ("QT-51977", "05/23/2023", "Open", "Sprinkler head sheared off", "0.00", "88.00", "1,750.00", "0.00", "1,838.00"),
)


def _total(claims, column=8):
    return f"{sum(Decimal(claim[column].replace(',', '')) for claim in claims):,.2f}"


def _pdf(tmp_path, *, paid="Paid Loss", expense="Paid Expense", total="period", terms=(TERM_A, TERM_B),
         printed=None, empty_term=False, trailing=(), reserve="Reserve", incurred="Total Incurred",
         split=True):
    """One run grouped by policy. ``total`` picks how a subtotal is worded;
    ``split=False`` prints one Paid Total column instead of loss and expense."""
    if not split:
        terms = tuple(tuple((*c[:4], _total([(*c[:8], c[4]), (*c[:8], c[5])]), None, *c[6:])
                            for c in claims) for claims in terms)
        paid = "Paid Total"
    document = pymupdf.open()
    page = document.new_page(width=792, height=612)
    y = 30.0

    def put(x, text, right=False):
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=8) if right else 0
        page.insert_text((x - width, y), text, fontsize=8)

    for line in ("NORTHFORK TEST INSURANCE COMPANY", "Named Insured: Quillfeather Test Supply Ltd",
                 "Line of Business: General Liability", "Valuation Date: 12/31/2023"):
        put(30, line)
        y += LINE
    labels = {"PAID": paid, "EXPENSE": expense, "Reserve": reserve, "Total Incurred": incurred}
    for at, claims in enumerate(terms):
        y += LINE
        put(30, f"Policy QTL{7740011 + at}  EFF 01/01/{2022 + at}  EXP 01/01/{2023 + at}")
        y += LINE
        for label, x, right in COLUMNS:
            if split or label != "EXPENSE":
                put(x, labels.get(label, label), right)
        y += LINE
        for claim in claims:
            for (_, x, right), value in zip(COLUMNS, claim):
                if value is not None:
                    put(x, value, right)
            y += LINE
        amount = (printed or {}).get(at, _total(claims))
        if total == "period":
            put(30, f"Period Total: {len(claims)} claim{'' if len(claims) == 1 else 's'}")
            put(760, amount, True)
        elif total == "worded":
            put(30, f"POLICY TOTAL   CLAIMS {len(claims)}   INCURRED {amount}")
        elif total == "unnamed":
            put(30, "Policy total")
            put(235, amount)
        y += LINE
    if empty_term:
        y += LINE
        put(30, "Policy QTL7740019  EFF 01/01/2024  EXP 01/01/2025")
        y += LINE
        put(46, "No losses reported for this policy period.")
        y += LINE
    for text in trailing:
        put(235, text)
        y += LINE
    path = tmp_path / "grouped.pdf"
    document.save(path)
    document.close()
    return path


def _read(tmp_path, **kwargs):
    return run_pipeline(_pdf(tmp_path, **kwargs), use_vision=False, profiles_dir=tmp_path / "profiles")


def _status(result):
    return canonical_status(result.reconciliation, needs_mapping=result.needs_mapping)


def _rules(result):
    return {finding.rule_id for finding in result.reconciliation.findings}


# --- a printed total nobody checked ------------------------------------------


def test_a_total_printed_inside_its_own_wording_is_checked(tmp_path):
    """One term, everything ties but the printed total. It must not read clean."""
    result = _read(tmp_path, total="worded", split=False, terms=(TERM_A,), printed={0: "9,999.99"})
    assert len(result.document.claims) == 3
    assert result.document.printed_totals == {"incurred_total": Decimal("9999.99")}
    assert _status(result) is DocumentStatus.NEEDS_REVIEW
    assert "R-04" in _rules(result)


def test_a_worded_total_that_ties_leaves_the_document_clean(tmp_path):
    result = _read(tmp_path, total="worded", split=False, terms=(TERM_A,))
    assert result.document.printed_totals == {"incurred_total": Decimal("9110.25")}
    assert _status(result) is DocumentStatus.CLEAN


def test_each_worded_subtotal_is_checked_against_its_own_claims(tmp_path):
    result = _read(tmp_path, total="worded", split=False, printed={1: "9,000.00"})
    wrong = [f for f in result.reconciliation.findings if f.rule_id == "R-25"]
    assert [(f.expected, f.actual) for f in wrong] == [(Decimal("9000.00"), Decimal("9763.50"))]


HEADERS = ["Claim Number", "Date of Loss", "Description", "Deductible", "Paid Total", "Total Incurred"]


def _totals(*cells, headers=HEADERS):
    table = RawTable(page=1, headers=list(headers),
                     total_rows=[RawRow(cells=list(cells), page=1, line_index=9, kind="total")])
    return _document_total([table], build_mapping(headers), "us", None)


@pytest.mark.parametrize("cells, totals, unread", [
    # The word names the field.
    (("Policy total", "Incurred", "$9,100.00", "", "", ""), {"incurred_total": Decimal("9100.00")}, {}),
    (("TOTALS PAID 700.00 INCURRED 9100", "", "", "", "", ""),
     {"paid_total": Decimal("700.00"), "incurred_total": Decimal("9100")}, {}),
    # Nothing says what this totals: kept as text for R-26, never guessed.
    (("Policy total", "", "9,100.00", "", "", ""), {}, {"total": "9,100.00"}),
    # The row states the field twice, differently: the column stands, the other is reported.
    (("Total incurred 9,100.00", "", "", "", "", "8,000.00"),
     {"incurred_total": Decimal("8000.00")}, {"total": "9,100.00"}),
    # Counts, years, dates and references are not amounts.
    (("Policy total", "Paid claims 14", "2022 01/01/2022 ref 77-1204", "", "50.00", "60.00"),
     {"paid_total": Decimal("50.00"), "incurred_total": Decimal("60.00")}, {}),
    # A credit, whichever side its sign is printed on, is still an amount.
    (("Policy total", "", "180,00-", "", "50.00", "60.00"),
     {"paid_total": Decimal("50.00"), "incurred_total": Decimal("60.00")}, {"total": "180,00-"}),
    # An unmapped column's own total is that column's business.
    (("Policy total", "", "", "47.481,75 €", "50.00", "60.00"),
     {"paid_total": Decimal("50.00"), "incurred_total": Decimal("60.00")}, {}),
    (("Policy total", "", "", "250.00", "50.00", "60.00"),
     {"paid_total": Decimal("50.00"), "incurred_total": Decimal("60.00")}, {}),
])
def test_what_a_total_rows_wording_says(cells, totals, unread):
    read, _row, unreadable = _totals(*cells)
    assert (read, unreadable) == (totals, unread)


def test_an_unnamed_amount_in_a_total_row_is_reported(tmp_path):
    result = _read(tmp_path, total="unnamed", split=False, terms=(TERM_A,))
    assert _status(result) is DocumentStatus.NEEDS_REVIEW
    assert "R-26" in _rules(result)


# --- a subtotal that counts its claims number first ---------------------------


def test_a_count_first_subtotal_is_scoped_and_checked(tmp_path):
    result = _read(tmp_path, split=False)
    sections = result.document.printed_sections
    assert [(s.printed_claim_count, s.scope_known) for s in sections] == [(3, True), (2, True)]
    assert result.document.printed_totals == {}  # neither term's total is the report's
    assert not _rules(result) & {"R-04", "R-25"}


def test_a_count_first_subtotal_that_is_wrong_is_named(tmp_path):
    result = _read(tmp_path, split=False, printed={0: "9,010.25"})
    assert _status(result) is DocumentStatus.NEEDS_REVIEW
    assert [f.expected for f in result.reconciliation.findings if f.rule_id == "R-25"] == [Decimal("9010.25")]


def test_an_amount_is_never_read_as_a_claim_count():
    assert _SECTION_COUNT.search("Subtotal claims 9,763.50") is None
    assert _SECTION_COUNT.search("Subtotal # Claims: 6").group(1) == "6"
    assert _SECTION_COUNT.search("Claim Count = 4 30,000.00").group(1) == "4"


# --- the next section's heading is not this claim's description ---------------


def test_a_policy_heading_never_joins_the_claim_above_it(tmp_path):
    result = _read(tmp_path, split=False, empty_term=True)
    assert [c.loss_description for c in result.document.claims] == [c[3] for c in TERM_A + TERM_B]
    assert "R-19" not in _rules(result)  # the heading's policy number is not a lost claim
    assert _status(result) is DocumentStatus.CLEAN


def test_a_wrapped_description_still_joins_its_claim(tmp_path):
    result = _read(tmp_path, split=False, total=None, trailing=("over policy holder fence",))
    assert result.document.claims[-1].loss_description == "Sprinkler head sheared off over policy holder fence"


@pytest.mark.parametrize("text, heading", [
    ("Policy QTL7740012 EFF 01/01/2023 EXP 01/01/2024", True),
    ("POLICY NO: AB 01", False),
    ("Policy Number: AB-01-22 Policy Period: 01-Jun-2022 - 01-Jun-2023", True),
    ("Policy AB-0122 eff 01/01/2023 insured fell on ice", False),
    ("Policy AB-0122 eff 01/01/2023 reserve 5,000.00", False),
    ("Policy AB-0122", False),
    ("*** NO LOSSES REPORTED ***", True),
    ("No claims were reported for this policy term", True),
    ("No losses reported by claimant until surgery", False),
    ("No injuries reported", False),
])
def test_what_counts_as_a_section_heading(text, heading):
    assert is_section_heading(text) is heading


# --- paid loss and paid expense, and no paid total ----------------------------


def test_two_paid_columns_that_tie_are_not_an_arithmetic_error(tmp_path):
    result = _read(tmp_path)
    first = result.document.claims[0]
    assert (first.paid_indemnity, first.paid_expense, first.paid_medical, first.paid_total) == (
        Decimal("4150.00"), Decimal("350.25"), None, None)
    assert not _rules(result) & {"R-01", "R-17"}
    assert _status(result) is DocumentStatus.CLEAN


def test_two_paid_columns_that_do_not_tie_still_are(tmp_path):
    broken = (*TERM_A[:2], (*TERM_A[2][:8], "501.00"))
    result = _read(tmp_path, terms=(broken,))
    assert [f.claim_number for f in result.reconciliation.findings if f.rule_id == "R-01"] == ["QT-40391"]


def test_an_unread_component_column_keeps_the_finding(tmp_path):
    """Nothing was read from it, so nothing says the claim has nothing there."""
    document = _read(tmp_path).document
    document.column_mapping.append(ColumnMappingRecord(source_index=9, source_header_raw="Med Pay Paid"))
    assert any(f.rule_id == "R-01" for f in reconcile(document).findings)


def test_an_unreadable_component_cell_keeps_the_finding(tmp_path):
    claims = (("QT-40117", "03/14/2022", "Closed", "Ladder slid from roof rack",
               "500.00", "n/a", "0.00", "0.00", "500.00"), *TERM_A[1:])
    result = _read(tmp_path, terms=(claims,))
    assert result.document.claims[0].paid_expense is None
    assert [f.claim_number for f in result.reconciliation.findings if f.rule_id == "R-01"] == ["QT-40117"]


def test_recoveries_in_parentheses_are_settled_without_a_paid_total(tmp_path):
    claims = (*TERM_A[:2], (*TERM_A[2][:7], "(400.00)", "500.00"))
    result = _read(tmp_path, terms=(claims,))
    assert result.document.claims[2].recovery_total == Decimal("400.00")
    assert _status(result) is DocumentStatus.CLEAN


# --- a bare "Indemnity" column -------------------------------------------------


def test_a_bare_indemnity_column_is_what_was_paid_when_the_rest_is_settled(tmp_path):
    result = _read(tmp_path, paid="Indemnity", expense="ALAE", reserve="O/S Reserve")
    assert [c.paid_indemnity for c in result.document.claims] == [
        Decimal(c[4].replace(",", "")) for c in TERM_A + TERM_B]
    assert _status(result) is DocumentStatus.CLEAN


def test_a_bare_indemnity_column_that_is_a_share_of_the_incurred_is_caught(tmp_path):
    """Indemnity incurred: reserve already inside it. It must not read clean."""
    claims = tuple((*c[:4], _total([(*c[:8], c[4]), (*c[:8], c[6])]), *c[5:]) for c in TERM_A)
    result = _read(tmp_path, paid="Indemnity", expense="ALAE", terms=(claims,))
    assert _status(result) is DocumentStatus.NEEDS_REVIEW
    assert [f.claim_number for f in result.reconciliation.findings if f.rule_id == "R-01"] == ["QT-40256"]


@pytest.mark.parametrize("headers", [
    ["Claim No", "Indemnity", "Expense", "Total Incurred"],                 # no reserve column
    ["Claim No", "Indemnity", "Reserve", "Paid", "Total Incurred"],         # paid is printed
    ["Claim No", "Indemnity", "Indemnity", "Reserve", "Total Incurred"],    # two of them
    ["Claim No", "Paid Loss", "Indemnity", "Reserve", "Total Incurred"],    # already placed
])
def test_a_bare_indemnity_column_stays_unmapped_where_nothing_settles_it(headers):
    assert "paid_indemnity" not in {
        name for index, name in build_mapping(headers).fields.items() if headers[index] == "Indemnity"}


# --- a line of business sharing its line with another label -------------------


@pytest.mark.parametrize("text, line", [
    ("Account: Quillfeather Ltd LOB: WORKERS COMPENSATION Evaluated: 01-Jun-2023", LineOfBusiness.WC),
    ("LOB: General Liability Valued: 06/01/2023", LineOfBusiness.GL),
    ("Line of Business: Commercial Auto Report run date: 06/01/2023", LineOfBusiness.AUTO),
    ("LOB: Cyber Property Address: 4 Mill Lane", LineOfBusiness.OTHER),
    ("LOB: Marine Cargo", LineOfBusiness.OTHER),
])
def test_a_line_of_business_is_not_cut_short_by_the_next_label(text, line):
    assert _line_of_business(extract_metadata(text).line_of_business) is line
