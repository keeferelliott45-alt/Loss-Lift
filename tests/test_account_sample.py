"""The sample account, read back by the ordinary reader, says what it was designed to say."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from openpyxl import load_workbook

from core.history_export import SHEETS, application_to_bytes, history_to_bytes, summary_pdf
from core.review import canonical_status
from core.schema import DocumentStatus, SourceMethod
from core.workspace import evidence_payload
from demo import account_sample as demo
from tests.workspace_fixtures import INSURED, MISREAD

ROOT = Path(__file__).resolve().parent.parent
CLEAN, REVIEW = DocumentStatus.CLEAN, DocumentStatus.NEEDS_REVIEW


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return demo.build_sample(tmp_path_factory.mktemp("sample"))


@pytest.fixture(scope="module")
def read(sample):
    with demo.read_sample(sample) as reading:
        yield reading


@pytest.fixture
def corrected(sample):
    with demo.read_sample(sample) as reading:
        reading.correct()
        yield reading


def files(view):
    return {entry["filename"]: entry for entry in view["documents"]}


def test_the_real_account_is_the_designed_one_figure_for_figure(read):
    assert demo.differences(demo.story(read.view()), demo.story(demo.expected_view())) == []


def test_only_the_auto_run_needs_review_and_only_for_the_planted_amount(read):
    statuses = {r.document.source_filename: canonical_status(r.reconciliation)
                for r in read.results.values()}
    assert statuses == {demo.WC: CLEAN, demo.AUTO: REVIEW, demo.GL_OLD: CLEAN,
                        demo.GL_NOW: CLEAN, demo.GL_PRIOR: CLEAN}
    auto = read.named(demo.AUTO)
    assert not auto.warnings
    blocking = [f for f in auto.reconciliation.findings if f.severity.value == "ERROR"]
    assert {(f.rule_id, f.claim_number, f.delta) for f in blocking} == {
        ("R-04", None, Decimal("50000.00")), ("R-01", MISREAD, Decimal("50000.00"))}
    tie = files(read.view())[demo.AUTO]["tie"]
    assert (tie["printed"], tie["extracted"], tie["delta"]) == (
        "134832.15", "184832.15", "50000.00")


def test_the_scanned_page_has_no_text_and_its_paid_amount_is_read_right(sample, read):
    auto = read.named(demo.AUTO)
    page = sample.planted["page"]
    assert auto.document.scanned_pages == [page] and auto.document.processed_pages == [1, 2, 3, 4]
    with pymupdf.open(sample.email_path.parent / "attachments" / demo.AUTO) as pdf:
        assert [bool(sheet.get_text().strip()) for sheet in pdf] == [True, True, False, True]
    claim = next(c for c in auto.document.claims if c.claim_number == MISREAD)
    assert claim.source_method is SourceMethod.VISION and claim.source_page == page
    assert claim.raw_cells["paid_total"] == sample.planted["printed"] == "18,400.00"
    assert claim.raw_cells["incurred_total"] == sample.planted["read"] == "68,400.00"


def test_correcting_the_one_cell_makes_the_auto_run_clean(corrected):
    auto = corrected.named(demo.AUTO)
    assert canonical_status(auto.reconciliation) is CLEAN
    claim = next(c for c in auto.document.claims if c.claim_number == MISREAD)
    assert claim.edited_fields == ["incurred_total"]
    assert claim.incurred_total == Decimal("18400.00")
    assert demo.differences(demo.story(corrected.view()),
                            demo.story(demo.expected_view(corrected=True))) == []


def test_the_story_an_underwriter_is_told(read):
    view = read.view()
    cells = {(year["key"], line): cell for year in view["years"]
             for line, cell in year["cells"].items()}
    assert view["account"]["name"] == INSURED
    assert {r.document.named_insured for r in read.results.values()} == {INSURED}
    assert [cells[str(y), "WC"]["state"] for y in range(2022, 2027)] == ["current"] * 5
    assert [cells[str(y), "AUTO"]["state"] for y in range(2022, 2027)] == ["review"] * 5
    assert [cells[str(y), "GL"]["state"] for y in range(2022, 2027)] == [
        "stale", "missing", "stale", "current", "current"]
    assert {cells[y, "GL"]["age_days"] for y in ("2022", "2024")} == {167}
    assert cells["2025", "GL"]["dropped_incurred"] == "12500.00"
    grown = next(ref["movement"] for ref in view["large_claims"] if ref["movement"])
    assert (grown["from"], grown["to"]) == ("45000.00", "128500.00")
    outcomes = {name: entry["outcome"] for name, entry in files(view).items()}
    assert outcomes[demo.WC_COPY] == "duplicate" and outcomes[demo.SCHEDULE] == "rejected"


def test_the_carriers_own_columns_come_through(read):
    view = read.view()
    assert {name: d["recovery_column"] for name, d in files(view).items() if d["basis"]} == {
        demo.WC: "Recovery", demo.AUTO: "Recovery", demo.GL_OLD: "RECOV",
        demo.GL_NOW: "Recoveries", demo.GL_PRIOR: "Recoveries"}
    assert files(view)[demo.WC]["basis"]["alae"] == "paid expense included"
    item = view["attention"][0]
    assert item["proof"].endswith("= 18,400.00. We read 68,400.00.")


def test_a_term_is_printed_as_one_line_on_both_gl_reports(sample):
    for name, words in ((demo.GL_NOW, "01/01/2025 to 01/01/2026"),
                        (demo.GL_OLD, "01/01/2022 TO 01/01/2023")):
        with pymupdf.open(sample.email_path.parent / "attachments" / name) as pdf:
            printed = pdf[0].get_text("words")
        first, to, last = next(
            three for three in zip(printed, printed[1:], printed[2:])
            if " ".join(word[4] for word in three) == words)
        assert first[1] == last[1]
        assert last[0] - to[2] < 8, name  # points: a space or so, not a column's gap


def test_every_digital_claim_is_marked_on_its_page_and_no_scanned_one_is(read):
    assert demo.marked(read) == {demo.WC: (19, 19, 19), demo.AUTO: (15, 12, 12),
                                 demo.GL_OLD: (6, 6, 6),
                                 demo.GL_NOW: (7, 7, 7), demo.GL_PRIOR: (5, 5, 5)}
    for key, result in read.results.items():
        for column in ("paid_total", "incurred_total"):
            total = evidence_payload(result, read.staged[key], total_field=column)
            assert total["box"] and total["cell_box"], (result.document.source_filename, column)


@pytest.mark.parametrize("fixed", [False, True])
def test_the_files_can_be_made_from_the_real_results(sample, fixed):
    with demo.read_sample(sample) as reading:
        if fixed:
            reading.correct()
        view = reading.view()
        workbook = load_workbook(io.BytesIO(history_to_bytes(view, reading.results)))
        assert tuple(workbook.sheetnames) == SHEETS
        assert load_workbook(io.BytesIO(application_to_bytes(view, reading.results))).sheetnames
        with pymupdf.open("pdf", summary_pdf(view, reading.results)) as pdf:
            assert len(pdf) == 1
            text = pdf[0].get_text()
        assert INSURED in text and ("504,361" if fixed else "554,361") in text
        assert "more in the workbook" not in text  # nothing was left off the page


def test_the_page_prints_no_placeholder_and_no_second_insured(sample):
    for path in (sample.email_path.parent / "attachments").glob("*.pdf"):
        with pymupdf.open(path) as pdf:
            text = "\n".join(page.get_text() for page in pdf)
            assert pdf[0].rect.width == 792 and pdf[0].rect.height == 612
        assert INSURED in text and "withheld" not in text.lower() and "example" not in text.lower()


def test_what_the_intake_screen_shows_is_what_was_sent(sample, read):
    names = [entry["name"] for entry in sample.preview["files"]]
    assert names == [a.display_filename for a in read.submission.attachments]
    assert read.submission.subject == sample.preview["subject"]
    assert read.submission.email_date.date().isoformat() == sample.preview["received"]
    script = (ROOT / "ui" / "workspace" / "workspace.js").read_text(encoding="utf-8")
    listed = script[script.index("const SAMPLE = {"):script.index("export function mountIntake")]
    assert re.findall(r"\['([^']+)'", listed) == names and sample.preview["subject"] in listed


def test_a_rebuild_is_the_same_bytes_and_needs_no_model(sample, tmp_path, monkeypatch):
    monkeypatch.setenv("LOSSLIFT_GEMINI_MODEL", "another-model")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    demo.build_sample(tmp_path)
    again = demo.build_sample(tmp_path)  # over an earlier build
    first = {p.relative_to(sample.email_path.parent): p.read_bytes()
             for p in sample.email_path.parent.rglob("*") if p.is_file()}
    assert first == {p.relative_to(tmp_path): p.read_bytes()
                     for p in tmp_path.rglob("*") if p.is_file()}
    pages = demo.sample_extractor(again)(tmp_path / "attachments" / demo.AUTO, [3])
    assert len(pages) == 1 and not pages.failures


def test_the_check_command_fails_when_the_account_is_not_as_designed(tmp_path, capsys, monkeypatch):
    assert demo.main(["--out", str(tmp_path), "--check"]) == 0
    said = capsys.readouterr().out
    assert "Everything reads as designed." in said and "50,000.00" in said
    right = json.loads(demo.scanned_answer())
    monkeypatch.setattr(demo, "scanned_answer", lambda: json.dumps(right).replace(
        "68,400.00", "18,400.00"))
    assert demo.main(["--out", str(tmp_path), "--check"]) == 1
    assert "MISMATCH" in capsys.readouterr().out


def test_it_runs_as_a_command(tmp_path):
    done = subprocess.run([sys.executable, "-m", "demo.account_sample", "--out", str(tmp_path)],
                          cwd=ROOT, capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert done.returncode == 0, done.stderr
    assert list(tmp_path.glob("*.eml"))
