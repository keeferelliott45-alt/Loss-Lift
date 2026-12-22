"""Dropped files to one account: staged, read and accounted for, one by one.

The steps are the ones the document screens use (``core.eml_intake`` for an
email, ``core.ingest.stage_and_run`` for a loose file). This module only puts
several files into one submission and says, file by file, how far it has got.

Every staged copy is written down in ``Progress.staged`` before it is read, and
all of them are discarded if reading stops for any reason.
"""

from __future__ import annotations

import importlib
import importlib.util
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.plain_text import whole_text

MAX_FILES = 25
MAPPING_REASON = (
    "Its columns are not ones LossLift knows, and it does not guess. Match them once in the "
    "document screens (streamlit run app.py), then open the file here again."
)
_WAITING, _READING = "Waiting", "Reading"


class Refused(ValueError):
    """Something the person can put right. The message is shown to them as it is."""


class Stopped(BaseException):
    """Reading was called off. Not an ``Exception``: no reader may swallow it."""


@dataclass(frozen=True)
class Dropped:
    """One file as the screen handed it over."""

    name: str
    data: bytes


class Progress:
    """How far the reading has got, for a page that asks while it goes on.

    Written by the reading thread and read by others: rows are replaced whole,
    never changed in place.
    """

    def __init__(self, names: Sequence[str] = ()) -> None:
        self._rows: list[tuple[str, str]] = [(name, _WAITING) for name in names]
        self._at: dict[str, int] = {}
        self.stopped = False
        self.staged: list[Any] = []

    def list(self, rows: Sequence[tuple[str, str, str]]) -> None:
        """The files found, as (key, name, status)."""
        self._at = {key: index for index, (key, _, _) in enumerate(rows)}
        self._rows = [(name, status) for _, name, status in rows]

    def say(self, key: str, status: str) -> None:
        rows = list(self._rows)
        rows[self._at[key]] = (rows[self._at[key]][0], status)
        self._rows = rows

    def check(self) -> None:
        if self.stopped:
            raise Stopped

    def view(self) -> dict[str, Any]:
        rows = self._rows
        done = sum(1 for _, status in rows if status not in (_WAITING, _READING))
        count = f"{len(rows)} file{'' if len(rows) == 1 else 's'}"
        return {"message": f"Reading {count}" if rows else "Opening the submission",
                "done": done, "files": [{"name": name, "status": status} for name, status in rows]}


@dataclass
class Reading:
    """What was read: one submission, its results and its staged files."""

    submission: Any
    source: str  # "email" | "files"
    results: dict[str, Any] = field(default_factory=dict)
    staged: dict[str, Any] = field(default_factory=dict)
    premiums: dict[str, Decimal] = field(default_factory=dict)
    label: str | None = None
    note: str | None = None


def read_files(files: Sequence[Dropped], progress: Progress,
               run: Callable[[Any], Any] | None = None) -> Reading:
    """Everything dropped together, as one account. Raises ``Refused`` if none was read."""
    from core.ingest import discard

    try:
        return _read(files, progress, run or _run)
    except BaseException:
        for staged in progress.staged:
            discard(staged)
        raise


def _run(source: Any) -> Any:
    """The call a direct upload makes. Scans go to the vision reader only with a key."""
    from core.pipeline import run_pipeline
    from core.profiles import llm_enabled

    return run_pipeline(source, use_llm=llm_enabled())


