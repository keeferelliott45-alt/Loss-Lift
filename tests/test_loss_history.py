"""The account by policy year and line: what is covered, current, and countable."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from core.account import build_account
from core.loss_history import (
    CURRENT, MISSING, NOT_EXPECTED, OUTSIDE, REVIEW, STALE, UNRESOLVED, UNSTATED_LINE,
    HistoryRequest, build_loss_history, loss_ratio, request_message, term_key,
    year_spans,
)
from core.schema import (
    AlaeTreatment, ClaimStatus, DeductibleBasis, LineOfBusiness, LogicalRun, RunConfidence,
)
from tests.workspace_fixtures import (
    AS_OF, INSURED, claim, document, result, scenario_documents, scenario_premiums, year,
)

FRESH = date(2026, 11, 30)
FIVE = [year(y) for y in range(2022, 2027)]


def history(*documents, premiums=None, **settings):
    settings.setdefault("as_of", AS_OF)
    reconciled = {doc.document_id: result(doc).reconciliation for doc in documents}
    account = build_account(INSURED, documents, reconciled)
    return build_loss_history(account, HistoryRequest(premiums=premiums or {}, **settings))


def row(found, key):
    return next(y for y in found.years if y.key == str(key))


def states(found, line):
    return {y.key: y.cells[line].state for y in found.years}


def one_a_year(prefix, years):
    return [claim(f"{prefix}-{y}", date(y, 6, 1), "1000", row=y) for y in years]


# --- the scenario ----------------------------------------------------------


def test_the_scenario_reads_as_an_underwriter_would():
    found = history(*scenario_documents(), premiums=scenario_premiums())
    assert found.lines == ("GL", "AUTO", "WC")
    assert [y.key for y in found.years] == ["2026", "2025", "2024", "2023", "2022"]
    assert states(found, "GL") == {"2026": CURRENT, "2025": CURRENT, "2024": STALE,
                                   "2023": MISSING, "2022": STALE}
    assert set(states(found, "AUTO").values()) == {REVIEW}
    assert set(states(found, "WC").values()) == {CURRENT}
    assert [c.history.claim_number for c in found.dropped] == ["FC-25-0152"]
    assert found.developed[0].history.claim_number == "FC-25-0131"
    assert found.developed[0].development == Decimal("83500.00")
    assert [r.kind for r in found.requests] == ["missing", "stale", "dropped", "basis"]
    assert (found.years_complete, found.years_required) == (0, 5)
    assert history(*scenario_documents(corrected=True)).years_complete == 2


def test_year_rows_and_cells_are_the_sum_of_the_claims_each_once():
    found = history(*scenario_documents())
    numbers = [c.history.claim_number for c in found.claims]
    assert len(numbers) == len(set(numbers)) == 48  # 53 rows read, 5 on two runs, 0 lost
    for figure in ("paid", "reserve", "recovery", "incurred"):
        def total(claims):
            return sum((getattr(c.claim, f"{figure}_total") for c in claims), Decimal(0))
        for y in found.years:
            assert getattr(y.totals, figure) == total(y.claims)  # every year has some run
            cells = [c for c in y.cells.values() if c.totals is not None]
            assert getattr(y.totals, figure) == sum(getattr(c.totals, figure) for c in cells)
        assert getattr(found.totals, figure) == total(found.claims)
        assert getattr(found.totals, figure) == sum(getattr(y.totals, figure) for y in found.years)
    assert sum(y.totals.claims for y in found.years) == found.totals.claims == 48


# --- currency --------------------------------------------------------------


@pytest.mark.parametrize("age, state", [(0, CURRENT), (90, CURRENT), (91, STALE), (-1, REVIEW)])
def test_valuation_age_at_the_boundary(age, state):
    found = history(document("a.pdf", one_a_year("A", [2026]), terms=[year(2026)],
                             valued=AS_OF - timedelta(days=age)), lookback_years=1)
    term = found.terms[0]
    assert (term.state, term.age_days, term.stale) == (state, age, state == STALE)


def test_no_valuation_date_is_review_and_asks_for_a_valued_run():
    found = history(document("a.pdf", one_a_year("A", [2026]), terms=[year(2026)]),
                    lookback_years=1)
    assert found.terms[0].state == REVIEW and found.terms[0].age_days is None
    assert "prints no valuation date" in found.requests[0].text


def test_the_latest_valuation_of_a_term_decides():
    old = document("old.pdf", one_a_year("A", [2026]), terms=[year(2026)],
                   valued=AS_OF - timedelta(days=300))
    new = document("new.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH)
    found = history(old, new, lookback_years=1)
    assert len(found.terms) == 1 and found.terms[0].state == CURRENT
    assert found.terms[0].source.source_filename == "new.pdf"
    assert found.totals.claims == 1 and [r.kind for r in found.requests] == ["basis"]


def test_an_undated_run_never_outranks_a_dated_one():
    dated = document("dated.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH)
    undated = document("undated.pdf", one_a_year("A", [2026]), terms=[year(2026)])
    found = history(undated, dated, lookback_years=1)
    assert found.terms[0].source.source_filename == "dated.pdf"


def test_a_run_that_is_not_clean_is_review_even_when_it_is_also_stale():
    doc = document("a.pdf", one_a_year("A", [2026]), terms=[year(2026)],
                   valued=AS_OF - timedelta(days=200),
                   totals={"incurred_total": Decimal("999.00")})
    key = term_key("GL", *year(2026))
    found = history(doc, premiums={key: Decimal(2000)}, lookback_years=1)
    term = found.terms[0]
    assert term.state == REVIEW and term.stale
    assert "The loss ratio uses figures still under review." in term.notes
    assert [r.kind for r in found.requests] == ["stale", "basis"]


# --- what is missing -------------------------------------------------------


def test_lookback_counts_back_from_the_term_in_force():
    doc = document("a.pdf", one_a_year("A", [2024, 2025, 2026]),
                   terms=[year(2024), year(2025), year(2026)], valued=FRESH)
    assert states(history(doc, lookback_years=3), "GL") == {
        "2026": CURRENT, "2025": CURRENT, "2024": CURRENT}
    assert states(history(doc, lookback_years=5), "GL")["2022"] == MISSING
    # An older term than asked for is shown, and not held against the account.
    found = history(doc, lookback_years=2)
    assert row(found, 2024).required is False and found.years_required == 2


def test_missing_years_have_no_figures_and_one_question_per_line():
    doc = document("a.pdf", one_a_year("A", [2023, 2026]), terms=[year(2023), year(2026)],
                   valued=FRESH)
    found = history(doc)
    cell = row(found, 2024).cells["GL"]
    assert (cell.state, cell.totals, cell.premium) == (MISSING, None, None)
    assert row(found, 2024).start is None  # no run printed that term, so none is claimed
    assert row(found, 2024).totals is None  # and no line has a run: unknown, not zero
    asked = [r for r in found.requests if r.kind == "missing"]
    assert len(asked) == 1 and asked[0].years == (2022, 2024, 2025)
    assert "written confirmation that no coverage was in force" in asked[0].text


def test_a_line_that_stops_is_asked_about_unless_its_term_has_only_just_ended():
    doc = document("a.pdf", one_a_year("A", [2025]), terms=[year(2025)], valued=FRESH)
    assert states(history(doc, lookback_years=2), "GL") == {"2026": MISSING, "2025": CURRENT}
    just = document("a.pdf", one_a_year("A", [2025]), terms=[year(2025)], valued=date(2025, 12, 31))
    found = history(just, lookback_years=1, as_of=date(2026, 1, 20))
    assert states(found, "GL") == {"2025": CURRENT}


def test_a_line_is_only_asked_for_in_its_own_years():
    gl = document("gl.pdf", one_a_year("A", range(2022, 2027)), terms=FIVE, valued=FRESH)
    wc = document("wc.pdf", one_a_year("W", [2021]), terms=[year(2021)], valued=FRESH,
                  line=LineOfBusiness.WC, policy="W-1")
    found = history(gl, wc)
    assert states(found, "WC")["2021"] == CURRENT
    assert states(found, "GL")["2021"] == NOT_EXPECTED
    assert states(found, "WC")["2026"] == MISSING


def test_part_of_a_year_with_no_run_is_a_question_too():
    half = (date(2025, 1, 1), date(2025, 7, 1))
    doc = document("a.pdf", one_a_year("A", [2025, 2026]), terms=[half, year(2026)], valued=FRESH)
    found = history(doc, lookback_years=2)
    assert states(found, "GL") == {"2026": CURRENT, "2025": REVIEW}
    assert found.gaps[0].start == date(2025, 7, 1)
    assert "Jul 1, 2025 to Jan 1, 2026" in found.requests[0].text


def test_a_year_inside_a_longer_term_is_not_missing():
    long = (date(2023, 12, 1), date(2025, 1, 1))
    doc = document("a.pdf", [claim("A-1", date(2024, 5, 1), "10")], terms=[long, year(2025), year(2026)],
                   valued=FRESH)
    found = history(doc, lookback_years=3)
    assert states(found, "GL")["2024"] == NOT_EXPECTED
    assert not [r for r in found.requests if r.kind == "missing"]


def test_a_run_with_no_term_leaves_its_years_in_question_not_missing():
    doc = document("a.pdf", one_a_year("A", [2026]), valued=FRESH)
    found = history(doc, lookback_years=2)
    assert states(found, "GL") == {"2026": REVIEW, "2025": REVIEW, OUTSIDE: REVIEW}
    assert "does not print a policy term" in found.requests[0].text


# --- where a claim goes ----------------------------------------------------


def test_claims_in_no_term_or_two_keep_a_row_of_their_own():
    doc = document("a.pdf", [claim("IN", date(2025, 6, 1), "100", row=1),
                             claim("EDGE", date(2026, 1, 1), "200", row=2),
                             claim("OUT", date(2019, 6, 1), "400", row=3),
                             claim("UNDATED", None, "800", row=4)],
                   terms=[year(2025), year(2026)], valued=FRESH)
    found = history(doc, lookback_years=2)
    assert [y.key for y in found.years] == ["2026", "2025", OUTSIDE, UNRESOLVED]
    assert row(found, 2026).totals.claims == 0 and row(found, 2025).totals.incurred == 100
    assert {c.history.claim_number for c in row(found, OUTSIDE).claims} == {"OUT", "UNDATED"}
    assert row(found, UNRESOLVED).totals.incurred == 200
    assert found.totals.incurred == 1500 == sum(y.totals.incurred for y in found.years)


def test_overlapping_terms_of_what_may_be_one_policy_withhold_the_total():
    """An older run prints the term a day shorter, so the account sees two claims."""
    old = document("old.pdf", one_a_year("A", [2026]), terms=[(date(2026, 1, 1), date(2026, 12, 31))],
                   valued=date(2026, 10, 31))
    new = document("new.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH)
    found = history(old, new, lookback_years=1)
    assert all(t.state == REVIEW for t in found.terms)
    assert found.totals.incurred is None and "overlapping" in found.totals.why["incurred"]


def test_two_policies_in_one_year_are_two_terms_each_with_its_own_premium():
    one = document("one.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH, policy="P-1")
    two = document("two.pdf", one_a_year("B", [2026]), terms=[year(2026)], valued=FRESH, policy="P-2")
    found = history(one, two, lookback_years=1)
    keys = [t.key for t in found.terms]
    assert len(set(keys)) == 2 and all("P-" in key for key in keys)
    assert found.years[0].cells["GL"].state == CURRENT and found.totals.incurred == 2000
    # Typed when there was one policy: not credited to either now.
    typed = history(one, two, lookback_years=1,
                    premiums={term_key("GL", *year(2026)): Decimal(5000)})
    assert typed.account_total.premium is None and typed.unused_premiums == (term_key("GL", *year(2026)),)


def test_runs_that_cannot_be_told_apart_never_share_a_key():
    """Two policies, and two runs of the same carrier that name neither."""
    def run(name, prefix, policy):
        return document(name, one_a_year(prefix, [2026]), terms=[year(2026)], valued=FRESH,
                        policy=policy)
    found = history(run("1.pdf", "A", "P-1"), run("2.pdf", "B", "P-2"), run("3.pdf", "C", None),
                    run("4.pdf", "D", None), lookback_years=1)
    assert len({t.key for t in found.terms}) == len(found.terms) == 4
    assert [t.totals.claims for t in found.terms] == [1, 1, 1, 1]
    # The unnamed runs could be either policy, so none of the four is settled.
    assert {t.state for t in found.terms} == {REVIEW}


def test_an_unstated_line_is_a_column_and_never_a_guess():
    gl = document("gl.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH)
    unsaid = document("x.pdf", one_a_year("B", [2025]), terms=[year(2025)], valued=FRESH,
                      line=None, policy="X-1")
    found = history(gl, unsaid, lookback_years=2)
    assert found.lines == ("GL", UNSTATED_LINE)
    cell = row(found, 2025).cells["GL"]
    assert cell.state == MISSING and "does not state its line" in cell.notes[0]
    assert row(found, 2025).cells[UNSTATED_LINE].totals.claims == 1


def test_a_packet_run_does_not_borrow_the_documents_line():
    def run(number, page, line, term):
        return LogicalRun(run_id=f"run-{number}", pages=[page], confidence=RunConfidence.PRINTED,
                          carrier="Ostermead Indemnity", policy_number=f"P-{number}",
                          named_insured=INSURED, line_of_business=line, valuation_date=FRESH,
                          policy_period_start=term[0], policy_period_end=term[1])
    doc = document("packet.pdf", [claim("A", date(2026, 2, 1), "1", page=1, row=1),
                                  claim("B", date(2026, 2, 1), "2", page=2, row=1)],
                   totals={}, runs=[run(1, 1, LineOfBusiness.GL, year(2026)),
                                    run(2, 2, None, year(2026))])
    found = history(doc, lookback_years=1)
    assert {c.history.claim_number: c.line for c in found.claims} == {"A": "GL", "B": UNSTATED_LINE}


# --- figures ---------------------------------------------------------------


def test_an_absent_amount_makes_the_total_absent_with_the_reason():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", "0", None, row=1),
                             claim("B", date(2026, 3, 1), "20", "0", "0", row=2)],
                   terms=[year(2026)], valued=FRESH, totals={})
    assert history(doc, lookback_years=1).totals.largest == 20
    totals = history(doc, lookback_years=1).totals
    assert totals.recovery is None and totals.paid == 30
    assert totals.why == {"recovery": "Not totalled: 1 claim of 2 has no recovery amount."}


def test_a_clean_run_listing_no_claim_in_a_term_is_zero_not_missing():
    doc = document("a.pdf", one_a_year("A", [2026]), terms=[year(2025), year(2026)], valued=FRESH)
    totals = row(history(doc, lookback_years=2), 2025).cells["GL"].totals
    assert (totals.claims, totals.incurred, totals.largest) == (0, Decimal(0), None)


def test_mixed_currencies_are_not_added():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", row=1),
                             claim("B", date(2026, 3, 1), "20", row=2, currency="CAD")],
                   terms=[year(2026)], valued=FRESH)
    assert history(doc, lookback_years=1).totals.incurred is None


def test_losses_in_two_currencies_have_no_ratio_between_them():
    doc = document("a.pdf", [claim("A", date(2024, 2, 1), "10", row=1),
                             claim("B", date(2025, 3, 1), "20", row=2, currency="CAD")],
                   terms=[year(2024), year(2025)], valued=FRESH)
    total = history(doc, premiums={term_key("GL", *year(y)): Decimal(100) for y in (2024, 2025)}
                    ).account_total
    assert (total.premium, total.incurred, total.loss_ratio) == (None, None, None)
    assert total.note.startswith("No loss ratio: the terms are in more than one currency.")


def test_uncertain_identity_is_not_totalled():
    named = document("a.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH)
    unsaid = document("b.pdf", one_a_year("A", [2026]), terms=[year(2026)],
                      valued=date(2026, 10, 31), carrier=None)
    found = history(named, unsaid, lookback_years=1)
    assert found.totals.incurred is None and "counted twice" in found.totals.why["incurred"]
    assert all(t.state == REVIEW for t in found.terms)


@pytest.mark.parametrize("incurred, premium, ratio", [
    ("500", "1000", "50.0"), ("1", "3", "33.3"), ("2", "3", "66.7"), ("1", "800", "0.1"),
    (None, "1000", None), ("500", None, None), ("500", "0", None)])
def test_loss_ratio_needs_both_halves(incurred, premium, ratio):
    value = loss_ratio(incurred and Decimal(incurred), premium and Decimal(premium))
    assert value == (None if ratio is None else Decimal(ratio))


def test_the_expired_ratio_takes_both_halves_from_the_same_terms():
    doc = document("a.pdf", one_a_year("A", [2022, 2024, 2025, 2026]),
                   terms=[year(2022), year(2024), year(2025), year(2026)], valued=FRESH)
    keys = {y: term_key("GL", *year(y)) for y in (2022, 2024, 2025, 2026)}
    found = history(doc, premiums={keys[2022]: Decimal(0), keys[2024]: Decimal(4000),
                                   keys[2025]: None, keys[2026]: Decimal(1000)})
    for total in (found.line_totals["GL"], found.account_total):
        assert (total.incurred, total.premium, total.loss_ratio) == (1000, 4000, Decimal("25.0"))
        assert total.totals.incurred == 4000  # every claim, in the ratio or not
        assert total.note == ("GL 2023 not in the file. GL 2022 and 2025 without a premium. "
                              "2026 term still in force.")
    assert row(found, 2022).loss_ratio is None
    assert any("premium entered is zero" in n for n in row(found, 2022).cells["GL"].notes)
    current = row(found, 2026).cells["GL"]
    assert current.terms[0].in_force and current.loss_ratio == 100
    assert "11 months of losses against the full term's premium" in current.notes[-1]
    with pytest.raises(ValueError):
        HistoryRequest(as_of=AS_OF, premiums={keys[2024]: Decimal(-1)})


def test_a_ratio_is_withheld_where_one_term_or_line_has_no_premium():
    one = document("one.pdf", one_a_year("A", [2025]), terms=[year(2025)], valued=FRESH, policy="P-1")
    two = document("two.pdf", one_a_year("B", [2025]), terms=[year(2025)], valued=FRESH, policy="P-2")
    wc = document("wc.pdf", one_a_year("W", [2025]), terms=[year(2025)], valued=FRESH,
                  line=LineOfBusiness.WC, policy="W-1")
    keys = {t.policy or t.line: t.key for t in history(one, two, wc).terms}
    some = history(one, two, wc, premiums={keys["P-1"]: Decimal(5000), keys["W-1"]: Decimal(5000)})
    cells = row(some, 2025).cells
    assert (cells["GL"].premium, cells["GL"].loss_ratio, cells["WC"].loss_ratio) == (5000, None, 20)
    assert "No loss ratio" in cells["GL"].notes[-1] and row(some, 2025).loss_ratio is None
    assert some.account_total.loss_ratio == 20 and some.account_total.incurred == 2000
    every = history(one, two, wc, premiums={key: Decimal(5000) for key in keys.values()})
    assert row(every, 2025).loss_ratio == row(every, 2025).cells["GL"].loss_ratio == 20


@pytest.mark.parametrize("end, valued, months, in_force", [
    (date(2027, 1, 1), date(2026, 11, 30), 11, True), (date(2026, 12, 31), date(2026, 12, 14), 11, True),
    (date(2027, 1, 1), date(2026, 11, 29), 10, True), (date(2026, 7, 1), date(2026, 11, 30), 6, False),
    (date(2026, 12, 14), date(2026, 12, 14), 11, False), (date(2027, 1, 1), date(2025, 12, 31), 0, True)])
def test_months_run_to_the_valuation_and_stop_at_the_term(end, valued, months, in_force):
    term = history(document("a.pdf", one_a_year("A", [2026]), terms=[(date(2026, 1, 1), end)],
                            valued=valued), lookback_years=1).terms[0]
    assert (term.months, term.in_force, term.expired) == (months, in_force, not in_force)


def test_the_same_number_on_two_rows_of_one_run_is_not_development():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", row=1),
                             claim("A", date(2026, 2, 1), "90", row=2)],
                   terms=[year(2026)], valued=FRESH)
    found = history(doc, lookback_years=1)
    assert found.claims[0].development is None and not found.developed
    assert found.terms[0].state == REVIEW  # R-11 holds the run


def test_a_later_run_without_the_line_moves_the_claims_and_says_so():
    first = document("gl.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=date(2026, 10, 31))
    later = document("later.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=FRESH, line=None)
    found = history(first, later, lookback_years=1)
    cells = found.years[0].cells
    assert (cells["GL"].totals.claims, cells[UNSTATED_LINE].totals.claims) == (0, 1)
    assert cells["GL"].state == REVIEW and "counted under another line" in cells["GL"].notes[0]


def test_years_in_a_row_read_as_a_range():
    assert year_spans([2023]) == "2023" and year_spans([2024, 2022]) == "2022 and 2024"
    assert year_spans([2019, 2020, 2021, 2023, 2024]) == "2019 to 2021, 2023 and 2024"


# --- the message -----------------------------------------------------------


def test_the_message_is_one_plain_line_per_request():
    found = history(*scenario_documents())
    text = request_message(INSURED, found.requests)
    assert [line[:2] for line in text.split("\n") if line[:1].isdigit()] == ["1.", "2.", "3.", "4."]
    assert "valued Jun 30, 2026. Please send one valued on or after Sep 15, 2026." in text
    assert request_message(INSURED, ()) == ""


def test_the_basis_is_asked_once_naming_only_the_carriers_that_do_not_say():
    def run(name, carrier, **said):
        doc = document(name, one_a_year(name, [2026]), terms=[year(2026)], valued=FRESH,
                       carrier=carrier, policy=name)
        for held in doc.claims:
            for field, value in said.items():
                setattr(held, field, value)
        return doc
    says = dict(alae_treatment=AlaeTreatment.INCLUDED, deductible_basis=DeductibleBasis.GROSS)
    quiet = [run("a.pdf", "Alder Mutual"), run("b.pdf", "Alder Mutual"), run("c.pdf", "Birch Casualty")]
    asked = [r for r in history(*quiet, run("d.pdf", "Cedar Indemnity", **says)).requests
             if r.kind == "basis"]
    assert len(asked) == 1 and asked[0].carrier == "Alder Mutual, Birch Casualty"
    assert "Cedar" not in asked[0].text and "gross or net of the deductible" in asked[0].text
    half = run("e.pdf", "Cedar Indemnity", alae_treatment=AlaeTreatment.SEPARATE)
    text = history(half).requests[-1].text
    assert "ALAE" not in text and text.startswith("Cedar Indemnity: please confirm whether")
    assert not [r for r in history(run("d.pdf", "Cedar", **says)).requests if r.kind == "basis"]


def test_old_runs_with_claims_still_open_are_asked_for_first():
    old = AS_OF - timedelta(days=200)
    shut = document("gl.pdf", one_a_year("A", [2026]), terms=[year(2026)], valued=old)
    still = document("wc.pdf", [claim("W", date(2026, 2, 1), "10", "50")], terms=[year(2026)],
                     valued=old, line=LineOfBusiness.WC, policy="W-1")
    asked = [r.line for r in history(shut, still, lookback_years=1).requests if r.kind == "stale"]
    assert asked == ["WC", "GL"]


def test_reported_but_unknown_status_is_not_counted_open():
    doc = document("a.pdf", [claim("A", date(2026, 2, 1), "10", row=1, status=ClaimStatus.UNKNOWN),
                             claim("B", date(2026, 2, 1), "10", row=2, status=ClaimStatus.REOPENED)],
                   terms=[year(2026)], valued=FRESH)
    assert history(doc, lookback_years=1).totals.open == 1
