"""The account workbook: the view's figures, safe cells, and nothing it should not say."""

from __future__ import annotations

import io
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

import pytest
from openpyxl import load_workbook

from core.history_export import (
    SHEETS, application_to_bytes, export_name, history_to_bytes, request_text, summary_pdf,
    summary_table,
)
from core.schema import ColumnMappingRecord
from core.workspace import build_view
from tests.workspace_fixtures import (
    INSURED, SAMPLE, claim, document, results, scenario, scenario_premiums, scenario_request, year,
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
        "Current", "Needs review", "Not currently valued (167 days)", "Not in the file", "In force, 11 months",
        "Needs review, in force, 11 months"}


@pytest.mark.parametrize("kwargs", [{}, {"corrected": True}])
def test_every_printed_ratio_can_be_worked_from_the_figures_beside_it(kwargs):
    def ratio(incurred, premium):
        return (incurred / premium * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)

    view, _, workbook = made(**kwargs)
    rows = table(workbook["Loss history"])
    printed = [r for r in rows if r["Loss ratio"] is not None]
    assert len(printed) == 11 + 4  # every expired term with a premium, each line, the account
    assert not [r for r in printed if "force" in (r["State"] or "")]
    for r in printed:
        assert ratio(amount(r["Incurred"]), amount(r["Premium"])) == Decimal(
            str(r["Loss ratio"])) * 100
    # A premium stands without its ratio only on a term still in force.
    assert {r["State"].split(", ")[-1] for r in rows if r["Premium"] is not None
            and r["Loss ratio"] is None} == {"11 months"}
    # The one-page summary prints whole dollars; the ratios still come out.
    whole, listed, gone, incurred, premium, ratios = summary_table(view)
    assert gone[1:] == ["12,500", "", "", "12,500"] and listed[0].strip() == "on the latest runs"
    assert len(ratios) == 1 + len(view["lines"]) + 1
    for i, p, said in zip(incurred[1:], premium[1:], ratios[1:]):
        assert f"{ratio(Decimal(i.replace(',', '')), Decimal(p.replace(',', '')))}%" == said


def test_the_application_table_matches_the_claims_one_to_one_with_pages():
    view, found, workbook = made()
    rows = table(workbook["Loss history for application"])
    assert sorted(r["Claim number"] for r in rows) == sorted(c["number"] for c in view["claims"])
    assert all(r["Source page"] and r["Source file"] for r in rows)
    by_number = {r["Claim number"]: r for r in rows}
    # A recovery is only called subrogation where the carrier's own column is.
    assert {r["Subrogation"] for r in rows} == {None}
    assert by_number["QW23-0317"]["Recovery printed"] == 2500
    assert by_number["QW22-0107"]["Recovery printed"] == 0
    found["doc-wc"].document.column_mapping = [ColumnMappingRecord(
        source_index=5, source_header_raw="Subrogation\nRecovered", canonical_field="recovery_total")]
    named = build_view(*scenario()[:1], found, request=scenario_request())
    book = load_workbook(io.BytesIO(application_to_bytes(named, found)))
    said = {r["Claim number"]: r["Subrogation"] for r in table(book.active)}
    assert said["QW23-0317"] == "Y" and said["BA-240208-01"] is None  # auto calls it a recovery
    assert said["QW22-0107"] is None  # a printed zero is not a yes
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
    for name in ("Amount paid", "Amount reserved", "Recovery printed", "Date of claim",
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
    assert told == {(f["rule"], f["message"]) for i in view["attention"] for f in i["findings"]} | {
        (n["rule"], n["text"]) for n in view["notes"]}
    assert "We read 68,400.00." in rows[0]["Detail"]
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
    assert export_name("request", {**view, "account_label": "sample"}) == (
        "losslift-sample-broker-request-2026-12-14.txt")


def words(sheet):
    return "\n".join(str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None)


def test_the_files_name_the_terms_that_miss_the_valuation_standard():
    said = ("Loss history as of Dec 14, 2026. 5 policy years. Valuation standard: 90 days. "
            "GL 2022 and 2024 do not meet it.")
    _, _, workbook = made()
    assert said in words(workbook["Loss history"])
    assert "too old" not in "".join(map(words, workbook)).lower()
    fresh = results(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], terms=[year(2026)],
                             valued=FRESH))
    view = build_view(None, fresh, request=scenario_request(lookback_years=1))
    text = words(load_workbook(io.BytesIO(history_to_bytes(view, fresh)))["Loss history"])
    assert "Valuation standard: 90 days." in text and "meet it" not in text


