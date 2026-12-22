"""One account on the desk: what the screen asks for, and what it is told.

No HTTP here. ``Session.handle(event)`` takes one event of
``docs/account-workspace.md`` and returns the answer as a JSON-ready dict:

    {"screen": "intake" | "reading" | "account", "account": id or null,
     "view"?, "evidence"?, "download"?, "error"?, "busy"?, "sample_available"?, "sample"?}

There is one session per process and one lock around it, so two tabs take turns
and always see the same account. Reading happens in a thread of its own; the
page asks ``progress`` until it is over.

A change either happens whole or not at all: if the view cannot be built after
one, what was there before is put back. Nothing about a claim is ever logged.
"""

from __future__ import annotations

import base64
import binascii
import sys
import threading
import traceback
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from core.plain_text import whole_text
from ui.pages import PageStore
from ui.reading import (
    MAX_FILES, Dropped, Progress, Reading, Refused, SampleMaker, Stopped, read_files,
    sample_available)

ROOT = Path(__file__).resolve().parent.parent
MAX_LOOKBACK, MAX_AGE = 15, 999
#: Pages drawn ahead once an account is open, so the first click is as quick as the second.
DRAW_AHEAD = 40
FAILED = "Something went wrong on our side, and nothing was changed. Try that again."
GONE = "That submission is no longer open here. This is what is open now."
DOCUMENT_SCREENS = (
    "The full review of one document is done in the document screens. Start them with "
    "“streamlit run app.py” and add {name} there.")
MATCH_COLUMNS = (
    "Columns are matched in the document screens. Start them with “streamlit run app.py”, add "
    "{name} there and match its columns once, then open the submission here again.")

EDIT_MONEY = frozenset({
    "paid_indemnity", "paid_medical", "paid_expense", "paid_total", "reserve_indemnity",
    "reserve_medical", "reserve_expense", "reserve_total", "recovery_total", "incurred_total"})
EDIT_DATES = frozenset({"date_of_loss", "date_reported"})
EDITABLE = EDIT_MONEY | EDIT_DATES | {"claim_status", "loss_description"}
_FIELD_NAMES = {"claim_status": "status", "loss_description": "description"}
_LARGEST = Decimal("1000000000000")


