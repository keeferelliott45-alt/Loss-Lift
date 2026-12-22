"""The account workbook: the view's figures, safe cells, and nothing it should not say."""

from __future__ import annotations

import io
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import pytest
from openpyxl import load_workbook

from core.history_export import (
    SHEETS, application_to_bytes, export_name, history_to_bytes, request_text, summary_table,
)
from core.workspace import build_view
from tests.workspace_fixtures import (
    INSURED, claim, document, results, scenario, scenario_premiums, scenario_request, year,
)

FRESH = date(2026, 11, 30)


def made(redact=False, **kwargs):
    submission, found = scenario(**kwargs)
    view = build_view(submission, found, request=scenario_request(), premiums=scenario_premiums())
    return view, found, load_workbook(io.BytesIO(history_to_bytes(view, found, redact=redact)))


def table(sheet):
    """The rows under the header, as dicts, whatever row the header sits on."""
    head = int(sheet.print_title_rows.replace("$", "").split(":")[0])
    names = [cell.value for cell in sheet[head]]
    return [dict(zip(names, (c.value for c in row))) for row in sheet.iter_rows(min_row=head + 1)]


def cells(workbook):
    return [cell for sheet in workbook for row in sheet.iter_rows() for cell in row
            if cell.value is not None]


def amount(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def test_sheets_and_print_setup():
    _, _, workbook = made()
    assert tuple(workbook.sheetnames) == SHEETS
    for sheet in workbook:
        assert sheet.freeze_panes and sheet.print_title_rows and sheet.page_setup.fitToWidth == 1
        assert sheet.sheet_state == "visible" and INSURED not in (sheet.oddFooter.left.text or "")


def test_the_loss_history_adds_up_to_the_view():
    view, _, workbook = made()
    rows = table(workbook["Loss history"])
    whole = {(r["Policy year"], r["Line"]): r for r in rows}
    foot = ("All years", "Expired terms")
    lines = [r for r in rows if r["Line"] != "All lines" and r["Policy year"] not in foot]
    years = [r for r in rows if r["Line"] == "All lines" and r["Policy year"] not in foot]
    total = whole["All years", "All lines"]
    assert amount(total["Incurred"]) == Decimal(view["metrics"]["incurred"])
    for name in ("Claims", "Paid", "Incurred"):
        assert amount(sum(r[name] or 0 for r in lines)) == amount(total[name])
        assert amount(sum(r[name] or 0 for r in years)) == amount(total[name])
    for line in ("GL", "Auto", "WC"):
        assert amount(whole["All years", line]["Incurred"]) == amount(
            sum(r["Incurred"] or 0 for r in lines if r["Line"] == line))
    gone = next(r for r in lines if r["State"] == "Not in the file")
    assert gone["Policy year"] == "2023–24" and gone["Incurred"] is None and gone["Claims"] is None
    assert {r["State"] for r in lines} == {
        "Current", "Needs review", "Too old (167 days)", "Not in the file", "In force, 11 months",
        "Needs review, in force, 11 months"}


@pytest.mark.parametrize("kwargs", [{}, {"corrected": True}])
def test_every_printed_ratio_can_be_worked_from_the_figures_beside_it(kwargs):
    def ratio(incurred, premium):
        return (incurred / premium * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)

    view, _, workbook = made(**kwargs)
    rows = table(workbook["Loss history"])
    printed = [r for r in rows if r["Loss ratio"] is not None]
    assert len(printed) == 13 + 4  # every term with a premium, then each line and the account
    for r in printed:
        assert ratio(amount(r["Incurred"]), amount(r["Premium"])) == Decimal(
            str(r["Loss ratio"])) * 100
    # A premium is never set beside an incurred it was not divided into.
    assert not [r for r in rows if r["Premium"] is not None and r["Loss ratio"] is None]
    # The one-page summary prints whole dollars; the ratios still come out.
    _, incurred, premium, ratios = summary_table(view)
    assert len(ratios) == 1 + len(view["lines"]) + 1
    for i, p, said in zip(incurred[1:], premium[1:], ratios[1:]):
        assert f"{ratio(Decimal(i.replace(',', '')), Decimal(p.replace(',', '')))}%" == said


def test_the_application_table_matches_the_claims_one_to_one_with_pages():
    view, found, workbook = made()
    rows = table(workbook["Loss history for application"])
    assert sorted(r["Claim number"] for r in rows) == sorted(c["number"] for c in view["claims"])
    assert all(r["Source page"] and r["Source file"] for r in rows)
    by_number = {r["Claim number"]: r for r in rows}
    assert by_number["QW23-0317"]["Subrogation"] == "Y"
    assert by_number["QW22-0107"]["Subrogation"] is None  # a printed zero is not a yes
    assert by_number["FC-25-0131"]["Open or closed"] == "Open"
    assert "ACORD" not in " ".join(str(c.value) for c in cells(workbook)).upper()
    alone = load_workbook(io.BytesIO(application_to_bytes(view, found)))
    assert alone.sheetnames == ["Loss history for application"]


def test_what_a_run_does_not_print_is_said_not_blank():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), None, None, None, "10")],
                   terms=[year(2026)], valued=FRESH, totals={})
    found = results(doc)
    view = build_view(None, found, request=scenario_request(lookback_years=1))
    workbook = load_workbook(io.BytesIO(history_to_bytes(view, found)))
    row = table(workbook["Loss history for application"])[0]
    for name in ("Amount paid", "Amount reserved", "Subrogation", "Date of claim",
                 "Type or description of occurrence"):
        assert row[name] == "not printed"
    assert table(workbook["Loss history"])[0]["Paid"] is None


