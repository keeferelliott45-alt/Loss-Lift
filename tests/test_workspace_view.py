"""The workspace view: the contract's shape, the questions, and nothing changed."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from core.review import blocks_trust, canonical_status
from core.schema import DocumentStatus, LogicalRun, RunConfidence
from core.submission import IntakeOutcome, ProcessingState, summarise_submission
from core.workspace import build_view, default_request, order_attention, parse_premium
from tests.workspace_fixtures import (
    AS_OF, INSURED, MISREAD, SAMPLE, claim, document, result, results, scenario, scenario_premiums,
    scenario_request, year,
)

FRESH = date(2026, 11, 30)
ONE = dict(terms=[year(2026)], valued=FRESH)

SHAPE = {
    "account": {"name", "established", "status", "status_label", "sender", "subject", "received",
                "source"},
    "settings": {"as_of", "lookback_years", "max_age_days", "large_loss"},
    "metrics": {"claims", "open", "paid", "reserve", "recovery", "recovery_note", "incurred",
                "incurred_note",
                "premium", "loss_ratio", "loss_ratio_note", "years_complete", "years_required"},
    "documents": {"id", "recovery_column", "attachment_id", "position", "filename", "sha256", "outcome", "reason",
                  "set_aside", "status", "carrier", "line", "policy", "terms", "valued_at",
                  "age_days", "current", "method", "pages", "runs", "claims", "tie", "basis",
                  "blocking"},
    "years": {"key", "label", "start", "end", "cells", "claims", "open", "paid", "reserve",
              "recovery", "recovery_note", "incurred", "largest", "premium", "loss_ratio", "note"},
    "attention": {"id", "kind", "level", "title", "detail", "document_id", "attachment_id",
                  "claim_row_id", "field", "expected", "actual", "delta", "proof", "page", "rule",
                  "request_id", "findings"},
    "claims": {"row_id", "document_id", "run_id", "number", "line", "carrier", "policy", "year",
               "date_of_loss", "date_reported", "status", "description", "claimant", "paid",
               "reserve", "recovery", "incurred", "valued_at", "history", "development", "page",
               "method", "trusted", "note", "dropped", "edits", "paid_indemnity", "paid_medical",
               "paid_expense"},
    "notes": {"text", "rule", "document_ids", "findings"},
    "requests": {"id", "kind", "carrier", "line", "policy", "term", "ask_label", "text"},
    "account_total": {"claims", "open", "paid", "reserve", "recovery", "incurred", "largest",
                      "latest_runs_incurred", "dropped_incurred", "dropped_count", "confirmed",
                      "totals_final", "premium_expired", "incurred_expired",
                      "loss_ratio_expired", "note"},
    "large_claims": {"document_id", "row_id", "movement"},
}
CELL = {"state", "term_key", "carrier", "policy", "start", "end", "valued_at", "age_days",
        "claims", "open", "paid", "reserve", "recovery", "recovery_note", "incurred", "largest",
        "premium", "loss_ratio", "in_force", "months", "suspect", "dropped_count", "dropped_incurred",
        "corrected", "note", "document_ids", "terms"}


def view_of(**kwargs):
    submission, found = scenario(**kwargs)
    return build_view(submission, found, request=scenario_request(), premiums=scenario_premiums())


def files(*documents, **settings):
    return build_view(None, results(*documents), request=scenario_request(**settings))


def titles(view, level=None):
    return [i["title"] for i in view["attention"] if level in (None, i["level"])]


def test_the_view_has_exactly_the_contracts_shape_and_is_plain_json():
    view = view_of()
    assert set(view) == set(SHAPE) | {"lines", "request_message", "line_totals",
                                      "account_label", "sample_note"}
    for key, fields in SHAPE.items():
        for entry in view[key] if isinstance(view[key], list) else [view[key]]:
            assert set(entry) == fields, key
    for y in view["years"]:
        assert set(y["cells"]) == set(view["lines"])
        assert all(set(cell) == CELL for cell in y["cells"].values())
        assert all(set(term) == CELL - {"document_ids", "terms"}
                   for cell in y["cells"].values() for term in cell["terms"])
    assert list(view["line_totals"]) == view["lines"]
    assert all(set(total) == SHAPE["account_total"] for total in view["line_totals"].values())
    assert json.loads(json.dumps(view)) == view
    money = [c[f] for c in view["claims"] for f in ("paid", "reserve", "recovery", "incurred")]
    assert all(re.fullmatch(r"-?\d+\.\d\d", value) for value in money)
    empty = build_view(None, {}, request=scenario_request())
    assert set(empty) == set(view) and empty["account"]["status"] == "needs_review"


def test_building_the_view_changes_no_claim_finding_or_status():
    submission, found = scenario()
    before = copy.deepcopy((submission, {k: (r.document.model_dump(), r.reconciliation.model_dump(),
                                             canonical_status(r.reconciliation))
                                         for k, r in found.items()}))
    build_view(submission, found, request=scenario_request(), premiums=scenario_premiums())
    after = (submission, {k: (r.document.model_dump(), r.reconciliation.model_dump(),
                              canonical_status(r.reconciliation)) for k, r in found.items()})
    assert after == before


def test_each_documents_status_is_the_canonical_one():
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request())
    for entry in view["documents"]:
        if entry["id"] in found:
            clean = canonical_status(found[entry["id"]].reconciliation) is DocumentStatus.CLEAN
            assert entry["status"] == ("clean" if clean else "needs_review")
            assert entry["blocking"] == sum(
                map(blocks_trust, found[entry["id"]].reconciliation.findings))


def test_the_scenario_asks_its_questions_in_order():
    assert titles(view_of()) == [
        "Auto does not tie to the carrier's total",
        "GL 2023 is not in the file",
        "GL 2022 and 2024 not currently valued",
        "GL claim FC-25-0152 is missing from the later run",
        "FC-25-0131 developed +83,500.00",
        "ALAE and deductible basis not stated",
        "Schedule of values 2027.xlsx not reviewed",
    ]
    # Seen on a run that ties, and nothing to do about it: not a question.
    [note] = view_of()["notes"]
    assert note["text"].startswith("Claim OGL-24-156: Nothing paid and nothing reserved.")
    assert note["document_ids"] == ["doc-gl-old"] and note["rule"] == "R-17"


def test_a_mismatch_is_one_item_naming_the_claim_that_explains_it():
    submission, found = scenario()
    view = build_view(submission, found, request=scenario_request())
    item = view["attention"][0]
    auto = found["doc-auto"]
    wrong = next(c for c in auto.document.claims if c.claim_number == MISREAD)
    assert (item["claim_row_id"], item["field"], item["page"]) == (wrong.row_id, "incurred_total", 3)
    assert (item["expected"], item["actual"], item["delta"]) == ("134832.15", "184832.15", "50000.00")
    assert len(item["findings"]) == len(auto.reconciliation.findings)  # merged, none lost
    assert item["proof"] == ("Paid 18,400.00 + reserve 0.00 \u2212 recovery 0.00 = 18,400.00. "
                             "We read 68,400.00.")
    assert item["detail"].endswith("is out by the same amount: we read 68,400.00.")
    # The page shows something else: what is wrong is our reading of it.
    assert "document shows" not in json.dumps(view)
    assert any("but we read 68,400.00." in f["message"] for f in item["findings"])
    tie = next(d["tie"] for d in view["documents"] if d["id"] == "doc-auto")
    assert tie == {"field": "incurred_total", "printed": "134832.15", "extracted": "184832.15",
                   "delta": "50000.00", "ties": False, "page": 4}


def test_no_claim_is_named_when_nothing_ties_it_to_the_difference():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", row=1),
                             claim("B", date(2026, 2, 1), "90", row=2)],
                   totals={"incurred_total": Decimal("80")}, **ONE)
    item = files(doc)["attention"][0]
    assert item["kind"] == "mismatch" and item["claim_row_id"] is None


def test_status_moves_only_as_far_as_the_questions_allow():
    assert view_of()["account"]["status"] == "incomplete"
    aside = view_of(aside=True)["account"]
    assert (aside["status"], aside["status_label"]) == (
        "needs_review", "Needs review: 1 thing to settle before use")
    fixed = view_of(aside=True, corrected=True)["account"]
    assert (fixed["status"], fixed["status_label"]) == (
        "needs_review", "Every run is reconciled; 4 questions for the broker")
    whole = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE), lookback_years=1)
    assert whole["account"]["status"] == "ready"


def test_the_view_is_never_more_trusting_than_the_submission_summary():
    for kwargs in ({}, {"aside": True}, {"aside": True, "corrected": True}):
        submission, found = scenario(**kwargs)
        summary = summarise_submission(submission, found)
        status = build_view(submission, found, request=scenario_request())["account"]["status"]
        order = ["incomplete", "needs_review", "ready"]
        assert order.index(status) <= order.index(summary.status)


def test_two_insureds_are_not_combined_and_no_claim_disappears():
    one = document("one.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE)
    more = document("more.pdf", [claim("B", date(2025, 2, 1), "20")], terms=[year(2025)], valued=FRESH)
    other = document("other.pdf", [claim("Z", date(2026, 2, 1), "70")], insured="Someone Else Inc", **ONE)
    view = files(one, more, other)
    assert view["account"]["name"] == INSURED and view["account"]["established"] is False
    assert view["metrics"]["incurred"] is None and "more than one insured" in view["metrics"]["incurred_note"]
    assert view["metrics"]["loss_ratio"] is None and view["line_totals"]["GL"]["incurred"] is None
    assert view["attention"][0]["title"] == "The loss runs name 2 insureds"
    stranger = next(c for c in view["claims"] if c["number"] == "Z")
    assert stranger["year"] is None and "Someone Else Inc" in stranger["note"]
    assert sum(y["claims"] or 0 for y in view["years"]) == 2 and len(view["claims"]) == 3
    assert INSURED not in view["request_message"]


def test_a_run_naming_nobody_never_leads_the_account():
    named = document("one.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE)
    blank = [document(f"b{n}.pdf", [claim(f"B{n}", date(2026, 2, 1), "10")], insured=None, **ONE)
             for n in range(2)]
    view = files(*blank, named)
    assert view["account"]["name"] == INSURED
    assert "2 loss runs do not name the insured" in titles(view)
    assert files(*blank)["account"]["name"] is None


def test_a_document_awaiting_its_columns_withholds_the_totals():
    good = document("a.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE)
    odd = document("odd.pdf", [claim("B", date(2026, 2, 1), "10")], policy="Q", **ONE)
    found = {"a.pdf": result(good), "odd.pdf": result(odd, needs_mapping=True)}
    view = build_view(None, found, request=scenario_request(lookback_years=1))
    assert [d["status"] for d in view["documents"]] == ["clean", "mapping"]
    assert view["metrics"]["incurred"] is None and view["metrics"]["loss_ratio"] is None
    assert titles(view, "blocking") == ["odd.pdf needs its columns matched"]


def test_attachments_that_did_not_open_are_blocking_and_asked_for_again():
    submission, found = scenario(corrected=True)
    submission.attachments[-1].outcome = IntakeOutcome.FAILED
    lost = submission.attachments[1]
    lost.processing, lost.document_id = ProcessingState.FAILED, None
    view = build_view(submission, found, request=scenario_request())
    items = [i for i in view["attention"] if i["kind"] == "attachment"]
    assert [i["level"] for i in items] == ["blocking"] * 2
    assert {i["request_id"] for i in items} == {
        r["id"] for r in view["requests"] if r["kind"] == "unread"}
    assert view["account"]["status_label"] == "Incomplete: 2 attachments are not accounted for"
    # The rejected spreadsheet of the plain scenario is a decision, not a request.
    assert not [r for r in view_of()["requests"] if r["kind"] == "unread"]


def test_an_undated_run_is_one_question_not_two():
    view = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], terms=[year(2026)]),
                 lookback_years=1)
    items = [i for i in view["attention"] if "valuation date" in i["title"]]
    assert len(items) == 1 and items[0]["request_id"] == view["requests"][0]["id"]


def test_a_packets_runs_are_separate_questions():
    def run(number, line, valued):
        return LogicalRun(run_id=f"run-{number}", pages=[number], confidence=RunConfidence.PRINTED,
                          carrier="Ostermead Indemnity", policy_number=f"P-{number}",
                          named_insured=INSURED, line_of_business=line, valuation_date=valued,
                          policy_period_start=date(2026, 1, 1), policy_period_end=date(2027, 1, 1),
                          printed_totals={"incurred_total": Decimal(10 * number)})
    doc = document("packet.pdf", [claim("A", date(2026, 2, 1), "10", page=1, row=1),
                                  claim("B", date(2026, 3, 1), "99", page=2, row=1)],
                   totals={}, runs=[run(1, "GL", FRESH), run(2, "AUTO", FRESH)], page_count=2)
    view = files(doc, lookback_years=1)
    assert titles(view, "blocking") == ["Auto does not tie to the carrier's total"]
    cells = view["years"][0]["cells"]
    assert (cells["GL"]["state"], cells["AUTO"]["state"]) == ("current", "review")
    entry = view["documents"][0]
    assert (entry["runs"], entry["line"], entry["tie"]["printed"]) == (2, "GL, AUTO", "20.00")


def test_a_corrected_cell_shows_what_was_read_and_what_was_typed():
    submission, found = scenario(corrected=True)
    view = build_view(submission, found, request=scenario_request(), premiums=scenario_premiums())
    row = next(c for c in view["claims"] if c["number"] == MISREAD)
    assert row["edits"] == {"incurred_total": {"from": "68400.00", "to": "18400.00"}}
    assert row["method"] == "vision"
    before = {y["key"]: y["cells"]["AUTO"] for y in view_of()["years"]}
    after = {y["key"]: y["cells"]["AUTO"] for y in view["years"]}
    assert (before["2024"]["loss_ratio"], after["2024"]["loss_ratio"]) == ("111.5", "52.6")
    assert [k for k, cell in after.items() if cell["corrected"]] == ["2024"]
    assert not any(cell["corrected"] for cell in before.values())
    # Put back what was read, and nothing is corrected any more.
    fixed = next(c for c in found["doc-auto"].document.claims if c.claim_number == MISREAD)
    fixed.incurred_total = Decimal("68400")
    again = build_view(submission, found, request=scenario_request())
    assert next(c for c in again["claims"] if c["number"] == MISREAD)["edits"] == {}


def test_only_the_cell_an_open_mismatch_points_at_is_suspect():
    def marked(view):
        return [(y["key"], line) for y in view["years"] for line, cell in y["cells"].items()
                if cell["suspect"]]
    assert marked(view_of()) == [("2024", "AUTO")] and marked(view_of(corrected=True)) == []
    nobody = document("a.pdf", [claim("A", date(2026, 2, 1), "10", row=1),
                                claim("B", date(2026, 2, 1), "90", row=2)],
                      totals={"incurred_total": Decimal("80")}, **ONE)
    assert marked(files(nobody)) == []
    # Two claims that each fail their own arithmetic are both pointed at.
    both = document("b.pdf", [claim("A", date(2026, 2, 1), "10", incurred="11", row=1),
                              claim("B", date(2025, 2, 1), "10", incurred="12", row=2)],
                    terms=[year(2025), year(2026)], valued=FRESH)
    assert marked(files(both, lookback_years=2)) == [("2026", "GL"), ("2025", "GL")]


def test_cells_say_what_is_in_force_and_what_comes_from_a_dropped_claim():
    cells = {y["key"]: y["cells"]["GL"] for y in view_of()["years"]}
    assert [cells[k]["in_force"] for k in sorted(cells)] == [False] * 4 + [True]
    assert (cells["2026"]["months"], cells["2025"]["months"], cells["2023"]["months"]) == (11, 12, None)
    assert (cells["2025"]["dropped_count"], cells["2025"]["dropped_incurred"]) == (1, "12500.00")
    assert (cells["2026"]["dropped_count"], cells["2026"]["dropped_incurred"]) == (0, None)
    assert (cells["2024"]["state"], cells["2024"]["claims"], cells["2024"]["open"]) == ("stale", 3, 1)
    stale = next(i for i in view_of()["attention"] if i["kind"] == "stale")
    assert stale["detail"].startswith("2024 has 1 claim still open.")


@pytest.mark.parametrize("kwargs", [{}, {"corrected": True}])
def test_line_totals_are_the_sum_of_their_own_cells(kwargs):
    view = view_of(**kwargs)
    for line, total in view["line_totals"].items():
        cells = [y["cells"][line] for y in view["years"] if y["cells"][line]["incurred"]]
        assert Decimal(total["incurred"]) == sum(Decimal(c["incurred"]) for c in cells)
        assert (total["claims"], total["open"]) == tuple(
            sum(c[f] for c in cells) for f in ("claims", "open"))
        over = [c for c in cells if not c["in_force"] and c["premium"]]
        assert Decimal(total["premium_expired"]) == sum(Decimal(c["premium"]) for c in over)
        assert Decimal(total["incurred_expired"]) == sum(Decimal(c["incurred"]) for c in over)
    for field in ("incurred", "premium_expired", "incurred_expired"):
        assert Decimal(view["account_total"][field]) == sum(
            Decimal(t[field]) for t in view["line_totals"].values())
    assert view["metrics"]["loss_ratio"] == view["account_total"]["loss_ratio_expired"]


def test_an_account_with_one_line_totals_only_that_line():
    submission, found = scenario(aside=True)
    found = {"doc-wc": found["doc-wc"]}
    submission.attachments = submission.attachments[:1]
    view = build_view(submission, found, request=scenario_request(), premiums=scenario_premiums())
    assert view["lines"] == ["WC"] and view["account"]["status"] == "ready"
    assert view["metrics"]["incurred"] == view["account_total"]["incurred"] == "128328.25"
    assert {**view["account_total"]} == view["line_totals"]["WC"]
    assert Decimal(view["metrics"]["incurred"]) == sum(Decimal(y["incurred"]) for y in view["years"])


def test_large_claims_are_biggest_first_with_dated_movement():
    view = view_of()
    rows = {(c["document_id"], c["row_id"]): c for c in view["claims"]}
    large = [rows[ref["document_id"], ref["row_id"]] for ref in view["large_claims"]]
    assert [c["number"] for c in large] == [
        "FC-25-0131", MISREAD, "BA-260811-01", "QW23-0317", "OGL-24-118"]
    assert [ref["movement"] for ref in view["large_claims"]] == [
        {"from": "45000.00", "to": "128500.00", "delta": "83500.00", "since": "2025-12-31"},
        None, None, None, None]


def test_a_recovery_column_that_is_not_printed_is_said_not_zeroed():
    view = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10", "0", None)], totals={}, **ONE),
                 lookback_years=1)
    for held in (view["metrics"], view["years"][0], view["years"][0]["cells"]["GL"]):
        assert (held["recovery"], held["recovery_note"]) == (None, "Recovery is not printed.")
        assert held["incurred"] == "10.00"


def test_the_basis_question_is_one_item_and_does_not_hold_a_clean_account():
    view = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE), lookback_years=1)
    assert view["account"]["status"] == "ready"
    assert view["documents"][0]["basis"] == {
        "alae": "not stated", "alae_evidence": None, "deductible": "not stated"}
    item = next(i for i in view["attention"] if i["kind"] == "basis")
    assert (item["level"], item["request_id"]) == ("watch", "basis")
    assert {f["rule"] for f in item["findings"]} == {"R-18"} and len(item["findings"]) == 2
    assert [r["kind"] for r in view["requests"]] == ["basis"]


def test_the_sample_says_it_is_one():
    view = build_view(*scenario(), request=scenario_request(), **SAMPLE)
    assert view["account_label"] == "sample" and "Synthetic sample" in view["sample_note"]
    assert view_of()["account_label"] is None and view_of()["sample_note"] is None


def test_a_year_with_no_run_at_all_shows_no_figures():
    view = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE), lookback_years=2)
    empty = view["years"][1]
    assert {empty[f] for f in ("claims", "open", "paid", "incurred", "largest")} == {None}
    assert view["metrics"]["incurred_note"] == "Leaves out GL 2025: not in the file."


def test_premiums_are_echoed_per_term_and_blank_means_none():
    view = view_of()
    cells = {y["key"]: y["cells"]["GL"] for y in view["years"]}
    assert cells["2025"]["term_key"] == "GL|2025-01-01|2026-01-01"
    assert (cells["2025"]["premium"], cells["2026"]["premium"]) == ("74300.00", None)
    assert cells["2026"]["loss_ratio"] is None and cells["2023"]["term_key"] is None
    assert view["metrics"]["loss_ratio_note"].startswith("Expired terms only. GL 2023 not in the")


@pytest.mark.parametrize("text, value", [
    ("48,500", "48500"), ("$48,500.00", "48500"), ("0", "0"), ("", None), ("  ", None), (None, None)])
def test_parse_premium(text, value):
    assert parse_premium(text) == (None if value is None else Decimal(value))


@pytest.mark.parametrize("text", ["-5", "(5.00)", "about 50k", "="])
def test_parse_premium_refuses_what_it_cannot_read(text):
    with pytest.raises(ValueError):
        parse_premium(text)


def test_as_of_defaults_to_the_day_the_email_was_sent():
    submission, _ = scenario()
    assert default_request(submission).as_of == AS_OF
    assert default_request(None).as_of == date.today()
    moved = replace(scenario_request(), as_of=date(2026, 12, 31))
    view = build_view(*scenario(), request=moved)
    stale = next(i for i in view["attention"] if i["kind"] == "stale")
    assert "Valued Jun 30, 2026, 184 days before Dec 31, 2026." in stale["detail"]


def test_attention_is_in_the_order_to_deal_with_it():
    def item(id, kind, level):
        return {"id": id, "kind": kind, "level": level}
    wanted = [
        item("run:a", "mismatch", "blocking"), item("run:b", "finding", "blocking"),
        item("identity:x", "identity", "blocking"), item("attachment:1", "attachment", "blocking"),
        item("identity:line", "identity", "ask"), item("missing:GL", "missing", "ask"),
        item("stale:a", "stale", "ask"), item("dropped:a", "dropped", "ask"),
        item("development:a", "development", "watch"), item("identity:outside", "identity", "watch"),
        item("premium:unused", "finding", "watch"), item("basis", "basis", "watch"),
        item("file:2", "attachment", "blocking")]
    ordered = [i["id"] for i in order_attention(wanted[::-1])]
    place = {id: index for index, id in enumerate(ordered)}
    assert [place[i["id"]] for i in wanted if i["kind"] in (
        "mismatch", "missing", "stale", "dropped", "development", "basis")] == [0, 5, 6, 7, 8, 11]
    assert set(ordered[1:4]) == {"run:b", "identity:x", "attachment:1"}
    assert ordered[4] == "identity:line" and ordered[-1] == "file:2"


# --- what must never be decided in silence ----------------------------------


def test_a_claim_under_two_spellings_of_one_policy_blocks_the_account():
    old = document("old.pdf", [claim("A-1", date(2026, 2, 1), "10")], policy="GL-1",
                   terms=[year(2026)], valued=date(2026, 10, 31))
    new = document("new.pdf", [claim("A-1", date(2026, 2, 1), "90")], policy="GL 1", **ONE)
    view = files(old, new, lookback_years=1)
    assert view["account"]["status"] == "needs_review" and len(view["claims"]) == 2
    assert view["metrics"]["incurred"] is None
    assert "may be counted twice" in view["metrics"]["incurred_note"]
    assert view["account_total"]["incurred"] is None and view["line_totals"]["GL"]["incurred"] is None
    [item] = [i for i in view["attention"] if i["kind"] == "identity"]
    assert item["level"] == "blocking" and item["title"].startswith("1 GL claim is listed twice")
    assert "GL-1 and" in item["detail"] and "GL 1." in item["detail"]
    assert not any(c["trusted"] for c in view["claims"])


def test_two_runs_of_one_day_that_disagree_block_and_say_what_each_has():
    a = document("a.pdf", [claim("A-1", date(2026, 2, 1), "10")], **ONE)
    b = document("b.pdf", [claim("A-1", date(2026, 2, 1), "90")], **ONE)
    view = files(a, b, lookback_years=1)
    assert view["years"][0]["cells"]["GL"]["state"] == "review"
    [item] = [i for i in view["attention"] if i["level"] == "blocking"]
    assert item["title"] == "Two GL runs valued Nov 30, 2026 disagree on A-1"
    assert "90.00 on b.pdf and 10.00 on a.pdf" in item["detail"]
    assert view["claims"][0]["note"] == "a.pdf, valued the same day, has incurred total 10.00."


def packet(insureds, name="packet.pdf"):
    runs = [LogicalRun(run_id=f"run-{n}", pages=[n], confidence=RunConfidence.PRINTED,
                       carrier="Ostermead Indemnity", policy_number=f"P-{n}", named_insured=insured,
                       line_of_business="GL", valuation_date=FRESH,
                       policy_period_start=date(2026, 1, 1), policy_period_end=date(2027, 1, 1),
                       printed_totals={"incurred_total": Decimal(10 * n)})
            for n, insured in enumerate(insureds, start=1)]
    return document(name, [claim(f"C-{n}", date(2026, 2, 1), str(10 * n), page=n, row=1)
                           for n in range(1, len(runs) + 1)],
                    totals={}, runs=runs, page_count=len(runs), insured=insureds[0])


def test_a_packet_holding_a_second_insured_is_two_accounts():
    doc = packet([INSURED, "Someone Else Inc", INSURED])
    before = doc.model_dump()
    found = results(doc)
    view = build_view(None, found, request=scenario_request(lookback_years=1))
    assert canonical_status(found["packet.pdf"].reconciliation) is DocumentStatus.CLEAN
    assert view["account"]["name"] == INSURED and view["account"]["established"] is False
    assert view["account"]["status"] == "needs_review"
    assert view["metrics"]["claims"] == 2 and view["metrics"]["incurred"] is None
    assert "more than one insured" in view["metrics"]["incurred_note"]
    assert view["account_total"]["incurred"] is None and not view["account_total"]["totals_final"]
    stranger = next(c for c in view["claims"] if c["number"] == "C-2")
    assert (stranger["year"], stranger["run_id"]) == (None, "run-2")
    assert "Someone Else Inc" in stranger["note"] and len(view["claims"]) == 3
    [item] = [i for i in view["attention"] if i["level"] == "blocking"]
    assert item["title"] == "The loss runs name 2 insureds" and item["page"] == 2
    assert "packet.pdf holds loss runs of more than one." in item["detail"]
    assert INSURED not in view["request_message"] and doc.model_dump() == before


def test_a_packet_of_one_insured_stays_whole_and_a_nameless_run_is_never_lent_a_name():
    one = files(packet([INSURED, INSURED.upper(), None]), lookback_years=1)
    assert one["metrics"]["claims"] == 3 and one["metrics"]["incurred"] == "60.00"
    mixed = files(packet([INSURED, "Someone Else Inc", None]), lookback_years=1)
    assert mixed["metrics"]["claims"] == 1 and len(mixed["claims"]) == 3
    assert "does not name the insured" in next(
        c for c in mixed["claims"] if c["number"] == "C-3")["note"]


def test_a_run_that_gave_no_claims_shows_nothing_and_says_why():
    view = files(document("a.pdf", [claim("A", date(2026, 2, 1), "10")], **ONE),
                 document("wc.pdf", [], line="WC", policy="W-1", totals={}, **ONE), lookback_years=1)
    cell = view["years"][0]["cells"]["WC"]
    for held in (cell, cell["terms"][0]):
        assert {held[f] for f in ("claims", "open", "paid", "reserve", "incurred")} == {None}
        assert "no claims were read from wc.pdf" in held["note"]
    for held in (view["line_totals"]["WC"], view["account_total"], view["metrics"]):
        assert held["incurred"] is None
    assert "no claims were read from wc.pdf" in view["metrics"]["incurred_note"]
    assert "0.00" not in json.dumps([cell, view["line_totals"]["WC"]])
    alone = files(document("wc.pdf", [], line="WC", totals={}, valued=FRESH), lookback_years=1)
    assert alone["metrics"]["incurred"] is None and alone["metrics"]["claims"] == 0


def test_a_total_is_final_only_when_nothing_is_open():
    def final(view):
        return {**{line: t["totals_final"] for line, t in view["line_totals"].items()},
                "all": view["account_total"]["totals_final"]}
    assert final(view_of()) == {"GL": False, "AUTO": False, "WC": True, "all": False}
    assert final(view_of(corrected=True)) == {"GL": False, "AUTO": True, "WC": True, "all": False}
    assert view_of()["line_totals"]["AUTO"]["confirmed"] is False
    assert view_of()["line_totals"]["GL"]["confirmed"] is True
    submission, found = scenario()
    submission.attachments = [submission.attachments[0], submission.attachments[-1]]
    def comp():
        return build_view(submission, {"doc-wc": found["doc-wc"]}, request=scenario_request())
    assert comp()["account_total"]["totals_final"] is False  # a file nobody has looked at
    submission.attachments[-1].set_aside = True
    assert comp()["account_total"]["totals_final"] is True


def test_the_runs_own_columns_show_that_expense_is_in_paid():
    view = view_of()
    basis = {d["filename"]: d["basis"] for d in view["documents"] if d["basis"]}
    comp = basis["Quillhaven WC loss run 2022-2026.pdf"]
    assert comp == {"alae": "paid expense included", "deductible": "not stated", "alae_evidence":
                    "Paid indemnity, medical and expense add to total paid on all 19 rows."}
    assert {b["alae"] for b in basis.values() if b is not comp} == {"not stated"}
    ask = next(r for r in view["requests"] if r["id"] == "basis")
    assert "for Fennick Casualty, Ostermead Indemnity and Dunmarrow Casualty whether" in ask["text"]
    row = next(c for c in view["claims"] if c["number"] == "QW23-0317")
    assert (row["paid_indemnity"], row["paid_medical"], row["paid_expense"]) == (
        "17450.00", "22100.00", "2310.00")


def test_the_message_greets_the_sender():
    assert view_of()["request_message"].startswith("Hello Dana,\n\nThank you")