def report(error: BaseException) -> None:
    """Say on the console where something broke, and nothing about what it was working on.

    An exception's own message can quote a claim, so only its type and the
    line of our code it came from are written.
    """
    where = "?"
    for frame in traceback.extract_tb(error.__traceback__):
        path = Path(frame.filename)
        if path.is_relative_to(ROOT):
            where = f"{path.relative_to(ROOT).as_posix()}:{frame.lineno}"
    print(f"LossLift: {type(error).__name__} at {where}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# What a person typed
# --------------------------------------------------------------------------


def _name(field: str) -> str:
    return _FIELD_NAMES.get(field, field.replace("_", " "))


def typed_amount(value: Any, locale: str | None, currency: str | None = None) -> Decimal:
    """A typed amount under the reader's own rules. What could be two amounts is refused."""
    from core.normalize import parse_money
    from core.schema import NullReason

    text = value.strip() if isinstance(value, str) else ""
    parsed = parse_money(text, locale)
    if parsed.reason is NullReason.AMBIGUOUS_SEPARATOR:
        raise Refused(f"{text[:40]} could be read two ways. Type it with its cents, "
                      "like 18,400.00.")
    if parsed.value is None or parsed.value.as_tuple().exponent < -2 \
            or abs(parsed.value) >= _LARGEST:
        raise Refused("Type an amount, like 18,400.00.")
    if parsed.currency and currency and parsed.currency != currency and "$" not in text:
        raise Refused(f"This run is in {currency}. Type the amount as the carrier prints it.")
    return parsed.value


def typed_date(value: Any, order: str | None) -> date:
    from core.normalize import parse_date
    from core.schema import NullReason

    parsed = parse_date(value if isinstance(value, str) else "", order)
    if parsed.reason is NullReason.AMBIGUOUS_DATE_ORDER:
        raise Refused("That date could be read two ways. Type it year first, like 2025-03-04.")
    if parsed.value is None:
        raise Refused("Type a date, like 2025-03-04.")
    return parsed.value


def _whole_event(value: Any) -> Any:
    """An event with no half characters in its text: they could be neither kept nor saved."""
    if isinstance(value, str):
        return whole_text(value)
    if isinstance(value, list):
        return [_whole_event(item) for item in value]
    if isinstance(value, dict):
        return {key: _whole_event(item) for key, item in value.items()}
    return value


def _typed(document: Any, field: str, value: Any) -> Any:
    from core.schema import ClaimStatus

    if field in EDIT_MONEY:
        return typed_amount(value, document.locale_hint if document.locale_confident else None,
                            document.currency)
    if field in EDIT_DATES:
        return typed_date(value, document.date_order if document.date_order_confident else None)
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if field == "claim_status":
        known = {status.value.upper(): status.value for status in ClaimStatus}
        if text.upper() not in known:
            raise Refused("Choose one of the statuses in the list.")
        return known[text.upper()]
    if not text or len(text) > 2000:
        raise Refused("Type a description of up to 2,000 characters.")
    return text


def _whole(value: Any, low: int, high: int, says: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise Refused(says)
    return value


# --------------------------------------------------------------------------
# The account
# --------------------------------------------------------------------------


class Account:
    """An open submission: its results, its staged files, and what was typed about it."""

    def __init__(self, reading: Reading) -> None:
        from core.workspace import default_request

        self.id = uuid4().hex
        self.reading = reading
        self.request = default_request(reading.submission)
        self.premiums: dict[str, Decimal] = dict(reading.premiums)
        self.pages = PageStore()
        self.view = self._build()

    @property
    def results(self) -> dict[str, Any]:
        return self.reading.results

    def _build(self) -> dict[str, Any]:
        from core.workspace import build_view

        reading = self.reading
        view = build_view(reading.submission, reading.results, request=self.request,
                          premiums=self.premiums, account_label=reading.label,
                          sample_note=reading.note)
        view["account"]["source"] = reading.source
        return view

    @contextmanager
    def change(self):
        """A change and the view it gives, both or neither."""
        kept = (self.request, dict(self.premiums),
                [(r, r.document, r.reconciliation) for r in self.results.values()],
                [(a, a.set_aside) for a in self.reading.submission.attachments])
        try:
            yield
            self.view = self._build()
        except BaseException:
            self.request, self.premiums = kept[0], kept[1]
            for result, document, reconciliation in kept[2]:
                result.document, result.reconciliation = document, reconciliation
            for attachment, aside in kept[3]:
                attachment.set_aside = aside
            raise

    # -- lookups

    def result(self, document_id: Any) -> Any:
        result = self.results.get(document_id) if isinstance(document_id, str) else None
        if result is None:
            raise Refused("That document is not in this submission.")
        return result

    def claim(self, document_id: Any, row_id: Any) -> tuple[Any, Any]:
        result = self.result(document_id)
        claim = next((c for c in result.document.claims if c.row_id == row_id), None)
        if claim is None:
            raise Refused("That claim is not in this document.")
        return result, claim

    # -- changes

    def _put(self, result: Any, claim: Any, field: str, value: Any) -> None:
        """One cell through ``edit_claims``: every rule runs again and the log says so.

        Only this cell is handed over beside each row's identity, so nothing
        else on the document can change on the way through.
        """
        from core.pipeline import ROW_ID_COLUMN, edit_claims, to_records

        records = to_records(result.document, ["claim_number"])
        next(r for r in records if r[ROW_ID_COLUMN] == claim.row_id)[field] = value
        try:
            edit_claims(result, records)
        except ValueError as error:
            report(error)  # its text can quote the claim
            raise Refused(f"That {_name(field)} was not accepted, and nothing was "
                          "changed.") from None

    def edit(self, event: Mapping[str, Any]) -> None:
        field = event.get("field")
        if field not in EDITABLE:
            raise Refused("Only amounts, dates, the status and the description can be corrected "
                          "here.")
        result, claim = self.claim(event.get("document_id"), event.get("row_id"))
        value = _typed(result.document, field, event.get("value"))
        with self.change():
            self._put(result, claim, field, value)

    def undo_edit(self, event: Mapping[str, Any]) -> None:
        field = event.get("field")
        result, claim = self.claim(event.get("document_id"), event.get("row_id"))
        if field not in EDITABLE or field not in claim.original_values:
            raise Refused("That figure was not changed, so there is nothing to put back.")
        read: Any = claim.original_values[field]
        try:
            if read in ("", None):
                read = None
            elif field in EDIT_MONEY:
                read = Decimal(read)
            elif field in EDIT_DATES:
                read = date.fromisoformat(read)
        except (InvalidOperation, ValueError):
            raise Refused("What was read there is not recorded, so it cannot be put "
                          "back.") from None
        with self.change():
            self._put(result, claim, field, read)
            self._reopen(result, claim.row_id, field)

    @staticmethod
    def _reopen(result: Any, row_id: str, field: str) -> None:
        """A cell that could not be read is unreadable again, and not merely empty.

        Correcting it cleared the reason. Without it back, taking the
        correction away would leave a run cleaner than it was read.
        """
        from core.pipeline import _config_for, rerun_reconciliation
        from core.review import summarise_review

        document = result.document
        claim = next(c for c in document.claims if c.row_id == row_id)
        reason = claim.original_issues.get(field)
        if reason is None or claim.field_issues.get(field) == reason:
            return
        document = document.model_copy(deep=True)
        claim = next(c for c in document.claims if c.row_id == row_id)
        claim.field_issues[field] = reason
        reconciliation = rerun_reconciliation(document, _config_for(result.profile))
        if document.review_log.entries:
            document.review_log.entries[-1].status_after = summarise_review(
                reconciliation.findings, document.review_log).headline()
        result.document, result.reconciliation = document, reconciliation

    def premium(self, event: Mapping[str, Any]) -> None:
        from core.workspace import parse_premium

        key, value = event.get("term_key"), event.get("value")
        known = {term["term_key"] for year in self.view["years"]
                 for cell in year["cells"].values() for term in cell["terms"]}
        if not isinstance(key, str) or key not in known:
            raise Refused("That policy term is not in this history any more.")
        if value is not None and not isinstance(value, str):
            raise Refused("Enter the premium as an amount, such as 48,500.")
        try:
            amount = parse_premium(value)
        except ValueError as error:
            raise Refused(str(error)) from None  # a fixed sentence
        if amount is not None and (amount.as_tuple().exponent < -2 or amount >= _LARGEST):
            raise Refused("Enter the premium as an amount, such as 48,500.")
        with self.change():
            if amount is None:
                self.premiums.pop(key, None)
            else:
                self.premiums[key] = amount

    def settings(self, event: Mapping[str, Any]) -> None:
        try:
            as_of = date.fromisoformat(str(event.get("as_of")))
        except ValueError:
            as_of = None
        if as_of is None or not 1990 <= as_of.year <= 2100:
            raise Refused("Type the as-of date as a day, like 2026-12-14.")
        years = _whole(event.get("lookback_years"), 1, MAX_LOOKBACK,
                       f"Go back between 1 and {MAX_LOOKBACK} years.")
        days = _whole(event.get("max_age_days"), 1, MAX_AGE,
                      f"Set the age limit between 1 and {MAX_AGE} days.")
        with self.change():
            self.request = replace(self.request, as_of=as_of, lookback_years=years,
                                   max_age_days=days)

    def aside(self, event: Mapping[str, Any]) -> None:
        with self.change():
            if not self.reading.submission.set_attachment_aside(
                    str(event.get("attachment_id")), event.get("aside") is not False):
                raise Refused("Only a file that was not read can be set aside.")

    # -- answers

    def evidence(self, event: Mapping[str, Any]) -> dict[str, Any]:
        from core.schema import CANONICAL_FIELDS
        from core.workspace import evidence_payload

        document_id = event.get("document_id")
        result = self.result(document_id)
        row_id, field = event.get("row_id"), event.get("field")
        total, page = event.get("total_field"), event.get("page")
        if any(name is not None and name not in CANONICAL_FIELDS for name in (field, total)):
            raise Refused("There is no such figure on a loss run.")
        if row_id is not None and total is None:
            self.claim(document_id, row_id)
        elif total is None:
            _whole(page, 1, max(result.document.page_count, 1),
                   "That page is not in this document.")
        staged = self.reading.staged.get(document_id)
        sheet = staged is not None and staged.kind != "pdf"
        answer = evidence_payload(
            result, None if staged is None or sheet else staged.path, row_id=row_id, field=field,
            total_field=total, page=page,
            draw=lambda path, number: self.pages.get(document_id, path, number))
        if sheet:
            answer["note"] = self._on_sheet(result, row_id, answer["page"])
        return answer

    @staticmethod
    def _on_sheet(result: Any, row_id: Any, page: int | None) -> str:
        claim = next((c for c in result.document.claims if c.row_id == row_id), None)
        where = f" It was read from sheet {page}" if page else ""
        if where and claim is not None and claim.source_row is not None:
            where += f", row {claim.source_row + 1}"
        return "This is a spreadsheet, so there is no page to show." + (where and where + ".")

    def export(self, event: Mapping[str, Any]) -> dict[str, Any]:
        from core import history_export as files

        kind, redact = event.get("kind"), event.get("redact") is True
        view, results = self.view, self.results
        if kind == "workbook":
            data, mime = files.history_to_bytes(view, results, redact=redact), files.XLSX_MIME
        elif kind == "acord":
            data, mime = files.application_to_bytes(view, results, redact=redact), files.XLSX_MIME
        elif kind == "summary":
            data, mime = files.summary_pdf(view, results, redact=redact), "application/pdf"
        elif kind == "request":
            exclude, message = event.get("exclude") or [], event.get("message")
            subject = event.get("subject")
            if not isinstance(exclude, list) or not all(isinstance(i, str) for i in exclude) \
                    or not all(t is None or isinstance(t, str) for t in (message, subject)):
                raise Refused("That message could not be saved.")
            text = files.request_text(view, results, redact=redact, exclude=exclude,
                                      message=message, subject=subject)
            data, mime = text.encode("utf-8"), "text/plain; charset=utf-8"
        else:
            raise Refused("There is no such file to export.")
        return {"nonce": event.get("nonce"), "name": files.export_name(kind, view), "mime": mime,
                "b64": base64.b64encode(data).decode("ascii")}

    def open_document(self, event: Mapping[str, Any]) -> dict[str, Any]:
        """Not done here: always answers with where it is done."""
        result = self.result(event.get("document_id"))
        says = MATCH_COLUMNS if result.needs_mapping else DOCUMENT_SCREENS
        raise Refused(says.format(name=result.document.source_filename))

    def close(self) -> list[Any]:
        """Forget the account and delete its staged files. Gives back any that would not go."""
        self.pages.clear()
        staged, self.reading.staged = list(self.reading.staged.values()), {}
        return _discard(staged)


# --------------------------------------------------------------------------
# The session
# --------------------------------------------------------------------------


class Session:
    """What is on the desk: nothing, files being read, or one account."""

    def __init__(self, *, reader: Callable[..., Reading] = read_files,
                 has_sample: Callable[[], bool] = sample_available,
                 draw_ahead: int = DRAW_AHEAD) -> None:
        self._lock = threading.RLock()
        #: Held by whoever has the PDF library before an account is open: it is
        #: used by one thread at a time. An open account's pages go under the lock.
        self._pdf = threading.Lock()
        self._reader, self._sampler = reader, SampleMaker()
        self._sample_available = has_sample()
        self._sample: dict[str, Any] | None = None
        self._draw_ahead = draw_ahead
        self._account: Account | None = None
        self._progress: Progress | None = None
        self._worker: threading.Thread | None = None
        self._error: str | None = None
        #: Staged copies that would not be deleted, kept until they are.
        self._left: list[Any] = []
        self._ended = False

    # -- events

    def handle(self, event: Any) -> dict[str, Any]:
        """One event in, one answer out. Never raises."""
        nonce = None
        with self._lock:
            try:
                event = _whole_event(event)
                nonce = event.get("nonce") if isinstance(event, dict) else None
                answer = self._answer(event)
            except Refused as refused:
                answer = {"error": {"nonce": nonce, "message": str(refused)}}
            except Exception as error:  # noqa: BLE001 - said plainly, never fatal
                report(error)
                answer = {"error": {"nonce": nonce, "message": FAILED}}
            if self.screen == "intake":
                answer.setdefault("busy", None)  # a refused start leaves nothing being read
            return {"screen": self.screen, "account": self._account and self._account.id, **answer}

    @property
    def screen(self) -> str:
        return ("account" if self._account else "reading" if self._progress else "intake")

    def _state(self, error: str | None = None) -> dict[str, Any]:
        """Everything a page needs to draw what is on the desk from nothing."""
        state: dict[str, Any] = {}
        if self._account:
            state["view"] = self._account.view
        elif self._progress:
            state["busy"] = self._progress.view()
        else:
            state.update(busy=None, sample_available=self._sample_available)
            error = error or self._error
        if not self._account and self._sample:
            state["sample"] = self._sample
        # With no nonce: it is about the desk, not an answer to one event.
        state["error"] = {"nonce": None, "message": error} if error else None
        return state

    def _answer(self, event: Any) -> dict[str, Any]:
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise Refused("That request was not understood.")
        kind = event["type"]
        if kind in ("hello", "progress"):
            return self._state()
        if kind in ("files", "sample"):
            if self._account:
                return self._state("Another submission is already open. Close it with the "
                                   "LossLift name at the top, then open this one.")
            if self._progress:
                return self._state()
            self._start(event)
            return self._state()
        account = self._account
        if account is None or event.get("account", account.id) != account.id:
            if kind == "close" and account is None and not self._progress:
                return self._state()
            return self._state(GONE)
        if kind in ("edit", "undo_edit", "premium", "settings", "aside"):
            getattr(account, kind)(event)
            return {"view": account.view}
        if kind == "evidence":
            return {"evidence": account.evidence(event)}
        if kind == "export":
            return {"download": account.export(event)}
        if kind == "open_document":
            return account.open_document(event)
        if kind == "close":
            self._account = None
            self._error = None
            return self._state(self._clear(account.close()))
        raise Refused("That request was not understood.")

    def _clear(self, more: list[Any] = ()) -> str | None:
        """Delete what is left on disk, trying again whatever would not go before."""
        self._left = _discard([*self._left, *more])
        if not self._left:
            return None
        one = len(self._left) == 1
        return (f"{len(self._left)} temporary cop{'y' if one else 'ies'} of the files could not be "
                f"deleted yet. LossLift tries again when it is closed.")

    # -- reading

    def prepare(self) -> None:
        """Draw the sample ahead of being asked, unless there is already work to do."""
        with self._pdf:
            with self._lock:
                if not self._sample_available or self.screen != "intake" or self._ended:
                    return
            preview = self._sampler.prepare()
            with self._lock:
                self._sample = preview

    def _start(self, event: Mapping[str, Any]) -> None:
        self._error = None
        if event["type"] == "sample":
            if not self._sample_available:
                raise Refused("The sample is not part of this copy of LossLift.")
            files = None
            progress = Progress()
        else:
            files = _dropped(event.get("files"))
            progress = Progress([item.name for item in files])
        before = self._worker
        self._progress = progress
        self._worker = threading.Thread(target=self._read, args=(files, progress, before),
                                        name="losslift-reader", daemon=True)
        self._worker.start()

    def _read(self, files: list[Dropped] | None, progress: Progress,
              before: threading.Thread | None) -> None:
        if before is not None:
            before.join()
        account = says = None
        try:
            with self._pdf:
                if files is None:
                    reading = self._sampler.read(progress)
                    self._sample = self._sampler.prepare()  # already drawn: only its preview
                else:
                    reading = self._reader(files, progress)
                progress.check()
                account = Account(reading)
        except Stopped:
            pass
        except Refused as refused:
            says = str(refused)
        except Exception as error:  # noqa: BLE001 - said plainly, never fatal
            report(error)
            says = "These files could not be read. Nothing was kept. Try them one at a time."
        with self._lock:
            if self._ended and account is not None:
                self._clear(account.close())
                account = None
            elif account is None:
                stuck = self._clear(progress.staged)
                says = " ".join(filter(None, (says, stuck))) or None
            self._account, self._error, self._progress = account, says, None
        if account is not None:
            self._draw(account)

    def _draw(self, account: Account) -> None:
        """Draw the pages before they are asked for, letting any click go first."""
        worst = {item["document_id"] for item in account.view["attention"]
                 if item["kind"] == "mismatch"}
        wanted = [(key, staged.path, page)
                  for key, staged in sorted(account.reading.staged.items(),
                                            key=lambda entry: entry[0] not in worst)
                  if staged.kind == "pdf" for page in range(1, (staged.page_count or 0) + 1)]
        for key, path, page in wanted[:self._draw_ahead]:
            with self._lock:
                if self._account is not account or account.pages.full:
                    return
                account.pages.get(key, path, page)
            threading.Event().wait(0.002)  # a lock is not fair: leave room for a click

    def settle(self, timeout: float = 60) -> None:
        """Wait for the reading, and the drawing after it, to be over."""
        worker = self._worker
        if worker is not None:
            worker.join(timeout)

    def end(self, timeout: float = 15) -> bool:
        """Stop reading and delete every staged file. True when all of them are gone."""
        with self._lock:
            self._ended = True
            if self._progress:
                self._progress.stopped = True
            account, self._account = self._account, None
            self._clear(account.close() if account is not None else [])
        self.settle(timeout)
        if self._pdf.acquire(timeout=timeout):
            self._sampler.discard()
            self._pdf.release()
        with self._lock:
            self._clear()  # what the reader left, and once more what would not go
            return not self._left and not (self._worker and self._worker.is_alive())


def _discard(staged: Sequence[Any]) -> list[Any]:
    """Delete staged copies, once each, and give back the ones still there."""
    if not staged:
        return []
    from core.ingest import discard

    return [item for item in {id(item): item for item in staged}.values()
            if not discard(item).gone]


def _dropped(files: Any) -> list[Dropped]:
    """The files of a ``files`` event, within the limits an email's attachments have."""
    from core.eml_intake import DEFAULT_LIMITS

    if not isinstance(files, list) or not files:
        raise Refused("No files arrived. Choose them again.")
    if len(files) > MAX_FILES:
        raise Refused(f"That is more than {MAX_FILES} files. Open fewer at once.")
    found = []
    for item in files:
        name, text = (item.get("name"), item.get("b64")) if isinstance(item, dict) else (None, None)
        if not isinstance(name, str) or not isinstance(text, str):
            raise Refused("Those files did not arrive whole. Choose them again.")
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            raise Refused("Those files did not arrive whole. Choose them again.") from None
        found.append(Dropped(name[:300], data))
    total = sum(len(item.data) for item in found)
    if total > DEFAULT_LIMITS.max_total_attachment_bytes:
        limit = DEFAULT_LIMITS.max_total_attachment_bytes // (1024 * 1024)
        raise Refused(f"Those files are more than {limit} MB together. Open fewer at once.")
    return found