def _read(files: Sequence[Dropped], progress: Progress, run: Callable[[Any], Any]) -> Reading:
    from core.eml_intake import (
        REASON_PROCESSING, EmlFatalError, ParsedEmail, PendingAttachment, parse_eml,
        process_attachments, safe_display_name, stage_attachments)
    from core.ingest import IngestError, sha256_bytes, stage_and_run
    from core.submission import Attachment, IntakeOutcome, ProcessingState, Submission, new_id

    emails, unread, loose = [], [], []
    for item in files:
        progress.check()
        if not item.name.lower().endswith(".eml"):
            loose.append(item)
            continue
        try:
            emails.append(parse_eml(item.data))
        except EmlFatalError as error:
            unread.append((item, str(error)))
        except Exception:  # noqa: BLE001 - parser text is never shown
            unread.append((item, "It could not be read as a saved email. Save it again from your "
                                 "mail program as .eml."))

    submission = _merged([email.submission for email in emails]) or Submission.new()
    pending = [item for email in emails for item in email.pending]

    def attach(item: Dropped, **facts: Any) -> Attachment:
        position = len(submission.attachments) + 1
        name, _ = safe_display_name(whole_text(item.name), position)
        attachment = Attachment(
            attachment_id=new_id("att"), position=position, display_filename=name,
            declared_mime="", size_bytes=len(item.data), sha256=sha256_bytes(item.data),
            **{"outcome": IntakeOutcome.ACCEPTED, **facts})
        submission.attachments.append(attachment)
        return attachment

    submission.sender, submission.subject = (
        text and whole_text(text) for text in (submission.sender, submission.subject))
    submission.attachments = [item.attachment for item in pending]
    for attachment in submission.attachments:
        attachment.display_filename = whole_text(attachment.display_filename)
    _renumber(submission, pending)
    for item, reason in unread:
        attach(item, outcome=IntakeOutcome.REJECTED, reason=reason)
    singles = [(item, attach(item, processing=ProcessingState.PENDING)) for item in loose]

    progress.list([(a.attachment_id, a.display_filename, _standing(a))
                   for a in submission.attachments])
    of_document: dict[str, str] = {}

    def reading(source: Any) -> Any:
        progress.check()
        key = of_document[source.document_id]
        progress.say(key, _READING)
        try:
            result = run(source)
        except Exception:
            progress.say(key, "Could not be read")
            raise
        progress.say(key, _outcome(result))
        return result

    # The email's own PDFs.
    parsed = ParsedEmail(submission=submission, pending=pending)
    waiting = stage_attachments(parsed)
    for item in waiting:
        progress.staged.append(item.staged)
        of_document[item.staged.document_id] = item.attachment.attachment_id
    for attachment in submission.attachments:
        if attachment.outcome is not IntakeOutcome.ACCEPTED:
            progress.say(attachment.attachment_id, _standing(attachment))
    done = process_attachments(waiting, reading, submission)

    # Files opened on their own.
    first = {a.sha256: a for a in submission.attachments
             if a.outcome is IntakeOutcome.ACCEPTED and a.processing is not ProcessingState.PENDING}
    for item, attachment in singles:
        progress.check()
        twin = first.get(attachment.sha256)
        if twin is not None:
            _copy_of(attachment, twin)
            progress.say(attachment.attachment_id, _standing(attachment))
            continue

        def keep(source: Any, key: str = attachment.attachment_id) -> Any:
            progress.staged.append(source)
            of_document[source.document_id] = key
            return reading(source)

        try:
            staged, result = stage_and_run(item.data, attachment.display_filename, keep)
        except IngestError as error:
            attachment.outcome = IntakeOutcome.REJECTED
            attachment.processing = ProcessingState.NOT_APPLICABLE
            attachment.reason = str(error)
            progress.say(attachment.attachment_id, _standing(attachment))
            continue
        except Exception:  # noqa: BLE001 - one bad file never stops the others
            attachment.processing = ProcessingState.FAILED
            attachment.processing_reason = REASON_PROCESSING
            progress.say(attachment.attachment_id, "Could not be read")
        else:
            attachment.processing = ProcessingState.PROCESSED
            attachment.document_id = result.document.document_id
            done[attachment.document_id] = (staged, result)
        first[attachment.sha256] = attachment

    progress.check()
    if not done:
        raise Refused(_nothing_read(submission))
    results = {key: result for key, (_, result) in done.items()}
    for attachment in submission.attachments:
        result = results.get(attachment.document_id)
        if result is not None and result.needs_mapping:
            attachment.processing_reason = MAPPING_REASON
    return Reading(submission=submission, source="email" if emails else "files", results=results,
                   staged={key: staged for key, (staged, _) in done.items()})


def _merged(found: Sequence[Any]) -> Any | None:
    """Several emails as one submission, under the newest one's sender and date."""
    if not found:
        return None
    lead = max(found, key=lambda s: s.email_date.timestamp() if s.email_date else 0.0)
    for other in found:
        if other is not lead:
            lead.inventory_complete = lead.inventory_complete and other.inventory_complete
            lead.intake_problems += [p for p in other.intake_problems
                                     if p not in lead.intake_problems]
    return lead