def test_figures_and_dates_are_typed_and_nothing_is_a_formula():
    _, _, workbook = made()
    assert not [c.coordinate for c in cells(workbook) if c.data_type == "f" or c.hyperlink]
    row = table(workbook["Claims"])[0]
    assert isinstance(row["Paid"], (int, float)) and isinstance(row["Date of loss"], datetime)


def test_hostile_text_stays_text():
    evil = '=HYPERLINK("http://x.example","y")'
    doc = document("=cmd.pdf", [claim("A", date(2026, 2, 1), "10", loss_description=evil,
                                      claimant_name="@SUM(1)\x07")],
                   terms=[year(2026)], valued=FRESH, insured="+Tidewater", carrier="-1+1")
    found = results(doc)
    view = build_view(None, found, request=scenario_request(lookback_years=1))
    workbook = load_workbook(io.BytesIO(history_to_bytes(view, found)))
    hostile = [c for c in cells(workbook) if isinstance(c.value, str) and c.value[:1] in "=+-@"]
    assert len(hostile) >= 5
    assert all(c.data_type == "s" and c.quotePrefix for c in hostile)


def test_redaction_leaves_no_identifying_value_anywhere():
    submission, found = scenario()
    view, _, workbook = made(redact=True)
    text = "\n".join(str(c.value) for c in cells(workbook))
    text += str(vars(workbook.properties)) + request_text(view, found, redact=True)
    secrets = {INSURED, submission.sender, submission.subject}
    secrets |= {a.display_filename for a in submission.attachments}
    for one in found.values():
        secrets |= {one.document.policy_number}
        secrets |= {c.claimant_name for c in one.document.claims if c.claimant_name}
        secrets |= {c.loss_description for c in one.document.claims}
    assert not [s for s in secrets if s.lower() in text.lower()]
    assert "Claimant" not in [c.value for c in cells(workbook)]
    assert "FC-25-0152" in text and "Quillhaven Mutual" in text  # what the policy keeps
    plain = made()[2]
    assert INSURED in [c.value for c in cells(plain)]


def test_a_redacted_correction_does_not_leak_through_the_edit_column():
    submission, found = scenario()
    changed = found["doc-gl-now"].document.claims[0]
    changed.edited_fields = ["claimant_name", "paid_total"]
    changed.original_values = {"claimant_name": "Zebulon Quarrie", "paid_total": "1.00"}
    view = build_view(submission, found, request=scenario_request())
    workbook = load_workbook(io.BytesIO(history_to_bytes(view, found, redact=True)))
    text = "\n".join(str(c.value) for c in cells(workbook))
    assert "Zebulon" not in text and "paid total: read as 1.00" in text


def test_open_items_keep_every_finding_and_sources_every_attachment():
    view, _, workbook = made()
    rows = table(workbook["Open items"])
    assert [r["Item"] for r in rows if r["#"]] == [i["title"] for i in view["attention"]]
    told = {(r["Rule"], r["Item"]) for r in rows if not r["#"]}
    assert told == {(f["rule"], f["message"]) for i in view["attention"] for f in i["findings"]}
    sources = table(workbook["Sources"])
    assert [r["File"] for r in sources] == [d["filename"] for d in view["documents"]]
    assert all(len(r["SHA-256"]) == 64 for r in sources)


def test_the_broker_request_leaves_out_what_was_unticked_and_keeps_what_was_edited():
    view, found, _ = made()
    ids = [r["id"] for r in view["requests"]]
    assert request_text(view, found) == view["request_message"]
    fewer = request_text(view, found, exclude=[ids[0], ids[-1]])
    assert INSURED in fewer and "2023–24" not in fewer and "ALAE" not in fewer
    assert [line[:2] for line in fewer.split("\n") if line[:1].isdigit()] == ["1.", "2."]
    assert request_text(view, found, exclude=ids) == ""
    edited = f"Hi Dana,\n\nOne thing for {INSURED}."
    assert request_text(view, found, exclude=ids, message=edited) == edited
    assert request_text(view, found, message=edited, subject="Loss runs") == f"Subject: Loss runs\n\n{edited}"
    assert INSURED not in request_text(view, found, message=edited, redact=True)


def test_file_names_say_nothing_about_the_account():
    view = made()[0]
    assert {export_name(kind, view) for kind in ("workbook", "summary", "acord", "request")} == {
        "losslift-loss-history-2026-12-14.xlsx", "losslift-account-summary-2026-12-14.pdf",
        "losslift-loss-history-for-application-2026-12-14.xlsx", "losslift-broker-request-2026-12-14.txt"}
