# Account workspace — contract

One screen for one insured: everything a broker sent, merged into the loss
history an underwriter asks for, with what is missing, stale or does not tie.
It sits after extraction and reconciliation. It never changes a claim, a
finding or a status (AGENTS rules 1, 4, 6): it reads them.

```
Submission + ExtractionResults ─ core/account.py ─ core/loss_history.py ─ core/workspace.py (JSON view)
                                                                        ├─ ui/workspace (the screen)
                                                                        └─ core/history_export.py (xlsx, one page, broker request)
```

- `core/loss_history.py` — the domain: policy years by line, currency of each
  run, missing terms, premium and loss ratio, the broker request list.
- `core/workspace.py` — `build_view(...)`: a JSON-ready dict for the screen.
  Money is a string with two decimals, dates are ISO, absent is `null`.
- `ui/workspace/` — HTML/CSS/JS. No business logic: it draws the view and sends
  events.
- `ui/session.py`, `ui/reading.py`, `ui/server.py` — one account per process and
  the local server behind it: `python -m ui [--sample] [--port N] [--no-browser]`.
  Standard library only, 127.0.0.1 only. `app.py` stays as it is, for single
  documents and for matching columns.

## The view

```jsonc
{
  "account_label": "sample" | null, "sample_note": "one line saying it is synthetic" | null,
  "account":  {"name", "established", "status": "ready|needs_review|incomplete", "status_label",
               "sender", "subject", "received", "source": "email|files"},
  "settings": {"as_of", "lookback_years", "max_age_days", "large_loss"},
  "metrics":  {"claims", "open", "paid", "reserve", "recovery", "recovery_note", "incurred", "incurred_note",
               "premium", "loss_ratio", "loss_ratio_note",   // premium and ratio: expired terms, as account_total
               "years_complete", "years_required"},
  "lines":    ["GL", "AUTO", "WC"],
  "documents":[{"id", "attachment_id", "position", "filename", "sha256",
                "outcome": "accepted|rejected|duplicate|failed",
                "reason", "set_aside", "status": "clean|needs_review|mapping|not_read",
                "carrier", "line", "policy", "terms": [["2024-01-01","2025-01-01"]], "valued_at", "age_days", "current",
                "method": "digital|vision|mixed|sheet", "pages", "runs", "claims",
                "tie": {"field", "printed", "extracted", "delta", "ties", "page"},
                "basis": {"alae": "included|separate|not stated", "deductible": "gross|net|not stated"},  // null if not read
                "blocking"}],
  "years":    [{"key": "2024|outside|unresolved", "label": "2024–25", "start", "end",
                "cells": {"GL": {"state": "current|stale|review|missing|not_expected", "term_key", "carrier", "policy",
                                 "start", "end", "valued_at", "age_days",
                                 "claims", "open", "paid", "reserve", "recovery", "recovery_note", "incurred",
                                 "premium", "loss_ratio",
                                 "in_force", "months",               // months: null with no valuation date or two terms
                                 "suspect", "corrected",             // bool; count of claims a person changed
                                 "dropped_count", "dropped_incurred",
                                 "note", "document_ids": [],
                                 "terms": [{ /* every field above but document_ids, for one term */ }]}},
                "claims", "open", "paid", "reserve", "recovery", "recovery_note", "incurred", "largest",
                "premium", "loss_ratio", "note"}],
  "line_totals":   {"GL": {"claims", "open", "incurred",
                           "premium_expired", "incurred_expired", "loss_ratio_expired", "note"}},
  "account_total": { /* the same fields, all lines */ },
  "large_claims":  [{"document_id", "row_id", "movement": {"from", "to", "delta", "since"} | null}],
  "attention":[{"id", "kind": "mismatch|finding|missing|stale|dropped|development|basis|attachment|identity",
                "level": "blocking|ask|watch", "title", "detail",
                "document_id", "attachment_id", "claim_row_id", "field", "expected", "actual", "delta", "page", "rule",
                "request_id",
                "findings": [{"document_id", "run_id", "rule", "severity", "blocks", "reviewed", "message",
                              "claim_number", "claim_row_id", "field", "expected", "actual", "delta", "page"}]}],
  "claims":   [{"row_id", "document_id", "run_id", "number", "line", "carrier", "policy",
                "year",   // a years[].key; null for a claim of another insured, listed and not counted
                "date_of_loss", "date_reported", "status", "description", "claimant",
                "paid", "reserve", "recovery", "incurred", "valued_at",
                "history": [{"valued_at", "incurred", "document_id"}], "development",
                "page", "method": "digital|vision|manual|sheet", "trusted", "note", "dropped",
                "edits": {"incurred_total": {"from", "to"}}}],   // only fields that differ from what was read
  "requests": [{"id", "kind": "missing|stale|dropped|basis|unread", "carrier", "line", "policy", "term", "text"}],
  "request_message": "plain text for the broker"
}
```

Loss-ratio values are percentages as strings with one decimal (`"42.7"`).

