"""The account session behind ``python -m ui``: events in, answers out, no sockets."""

from __future__ import annotations

import base64
import io
import json
import tempfile
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from openpyxl import Workbook, load_workbook

from core.schema import NullReason
from tests.submission_fixtures import claim_rows, eml, loss_run_pdf
from ui import reading, session as desk
from ui.pages import PAGE_WIDTH, PageStore, draw_page
from ui.reading import MAPPING_REASON, Dropped, Progress, Refused
from ui.session import Session, typed_amount, typed_date

PERIOD = "01/01/2022 - 01/01/2023"


@pytest.fixture(autouse=True)
def quiet_desk(monkeypatch, tmp_path):
    """No model, and staged copies under this test's own folder so leftovers show."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def staged_in(folder: Path) -> list[Path]:
    return [p for d in folder.glob("losslift-*") for p in d.iterdir() if p.suffix != ".json"]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def opened(*files: tuple[str, bytes], **options) -> tuple[Session, dict]:
    s = Session(has_sample=lambda: False, **options)
    first = s.handle({"type": "files", "nonce": 1,
                      "files": [{"name": name, "b64": b64(data)} for name, data in files]})
    assert first["screen"] == "reading", first
    s.settle()
    return s, s.handle({"type": "hello"})


@pytest.fixture
def account():
    s, state = opened(("run.pdf", loss_run_pdf(rows=claim_rows(4), period=PERIOD)))
    assert state["screen"] == "account", state
    yield s, state["view"]
    s.end()


def spot(view: dict, field: str = "incurred_total", at: int = 0) -> dict:
    claim = view["claims"][at]
    return {"document_id": claim["document_id"], "row_id": claim["row_id"], "field": field}


def refused(answer: dict, *words: str) -> str:
    assert answer.get("error"), answer
    assert "view" not in answer
    for word in words:
        assert word in answer["error"]["message"]
    return answer["error"]["message"]


# --------------------------------------------------------------------------
# Opening
# --------------------------------------------------------------------------


def test_the_desk_starts_empty_and_says_whether_there_is_a_sample():
    state = Session(has_sample=lambda: True).handle({"type": "hello"})
    assert (state["screen"], state["sample_available"], state["error"]) == ("intake", True, None)
    assert "sample" in refused(Session(has_sample=lambda: False).handle({"type": "sample"}))


def test_loose_files_and_an_email_dropped_together_are_one_account(quiet_desk):
    one, two = loss_run_pdf(rows=claim_rows(3), period=PERIOD), loss_run_pdf(
        rows=claim_rows(2, start=500), policy="GL-200", valuation="11/30/2022", period=PERIOD)
    mail = eml([("a.pdf", "application/pdf", one), ("a.pdf", "application/pdf", one),
                ("values.xlsx", "application/vnd.ms-excel", b"PK\x03\x04junk")])
    s, state = opened(("again.pdf", one), ("two.pdf", two), ("mail.eml", mail),
                      ("notes.docx", b"\x00\x01nothing"))
    view = state["view"]
    assert view["account"]["source"] == "email"
    assert view["settings"]["as_of"] == "2026-09-29", "the day the email was sent"
    found = [(d["position"], d["filename"], d["outcome"]) for d in view["documents"]]
    assert found == [(1, "a.pdf", "accepted"), (2, "a.pdf", "duplicate"),
                     (3, "values.xlsx", "rejected"), (4, "again.pdf", "duplicate"),
                     (5, "two.pdf", "accepted"), (6, "notes.docx", "rejected")]
    assert "attachment 1" in view["documents"][3]["reason"]
    assert view["metrics"]["claims"] == 5
    assert len(staged_in(quiet_desk)) == 2
    assert s.handle({"type": "close"})["screen"] == "intake"
    assert staged_in(quiet_desk) == [], "closing deletes every staged copy"


def test_loose_files_alone_are_called_files_and_dated_today(account):
    _, view = account
    assert view["account"]["source"] == "files"
    assert view["settings"]["as_of"] == date.today().isoformat()


def test_the_same_pdf_in_two_emails_is_read_once():
    pdf = loss_run_pdf(rows=claim_rows(2), period=PERIOD)
    calls = []
    progress = Progress()

    def run(source):
        calls.append(source.document_id)
        return reading._run(source)

    found = reading.read_files(
        [Dropped("1.eml", eml([("x.pdf", "application/pdf", pdf)])),
         Dropped("2.eml", eml([("y.pdf", "application/pdf", pdf)]))], progress, run)
    assert len(calls) == 1 == len(found.results)
    assert [a.outcome.value for a in found.submission.attachments] == ["accepted", "duplicate"]
    assert found.submission.attachments[1].duplicate_of == \
        found.submission.attachments[0].attachment_id
    reading_files = progress.view()["files"]
    assert reading_files == [{"name": "x.pdf", "status": "Read, 2 claims"},
                             {"name": "y.pdf", "status": "The same file again, read once"}]
    desk._discard(list(found.staged.values()))


def test_columns_nobody_knows_are_listed_and_never_guessed():
    book = Workbook()
    sheet = book.active
    for row in (["Zeta", "Quux", "Blorp"], ["a", "b", "c"], ["d", "e", "f"]):
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    s, state = opened(("odd.xlsx", data.getvalue()),
                      ("run.pdf", loss_run_pdf(rows=claim_rows(2), period=PERIOD)))
    entry = next(d for d in state["view"]["documents"] if d["filename"] == "odd.xlsx")
    assert (entry["status"], entry["reason"]) == ("mapping", MAPPING_REASON)
    assert "streamlit run app.py" in MAPPING_REASON
    assert state["view"]["metrics"]["incurred"] is None, "no total while claims are left out"
    refused(s.handle({"type": "open_document", "document_id": entry["id"]}),
            "streamlit run app.py", "odd.xlsx")
    s.end()


def test_a_spreadsheet_has_no_page_and_says_where_the_figure_was():
    text = ("Claim Number,Date of Loss,Status,Total Paid,Total Reserve,Total Incurred\n"
            "C-1,01/15/2022,Closed,100.00,0.00,100.00\nC-2,02/16/2022,Closed,50.00,0.00,50.00\n")
    s, state = opened(("run.csv", text.encode()))
    answer = s.handle({"type": "evidence", **spot(state["view"])})["evidence"]
    assert answer["image"] is None and answer["box"] is None
    assert "spreadsheet" in answer["note"] and "row" in answer["note"]
    s.end()


def test_when_nothing_could_be_read_the_door_says_why_and_keeps_nothing(quiet_desk):
    s, state = opened(("broken.pdf", b"%PDF-1.4 nothing"), ("mail.eml", b"\x00"))
    assert state["screen"] == "intake"
    assert "broken.pdf" in state["error"]["message"] and "mail.eml" in state["error"]["message"]
    assert staged_in(quiet_desk) == []
    s._start({"type": "files", "files": [
        {"name": "run.pdf", "b64": b64(loss_run_pdf(rows=claim_rows(2)))}]})
    s.settle()
    assert s.handle({"type": "hello"})["error"] is None
    s.end()


@pytest.mark.parametrize("files", [None, [], "x", [{"name": "a.pdf"}], [{"name": 1, "b64": ""}],
                                   [{"name": "a.pdf", "b64": "not base64!"}],
                                   [{"name": "a.pdf", "b64": ""}] * 26])
def test_files_that_did_not_arrive_whole_are_refused(files):
    s = Session(has_sample=lambda: False)
    answer = s.handle({"type": "files", "files": files})
    refused(answer)
    assert (answer["screen"], answer["busy"]) == ("intake", None)


def test_a_fault_while_reading_is_said_plainly_and_logs_no_claim_data(capsys):
    def reader(files, progress):
        raise RuntimeError("Claimant Jane Roe, 18,400.00")

    s, state = opened(("run.pdf", b"x"), reader=reader)
    assert "could not be read" in state["error"]["message"]
    said = capsys.readouterr().err
    assert "RuntimeError" in said and "Roe" not in said and "18,400" not in said


def test_stopping_while_a_file_is_read_deletes_what_was_staged(quiet_desk):
    started, go = threading.Event(), threading.Event()

    def run(source):
        started.set()
        go.wait(10)
        return reading._run(source)

    s = Session(has_sample=lambda: False,
                reader=lambda files, progress: reading.read_files(files, progress, run))
    pdf = b64(loss_run_pdf(rows=claim_rows(2)))
    other = b64(loss_run_pdf(rows=claim_rows(3)))
    s.handle({"type": "files", "files": [{"name": "a.pdf", "b64": pdf},
                                         {"name": "b.pdf", "b64": other}]})
    assert started.wait(10)
    busy = s.handle({"type": "progress"})
    assert busy["busy"]["files"] == [{"name": "a.pdf", "status": "Reading"},
                                     {"name": "b.pdf", "status": "Waiting"}]
    assert s.handle({"type": "sample"})["screen"] == "reading", "a second start changes nothing"
    assert s.handle({"type": "close", "nonce": 4})["screen"] == "reading"
    threading.Timer(0.1, go.set).start()
    assert s.end() is True
    assert staged_in(quiet_desk) == []


def stuck(monkeypatch, *names):
    """Files that will not go, as on Windows while another program has them open."""
    real = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name.startswith(".upload-") and self.exists():
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    return lambda: monkeypatch.setattr(Path, "unlink", real)


def test_a_copy_that_would_not_go_is_kept_track_of_and_tried_again(quiet_desk, monkeypatch):
    s, _ = opened(("a.pdf", loss_run_pdf(rows=claim_rows(2))))
    release = stuck(monkeypatch)
    said = s.handle({"type": "close"})["error"]["message"]
    assert "1 temporary copy" in said and "tries again" in said
    assert s.end() is False, "it is still there, so nobody may say it is gone"
    assert len(staged_in(quiet_desk)) == 1
    release()
    assert s.end() is True and staged_in(quiet_desk) == []


def test_a_copy_left_when_reading_failed_is_not_forgotten(quiet_desk, monkeypatch):
    release = stuck(monkeypatch)

    def broken(files, progress):
        def run(source):
            raise ValueError
        return reading.read_files(files, progress, run)

    s, state = opened(("a.pdf", loss_run_pdf(rows=claim_rows(2))), reader=broken)
    assert state["screen"] == "intake" and "temporary cop" in state["error"]["message"]
    assert s.end() is False and staged_in(quiet_desk)
    release()
    assert s.end() is True and staged_in(quiet_desk) == []


def test_the_console_says_a_copy_is_left_only_when_one_is(monkeypatch, capsys):
    from ui import __main__ as command

    class Closed:
        server_port, url = 1, "http://127.0.0.1:1/"

        def serve_forever(self, poll_interval):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    monkeypatch.setattr("ui.server.open_server", lambda session, port: Closed())
    monkeypatch.setattr(command.signal, "signal", lambda *_: None)
    monkeypatch.setattr(command, "_get_ready", lambda session: None)
    for gone, says in ((True, "are deleted"), (False, "may be left")):
        monkeypatch.setattr(Session, "end", lambda self, gone=gone: gone)
        assert command.main(["--no-browser", "--port", "0"]) == 0
        assert says in capsys.readouterr().out


# --------------------------------------------------------------------------
# Correcting
# --------------------------------------------------------------------------


def test_a_correction_runs_every_rule_and_undo_puts_everything_back(account):
    s, before = account
    after = s.handle({"type": "edit", **spot(before), "value": "51,000.00"})["view"]
    claim = after["claims"][0]
    assert claim["incurred"] == "51000.00"
    assert claim["edits"] == {"incurred_total": {"from": "1000.00", "to": "51000.00"}}
    assert after["documents"][0]["tie"]["delta"] == "50000.00"
    result = next(iter(s._account.results.values()))
    entry = result.document.review_log.entries[-1]
    assert (entry.before, entry.after) == ("1000.00", "51000.00")
    others = [c.edited_fields for c in result.document.claims[1:]]
    assert not any(others), "no other claim was touched"
    back = s.handle({"type": "undo_edit", **spot(before)})["view"]
    assert back == before
    assert len(result.document.review_log.entries) == 2, "taking it back is on the record too"
    refused(s.handle({"type": "undo_edit", **spot(before, "paid_total")}), "nothing to put back")


@pytest.mark.parametrize("field, value, short, shown", [
    ("date_of_loss", "2022-03-04", "date_of_loss", "2022-03-04"),
    ("claim_status", "closed_paid", "status", "CLOSED_PAID"),
    ("loss_description", "  Backed into   gate ", "description", "Backed into gate"),
    ("recovery_total", "-250", "recovery", "-250.00"),
])
def test_dates_status_and_description_can_be_corrected_and_put_back(
        account, field, value, short, shown):
    s, before = account
    after = s.handle({"type": "edit", **spot(before, field), "value": value})
    row = spot(before)["row_id"]
    assert next(c for c in after["view"]["claims"] if c["row_id"] == row)[short] == shown
    assert s.handle({"type": "undo_edit", **spot(before, field)})["view"]["claims"] == \
        before["claims"]


@pytest.mark.parametrize("field, value, says", [
    ("incurred_total", "abc", "Type an amount"), ("incurred_total", "", "Type an amount"),
    ("incurred_total", None, "Type an amount"), ("incurred_total", 18400, "Type an amount"),
    ("incurred_total", "1.2345", "Type an amount"), ("incurred_total", "-", "Type an amount"),
    ("incurred_total", "9" * 20, "Type an amount"),
    ("date_of_loss", "2022-02-31", "Type a date"), ("date_of_loss", "", "Type a date"),
    ("claim_status", "sort of open", "Choose one"),
    ("loss_description", " ", "description"),
    ("claim_number", "X-1", "can be corrected here"), ("claimant_name", "A", "can be corrected"),
    ("row_id", "p1r1", "can be corrected"),
])
def test_what_cannot_be_read_as_typed_is_refused_and_changes_nothing(account, field, value, says):
    s, before = account
    refused(s.handle({"type": "edit", "nonce": 7, **spot(before, field), "value": value}), says)
    assert s.handle({"type": "hello"})["view"] == before


def test_an_amount_that_could_be_two_amounts_is_asked_about():
    with pytest.raises(Refused, match="two ways"):
        typed_amount("18,400", None)
    assert typed_amount("18,400", "us") == Decimal("18400")
    assert typed_amount("18.400", "eu") == Decimal("18400")
    assert typed_amount("(1,200.50)", None) == Decimal("-1200.50")
    with pytest.raises(Refused, match="in USD"):
        typed_amount("€500.00", None, "USD")
    with pytest.raises(Refused, match="two ways"):
        typed_date("03/04/2025", None)
    assert typed_date("03/04/2025", "dmy") == date(2025, 4, 3)


def test_a_row_is_only_a_row_of_its_own_document():
    s, state = opened(("a.pdf", loss_run_pdf(rows=claim_rows(2), period=PERIOD)),
                      ("b.pdf", loss_run_pdf(rows=claim_rows(2, start=900), policy="GL-200",
                                             period=PERIOD)))
    view = state["view"]
    first, other = view["documents"][0]["id"], view["documents"][1]["id"]
    row = next(c["row_id"] for c in view["claims"] if c["document_id"] == other)
    assert row in {c["row_id"] for c in view["claims"] if c["document_id"] == first}
    after = s.handle({"type": "edit", "document_id": other, "row_id": row,
                      "field": "incurred_total", "value": "7.00"})["view"]
    changed = [c["document_id"] for c in after["claims"] if c["edits"]]
    assert changed == [other]
    refused(s.handle({"type": "edit", "document_id": other, "row_id": "p9r9",
                      "field": "incurred_total", "value": "7.00"}), "not in this document")
    refused(s.handle({"type": "edit", "document_id": "zz", "row_id": row,
                      "field": "incurred_total", "value": "7.00"}), "not in this submission")
    s.end()


def test_taking_back_a_correction_makes_an_unreadable_cell_unreadable_again():
    s, _ = opened(("run.pdf", loss_run_pdf(rows=claim_rows(4), period=PERIOD)))
    account = s._account
    result = next(iter(account.results.values()))
    # As the reader leaves a cell it could not read: no value, and the reason why.
    document = result.document.model_copy(deep=True)
    document.claims[1].incurred_total = None
    document.claims[1].field_issues["incurred_total"] = NullReason.UNPARSEABLE
    from core.pipeline import rerun_reconciliation

    result.document, result.reconciliation = document, rerun_reconciliation(document)
    account.view = before = account._build()
    rules = {f.rule_id for f in result.reconciliation.findings}
    assert "R-15" in rules
    here = {"document_id": document.document_id, "row_id": document.claims[1].row_id,
            "field": "incurred_total"}
    fixed = s.handle({"type": "edit", **here, "value": "1000.00"})["view"]
    assert fixed["documents"][0]["status"] == "clean"
    back = s.handle({"type": "undo_edit", **here})["view"]
    assert back["documents"][0]["status"] == before["documents"][0]["status"] == "needs_review"
    assert {f.rule_id for f in result.reconciliation.findings} == rules
    s.end()


def test_a_change_the_view_cannot_show_is_not_kept(account, monkeypatch, capsys):
    s, before = account
    monkeypatch.setattr("core.workspace.build_view",
                        lambda *a, **k: (_ for _ in ()).throw(KeyError("Jane Roe")))
    refused(s.handle({"type": "edit", **spot(before), "value": "5.00"}), "nothing was changed")
    refused(s.handle({"type": "settings", "as_of": "2026-01-01", "lookback_years": 3,
                      "max_age_days": 30}))
    monkeypatch.undo()
    assert "Roe" not in capsys.readouterr().err
    assert s._account._build() == before


# --------------------------------------------------------------------------
# Premiums, settings, set aside
# --------------------------------------------------------------------------


def test_a_premium_gives_a_ratio_and_blank_clears_it(account):
    s, view = account
    key = next(t["term_key"] for y in view["years"] for c in y["cells"].values()
               for t in c["terms"])
    priced = s.handle({"type": "premium", "term_key": key, "value": "40,000"})["view"]
    assert priced["account_total"]["premium_expired"] == "40000.00"
    assert priced["account_total"]["loss_ratio_expired"] == "10.0"
    refused(s.handle({"type": "premium", "term_key": key, "value": "lots"}), "48,500")
    refused(s.handle({"type": "premium", "term_key": key, "value": "-5"}), "negative")
    refused(s.handle({"type": "premium", "term_key": key, "value": 5}))
    refused(s.handle({"type": "premium", "term_key": "GL|x", "value": "5"}), "not in this history")
    assert s.handle({"type": "premium", "term_key": key, "value": " "})["view"] == view


def test_settings_recompute_and_refuse_nonsense(account):
    s, _ = account
    good = {"type": "settings", "as_of": "2023-02-01", "lookback_years": 2, "max_age_days": 60}
    view = s.handle(good)["view"]
    assert view["settings"] == {"as_of": "2023-02-01", "lookback_years": 2, "max_age_days": 60,
                                "large_loss": view["settings"]["large_loss"]}
    for bad in ({"as_of": "soon"}, {"as_of": "0023-01-01"}, {"lookback_years": 0},
                {"lookback_years": 99}, {"max_age_days": True}, {"max_age_days": "60"}):
        refused(s.handle({**good, **bad}))
    assert s.handle({"type": "hello"})["view"] == view


def test_half_a_character_in_a_name_or_a_typed_word_breaks_nothing(quiet_desk):
    s, state = opened(("cut \ud83d.pdf", loss_run_pdf(rows=claim_rows(3), period=PERIOD)))
    assert state["view"]["documents"][0]["filename"] == "cut \ufffd.pdf"
    where = spot(state["view"], "loss_description")
    answer = s.handle({"type": "edit", "nonce": "\udc00", **where, "value": "fell \ud83d here"})
    assert answer["view"]["claims"][0]["description"] == "fell \ufffd here"
    for event in ({"type": "export", "kind": "workbook"}, {"type": "export", "kind": "summary"},
                  {"type": "export", "kind": "request", "message": "cut \ud83d"}):
        assert s.handle(event)["download"]["b64"]
    json.dumps(s.handle({"type": "hello"}), ensure_ascii=False).encode("utf-8")
    s.end()


def test_only_a_file_that_was_not_read_can_be_set_aside():
    s, state = opened(("run.pdf", loss_run_pdf(rows=claim_rows(2), period=PERIOD)),
                      ("notes.docx", b"\x00\x01nothing"))
    run, notes = state["view"]["documents"]
    assert state["view"]["account"]["status"] == "incomplete"
    aside = {"type": "aside", "attachment_id": notes["attachment_id"], "aside": True}
    view = s.handle(aside)["view"]
    assert view["documents"][1]["set_aside"] and view["account"]["status"] != "incomplete"
    assert s.handle({**aside, "aside": False})["view"] == state["view"]
    refused(s.handle({**aside, "attachment_id": run["attachment_id"]}), "set aside")
    s.end()


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------


def test_evidence_marks_the_row_on_a_readable_page_and_keeps_it(account):
    s, view = account
    s._account.pages.clear()
    answer = s.handle({"type": "evidence", "nonce": 3, **spot(view)})
    proof = answer["evidence"]
    assert "view" not in answer
    assert proof["box"] and proof["cell_box"] and proof["printed_text"] == "1,000.00"
    picture = pymupdf.Pixmap(base64.b64decode(proof["image"].split(",")[1]))
    assert picture.width == pytest.approx(PAGE_WIDTH, abs=2)
    assert len(proof["image"]) < 1_000_000
    total = s.handle({"type": "evidence", "document_id": view["claims"][0]["document_id"],
                      "total_field": "incurred_total"})["evidence"]
    assert total["image"] is proof["image"], "drawn once"


def test_pages_are_drawn_ahead(account):
    s, _ = account
    assert len(s._account.pages) == 1


@pytest.mark.parametrize("ask", [{"page": 0}, {"page": 2}, {"page": "1"}, {"page": None}, {},
                                 {"row_id": "nope", "field": "incurred_total"},
                                 {"total_field": "../../etc"}])
def test_a_page_or_figure_that_is_not_there_is_refused(account, ask):
    s, view = account
    refused(s.handle({"type": "evidence", "document_id": view["documents"][0]["id"], **ask}))


def test_a_scan_is_sent_as_a_photograph_and_the_store_lets_old_pages_go(tmp_path):
    with pymupdf.open() as source:
        source.new_page(width=612, height=792).insert_text((72, 72), "A scanned page")
        scan = source[0].get_pixmap(dpi=100).tobytes("png")
    with pymupdf.open() as pdf:
        for _ in range(3):
            page = pdf.new_page(width=612, height=792)
            page.insert_image(page.rect, stream=scan)
        pdf.save(tmp_path / "scan.pdf")
    first = draw_page(tmp_path / "scan.pdf", 1)
    assert first.startswith("data:image/jpeg;base64,")
    assert draw_page(tmp_path / "scan.pdf", 4) is None and draw_page(tmp_path / "no.pdf", 1) is None
    store = PageStore(keep_bytes=len(first) * 2 + 10)
    for page in (1, 2, 1, 3):
        store.get("d", tmp_path / "scan.pdf", page)
    assert ("d", 1) in store and ("d", 3) in store and ("d", 2) not in store


# --------------------------------------------------------------------------
# Files out
# --------------------------------------------------------------------------


def saved(s: Session, **event) -> tuple[str, bytes]:
    answer = s.handle({"type": "export", "nonce": 9, **event})
    assert answer.get("download"), answer
    assert answer["download"]["nonce"] == 9
    return answer["download"]["name"], base64.b64decode(answer["download"]["b64"])


def test_every_export_is_a_file_that_opens(account):
    s, _ = account
    for kind in ("workbook", "acord"):
        name, data = saved(s, kind=kind)
        assert name.endswith(".xlsx") and load_workbook(io.BytesIO(data)).sheetnames
    name, data = saved(s, kind="summary", redact=True)
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        assert name.endswith(".pdf") and pdf.page_count >= 1
    name, data = saved(s, kind="request", exclude=[], message="Hi Dana,\n\nPlease.", subject="Runs")
    assert name.endswith(".txt") and data.decode() == "Subject: Runs\n\nHi Dana,\n\nPlease."
    refused(s.handle({"type": "export", "kind": "../x"}))
    refused(s.handle({"type": "export", "kind": "request", "exclude": "all"}))


# --------------------------------------------------------------------------
# Two pages, one desk
# --------------------------------------------------------------------------


def test_a_page_showing_a_closed_account_is_told_and_given_what_is_open(account):
    s, view = account
    here = s.handle({"type": "hello"})["account"]
    late = {"type": "edit", **spot(view), "value": "5.00"}
    wrong = s.handle({**late, "account": "another"})
    assert "no longer open" in wrong["error"]["message"] and wrong["view"] == view
    assert s.handle({"type": "files", "files": []})["screen"] == "account"
    assert s.handle({"type": "close", "account": here})["screen"] == "intake"
    after = s.handle({**late, "account": here})
    assert after["screen"] == "intake" and "no longer open" in after["error"]["message"]
    assert s.handle({"type": "close", "account": here})["error"] is None


def test_changes_from_many_threads_all_land(account):
    s, view = account
    answers = []

    def change(at: int) -> None:
        answers.append(s.handle({"type": "edit", **spot(view, at=at), "value": f"{at + 1}.00"}))

    threads = [threading.Thread(target=change, args=(at,)) for at in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not any(a.get("error") for a in answers)
    last = s.handle({"type": "hello"})["view"]
    assert [c["incurred"] for c in last["claims"]] == ["1.00", "2.00", "3.00", "4.00"]


@pytest.mark.parametrize("event", [None, [], "x", {}, {"type": 3}, {"type": "nonsense"},
                                   {"type": "__init__"}, {"type": "edit"}, {"type": "export"}])
def test_nonsense_is_answered_and_never_raised(account, event):
    s, _ = account
    answer = s.handle(event)
    assert answer["error"]["message"]
    json.dumps(answer)


# --------------------------------------------------------------------------
# The sample
# --------------------------------------------------------------------------


def test_the_sample_opens_with_its_label_note_and_premiums(quiet_desk):
    pytest.importorskip("demo.account_sample")
    s = Session()
    s.handle({"type": "sample"})
    s.settle()
    state = s.handle({"type": "hello"})
    view = state["view"]
    assert view["account_label"] == "sample" and "ynthetic" in view["sample_note"]
    assert view["account"]["name"] and view["account"]["source"] == "email"
    assert any(t["premium"] for y in view["years"] for c in y["cells"].values()
               for t in c["terms"])
    [off] = [i for i in view["attention"] if i["kind"] == "mismatch"]
    assert off["claim_row_id"] and off["delta"] == "50000.00"
    s.handle({"type": "close"})
    s.prepare()
    door = s.handle({"type": "hello"})
    assert door["screen"] == "intake" and door["sample"]["files"]
    s.handle({"type": "sample"})
    s.settle()
    again = s.handle({"type": "hello"})["view"]
    assert again["metrics"] == view["metrics"], "opened again, it starts from what was read"
    assert s.end() is True
    assert not list(quiet_desk.glob("losslift-*")), "the sample's own files are gone too"