def test_every_row_has_its_largest_claim_and_line_rows_their_paid_and_reserve():
    view, _, workbook = made()
    rows = table(workbook["Loss history"])
    terms = [r for r in rows if r["Claims"] and r["Policy year"] != "All years"]
    assert all(r["Largest claim"] is not None for r in terms)
    gl = next(r for r in rows if (r["Policy year"], r["Line"]) == ("All years", "GL"))
    assert (gl["Paid"], gl["Reserve"], gl["Largest claim"]) == (92200.5, 149000, 128500)
    assert gl["Note"] == "Latest runs 228,700.50 + 12,500.00 no longer listed."
    lines = [r for r in rows if r["Policy year"] == "All years"]
    for name in ("Paid", "Reserve", "Recovery", "Incurred"):
        assert amount(sum(r[name] for r in lines[:-1])) == amount(lines[-1][name])


def test_a_comp_run_keeps_its_three_paid_columns():
    _, _, workbook = made()
    rows = {r["Claim number"]: r for r in table(workbook["Claims"])}
    row = rows["QW23-0317"]
    assert (row["Paid medical"], row["Paid indemnity"], row["Paid expense"]) == (22100, 17450, 2310)
    assert rows["FC-25-0131"]["Paid medical"] is None
    doc = results(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], terms=[year(2026)]))
    view = build_view(None, doc, request=scenario_request(lookback_years=1))
    book = load_workbook(io.BytesIO(history_to_bytes(view, doc)))
    assert "Paid medical" not in table(book["Claims"])[0]


def test_the_samples_files_say_they_are_one():
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request(), **SAMPLE)
    for data in (history_to_bytes(view, found), application_to_bytes(view, found)):
        for sheet in load_workbook(io.BytesIO(data)):
            assert sheet["A2"].value == SAMPLE["sample_note"], sheet.title
    pymupdf = pytest.importorskip("pymupdf")
    with pymupdf.open("pdf", summary_pdf(view, found)) as pdf:
        assert SAMPLE["sample_note"] in pdf[0].get_text()
        lines = [pymupdf.Rect(span["bbox"]) for block in pdf[0].get_text("dict")["blocks"]
                 for line in block.get("lines", ()) for span in line["spans"] if span["text"].strip()]
    assert not [1 for i, one in enumerate(lines) for two in lines[i + 1:]
                if (one & two).width > 2 and (one & two).height > 5], "nothing is printed over"


def test_a_redacted_message_does_not_greet_anyone_by_name():
    view, found, workbook = made(redact=True)
    assert view["request_message"].startswith("Hello Dana,")
    for message in (None, "Hi Dana,\n\nOne thing."):
        assert "Dana" not in request_text(view, found, redact=True, message=message)
    assert "Dana" not in words(workbook["Broker request"])


def test_half_a_character_does_not_stop_a_file():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", loss_description="cut \ud83d here")],
                   terms=[year(2026)], valued=FRESH)
    doc.source_filename = "cut \ud83d.pdf"
    found = results(doc)
    view = build_view(None, found, request=scenario_request(lookback_years=1))
    text = words(load_workbook(io.BytesIO(history_to_bytes(view, found)))["Claims"])
    assert "cut \ufffd here" in text
    request_text(view, found, message="cut \ud83d", subject="\udc00").encode("utf-8")