def _renumber(submission: Any, pending: Sequence[Any]) -> None:
    """Positions over all the emails, and one reading for a PDF sent in two of them."""
    from core.submission import IntakeOutcome

    first: dict[str, Any] = {}
    for position, item in enumerate(pending, start=1):
        attachment = item.attachment
        attachment.position = position
        if attachment.outcome not in (IntakeOutcome.ACCEPTED, IntakeOutcome.DUPLICATE):
            continue
        twin = first.setdefault(attachment.sha256, attachment)
        if twin is not attachment:
            item.data = None
            _copy_of(attachment, twin)


def _copy_of(attachment: Any, twin: Any) -> None:
    from core.eml_intake import REASON_DUPLICATE, REASON_DUPLICATE_OF_REFUSED
    from core.submission import IntakeOutcome, ProcessingState

    attachment.outcome = IntakeOutcome.DUPLICATE
    attachment.processing = ProcessingState.NOT_APPLICABLE
    attachment.duplicate_of = twin.attachment_id
    attachment.reason = (
        REASON_DUPLICATE_OF_REFUSED.format(position=twin.position, reason=twin.processing_reason)
        if twin.processing is ProcessingState.FAILED
        else REASON_DUPLICATE.format(position=twin.position))


def _standing(attachment: Any) -> str:
    """Where a file stands before it is read. Nothing here says what a file is not."""
    from core.eml_intake import REASON_NOT_PDF, REASON_UNSUPPORTED
    from core.submission import IntakeOutcome

    if attachment.outcome is IntakeOutcome.ACCEPTED:
        return _WAITING
    if attachment.outcome is IntakeOutcome.DUPLICATE:
        return "The same file again, read once"
    if attachment.reason in (REASON_UNSUPPORTED, REASON_NOT_PDF):
        return "Not a PDF, so not read"
    return "Not read"


def _outcome(result: Any) -> str:
    if result.needs_mapping:
        return "Its columns need matching"
    count = len(result.document.claims)
    return f"Read, {count} claim{'' if count == 1 else 's'}" if count else "Read, no claims found"


def _nothing_read(submission: Any) -> str:
    why = [f"{a.display_filename}: {a.reason or a.processing_reason}"
           for a in submission.attachments]
    if not why:
        return "That email has no attachments, so there is no loss run to read."
    more = f" And {len(why) - 4} more." if len(why) > 4 else ""
    return f"No loss run could be read. {' '.join(why[:4])}{more}"


# --------------------------------------------------------------------------
# The sample
# --------------------------------------------------------------------------

SAMPLE_MODULE = "demo.account_sample"


def sample_available() -> bool:
    try:
        return importlib.util.find_spec(SAMPLE_MODULE) is not None
    except (ImportError, ValueError):
        return False


class SampleMaker:
    """The synthetic submission, drawn once per run and read afresh each time it is opened.

    Drawing it takes longer than reading it, so the server does that part ahead.
    """

    def __init__(self) -> None:
        self._folder: tempfile.TemporaryDirectory | None = None
        self._made: Any = None

    def prepare(self) -> dict[str, Any]:
        """Draw the files if they are not drawn yet; say what the email looks like."""
        if self._made is None:
            maker = importlib.import_module(SAMPLE_MODULE)
            self._folder = tempfile.TemporaryDirectory(prefix="losslift-sample-",
                                                       ignore_cleanup_errors=True)
            sample = maker.build_sample(Path(self._folder.name))
            self._made = sample, maker.sample_extractor(sample)
        return dict(self._made[0].preview)

    def read(self, progress: Progress) -> Reading:
        """Through the same reader as any email. Its scanned page is answered from the
        sample's own recording: no key is needed and nothing leaves the computer."""
        from core.pipeline import run_pipeline

        self.prepare()
        progress.check()
        sample, extractor = self._made
        email = Path(sample.email_path)
        found = read_files([Dropped(email.name, email.read_bytes())], progress,
                           lambda source: run_pipeline(source, vision_extractor=extractor))
        found.premiums = dict(sample.premiums)
        found.label, found.note = "sample", sample.note
        return found

    def discard(self) -> None:
        if self._folder is not None:
            self._folder.cleanup()
        self._folder = self._made = None
