"""Workspace answers that need the PDF library: evidence boxes and the printed page.

Kept apart from the view's own tests, which run without it.
"""

from __future__ import annotations

import base64
from datetime import date
from decimal import Decimal

import pymupdf
import pytest

from core.history_export import identifying_values, summary_pdf
from core.pipeline import run_pipeline
from core.schema import ColumnMappingRecord, MappingState, RawRow, RawTable, SourceMethod
from core.submission_export import _identifying
from core.workspace import build_view, evidence_payload
from tests.test_section_grouped import _build as build_grouped
from tests.workspace_fixtures import (
    INSURED, claim, document, result, scenario, scenario_premiums, scenario_request, year,
)

#: Where each cell of the drawn row sits, and the row's own rectangle.
CELLS = ((40, "C-1001"), (330, "18,400.00"), (420, "0.00"), (520, "18,400.00"))
ROW = (38.0, 110.0, 600.0, 124.0)
BOUNDS = [(38.0, 200.0), (320.0, 400.0), (410.0, 500.0), (510.0, 600.0)]


@pytest.fixture
def drawn(tmp_path):
    """A one-page run with a claim whose paid and incurred print the same text."""
    path = tmp_path / "run.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=792, height=612)
    for x, text in CELLS:
        page.insert_text((x, 120), text, fontname="helv", fontsize=9)
    page.insert_text((40, 160), "Report Totals", fontname="helv", fontsize=9)
    page.insert_text((520, 160), "18,400.00", fontname="helv", fontsize=9)
    pdf.save(str(path))
    pdf.close()
    row = claim("C-1001", date(2026, 2, 1), "18400.00", "0.00", None, "18400.00", row=8,
                source_bbox=ROW, raw_cells={
                    "claim_number": "C-1001", "paid_total": "18,400.00",
                    "reserve_total": "0.00", "incurred_total": "18,400.00"})
    fields = ("claim_number", "paid_total", "reserve_total", "incurred_total")
    doc = document("run.pdf", [row], terms=[year(2026)], valued=date(2026, 11, 30),
                   totals={"incurred_total": Decimal("18400.00")}, column_mapping=[
                       ColumnMappingRecord(source_index=i, canonical_field=name,
                                           state=MappingState.DETERMINISTIC)
                       for i, name in enumerate(fields)])
    table = RawTable(page=1, headers=list(fields), column_bounds=BOUNDS, total_rows=[
        RawRow(cells=["Report Totals", "", "", "18,400.00"], page=1, line_index=12, kind="total",
               bbox=(38.0, 150.0, 600.0, 164.0))])
    return path, result(doc, tables=[table])


def words_in(path, box):
    with pymupdf.open(str(path)) as pdf:
        page = pdf[0]
        width, height = page.rect.width, page.rect.height
        shown = pymupdf.Rect(box[0] * width, box[1] * height, box[2] * width, box[3] * height)
        return page.get_text("text", clip=shown * page.derotation_matrix).split()


def test_the_row_and_the_cell_are_boxed_as_page_fractions(drawn):
    path, found = drawn
    row_id = found.document.claims[0].row_id
    answer = evidence_payload(found, path, row_id=row_id, field="incurred_total")
    assert answer["page"] == 1 and answer["printed_text"] == "18,400.00"
    assert base64.b64decode(answer["image"].split(",")[1])[:4] == b"\x89PNG"
    assert answer["box"] == pytest.approx([38 / 792, 110 / 612, 600 / 792, 124 / 612], abs=1e-4)
    assert words_in(path, answer["cell_box"]) == ["18,400.00"]
    assert answer["cell_box"][0] * 792 == pytest.approx(520, abs=2)  # incurred, not paid


def test_an_amount_printed_twice_with_nothing_to_choose_by_gets_no_cell_box(drawn):
    path, found = drawn
    found.tables[0].column_bounds = []
    answer = evidence_payload(found, path, row_id=found.document.claims[0].row_id, field="paid_total")
    assert answer["box"] is not None and answer["cell_box"] is None