- A year can hold two terms of one line (a carrier change, a second policy). The
  cell then has `term_key: null` and each entry of `terms` takes its own premium.
- Two rows can follow the policy years: `outside` (its run states no term
  covering the date of loss, or it has none) and `unresolved` (the date falls in
  two stated terms). Their claims count in the line and account totals.
- An attention item merges everything one run raised; `findings` keeps each one.
- `account_label` and `sample_note` are passed to `build_view` by whoever loads
  the sample, and are null for a real account.

## Events (screen → Python)

`{"type": ..., "nonce": n}` with:

| type | fields | effect |
|---|---|---|
| `edit` | `document_id, row_id, field, value` | `pipeline.edit_claims`; every rule runs again |
| `undo_edit` | `document_id, row_id, field` | puts the read value back |
| `premium` | `term_key, value` | a typed premium for one term; blank clears it |
| `settings` | `as_of, lookback_years, max_age_days` | recompute |
| `aside` | `attachment_id, aside` | `Submission.set_attachment_aside` |
| `evidence` | `document_id, row_id, field` or `document_id, total_field` or `document_id, page` | answered in `evidence` |
| `export` | `kind: workbook\|summary\|acord\|request, redact` | answered in `download`; `acord` is the file called "Loss history for application" |
| | with `kind: request`: `exclude: [request ids]`, `message`, `subject` | leaves those requests out; `message` is the text as edited and replaces the list; `subject` is a line above it (`history_export.request_text`) |
| `open_document` | `document_id` | the document's own mapping/review screens |
| `files` | `files: [{name, b64}]` | intake: an email (.eml) or loss runs dropped or chosen |
| `sample` | | intake: loads the synthetic submission, with its label and note |
| `close` | | back to intake |

The host page (`ui/workspace/host.js`) adds two of its own: `hello` (what is on
the desk now) and `progress` (the same, asked while files are read). It also puts
`account`, the id of the account it is showing, on every event: a page left
showing one that was closed is told so and given what is open.

Every answer from the server has `screen` (`intake`, `reading` or `account`) and
`account`. A change is answered with the whole `view`; `evidence` and `export` are
not. While reading, `busy` is `{message, done, files: [{name, status}]}`. `edit`
takes amounts, dates of loss and report, the status and the description; an amount
or date that could be read two ways is refused with a sentence, never guessed.
`open_document` answers with where the document screens are.

Answers travel beside the view: `evidence: {document_id, row_id, field, page, pages, image (data URL),
box: [x0,y0,x1,y1] as fractions of the page or null, cell_box or null, note, printed_text, method}`,
`download: {nonce, name, mime, b64}`, and `error: {nonce, message}`.

## Domain rules

- **Policy year** = the calendar year a term starts in. Terms are only ever ones
  a run printed.
- **Lookback**: per line, the term in force at `as_of` (or the last expired one)
  and the ones before it, `lookback_years` in all. A line is expected in every
  year from the oldest required one. A year no run covers is `missing` — a
  question for the broker, not a claim that no cover existed.
- **Currency**: a run is `stale` when its valuation date is more than
  `max_age_days` before `as_of`. No valuation date is `review`, never current.
  Where a term has several valuations the latest one decides.
- **Premium** is typed by a person (`manual`), never read or inferred.
- **Loss ratio** = incurred ÷ premium, not developed, and both always cover the
  same terms. No premium or no known incurred, no ratio.
  - A cell has one only when every term in it has both. A year's
    (`years[].loss_ratio`) needs both for every term that starts in it; the
    screen and the files do not show it.
  - Totals use **expired** terms: ended on or before `as_of`, with a premium and a
    known incurred. `incurred_expired` and `premium_expired` are exactly those
    terms, and `note` names what is left out. `incurred`, `claims` and `open`
    beside them count every claim.
  - The term in force is never in a total ratio. Its cell has `in_force` and
    `months`: whole months from its start through the valuation date, at most the
    length of the term.
- **Suspect**: the cell counting the claim an open mismatch points at. When the
  difference cannot be put down to one claim, no cell is suspect.
- **Dropped**: a claim missing from the latest run is counted at its last value;
  `dropped_count` and `dropped_incurred` say how much of the cell that is.
- **Recovery** is null when a run prints none, and `recovery_note` says so. A
  printed zero is a zero.
- **Basis**: whether amounts include ALAE and are gross or net of the deductible
  is `not stated` unless every claim of the run says the same. It is one request
  for the account, naming the carriers that do not say, and a `watch` item: it
  does not hold a clean account back.
- **Stale** cells keep their figures. Old runs with claims still open are asked
  for first.
- **Trust**: a cell drawn from a run that is not CLEAN is `review` whatever else
  is true, and its ratio says so. Where the account's total is withheld (a second
  insured, another currency, a file awaiting its columns) every money figure in
  `line_totals` and `account_total` is null and `note` says why.
- **Files** follow the same rule: every ratio in the workbook and the one-page
  summary sits beside the incurred and premium it is worked from.
- `as_of` defaults to the day the email was sent, else today.