def test_a_region_that_does_not_hold_the_claim_is_withdrawn(drawn):
    path, found = drawn
    found.document.claims[0].source_bbox = (38.0, 300.0, 600.0, 314.0)
    answer = evidence_payload(found, path, row_id=found.document.claims[0].row_id, field="paid_total")
    assert answer["box"] is None and answer["cell_box"] is None and answer["image"]
    assert "not marked" in answer["note"]


def test_a_turned_page_is_boxed_where_it_is_shown(drawn, tmp_path):
    path, found = drawn
    turned = tmp_path / "turned.pdf"
    with pymupdf.open(str(path)) as pdf:
        pdf[0].set_rotation(90)
        shown = pymupdf.Rect(ROW) * pdf[0].rotation_matrix
        width, height = pdf[0].rect.width, pdf[0].rect.height
        pdf.save(str(turned))
    found.document.claims[0].source_bbox = tuple(shown)
    answer = evidence_payload(found, turned, row_id=found.document.claims[0].row_id)
    assert answer["box"] == pytest.approx(
        [shown.x0 / width, shown.y0 / height, shown.x1 / width, shown.y1 / height], abs=1e-4)
    assert "C-1001" in words_in(turned, answer["box"])


def test_a_scanned_claim_shows_its_page_and_marks_nothing(drawn):
    path, found = drawn
    row = found.document.claims[0]
    row.source_method, row.source_bbox = SourceMethod.VISION, None
    answer = evidence_payload(found, path, row_id=row.row_id, field="paid_total")
    assert answer["image"] and answer["box"] is None and answer["method"] == "vision"


def test_the_printed_total_is_found_on_its_row(drawn):
    path, found = drawn
    answer = evidence_payload(found, path, total_field="incurred_total")
    assert (answer["page"], answer["printed_text"]) == (1, "18,400.00")
    assert words_in(path, answer["cell_box"]) == ["18,400.00"]
    assert evidence_payload(found, path, total_field="paid_total")["page"] is None


def test_a_deleted_upload_answers_without_an_image(drawn):
    _, found = drawn
    answer = evidence_payload(found, None, row_id=found.document.claims[0].row_id)
    assert answer["image"] is None and answer["box"] is None and "no longer available" in answer["note"]


def test_a_real_reading_can_be_pointed_at(tmp_path):
    path = tmp_path / "grouped.pdf"
    build_grouped(path)
    read = run_pipeline(path, use_vision=False)
    view = build_view(None, {read.document.document_id: read}, request=scenario_request())
    tie = view["documents"][0]["tie"]
    assert tie["ties"] is True and tie["page"] == 1
    for row in read.document.claims:
        answer = evidence_payload(read, path, row_id=row.row_id, field="incurred_total")
        assert row.claim_number in words_in(path, answer["box"])
        if answer["cell_box"]:
            assert "".join(words_in(path, answer["cell_box"])) == row.raw_cells["incurred_total"]


@pytest.mark.parametrize("lookback", [5, 25])
def test_the_summary_is_one_page_and_counts_what_it_leaves_out(lookback):
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request(lookback_years=lookback),
                      premiums=scenario_premiums())
    with pymupdf.open(stream=summary_pdf(view, found), filetype="pdf") as pdf:
        assert pdf.page_count == 1
        text = " ".join(pdf[0].get_text().split())
    assert INSURED in text and "2026–27" in text and "Auto does not tie" in text
    assert ("more rows are in the workbook" in text) == (lookback == 25)


def test_the_redacted_summary_names_nobody():
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request())
    with pymupdf.open(stream=summary_pdf(view, found, redact=True), filetype="pdf") as pdf:
        text = " ".join(pdf[0].get_text().split())
    assert INSURED not in text and "Drainage" not in text and "Schedule of values" not in text


def test_redaction_removes_what_the_submission_workbook_removes():
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request())
    ours = set(identifying_values(view, [r.document for r in found.values()]))
    assert set(_identifying(submission, found).values) <= ours
