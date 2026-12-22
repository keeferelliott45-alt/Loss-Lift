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
- `ui/workspace/` — HTML/CSS/JS rendered through one Streamlit component. No
  business logic: it draws the view and sends events.

## The view

```jsonc
{
  "account":  {"name", "established", "status": "ready|needs_review|incomplete", "status_label",
               "sender", "subject", "received", "source": "email|files"},
  "settings": {"as_of", "lookback_years", "max_age_days", "large_loss"},
  "metrics":  {"claims", "open", "paid", "reserve", "recovery", "incurred", "incurred_note",
               "premium", "loss_ratio", "loss_ratio_note", "years_complete", "years_required"},
  "lines":    ["GL", "AUTO", "WC"],
  "documents":[{"id", "attachment_id", "position", "filename", "outcome": "accepted|rejected|duplicate|failed",
                "reason", "set_aside", "status": "clean|needs_review|mapping|not_read",
                "carrier", "line", "policy", "terms": [["2024-01-01","2025-01-01"]], "valued_at", "age_days", "current",
                "method": "digital|vision|mixed|sheet", "pages", "runs", "claims",
                "tie": {"field", "printed", "extracted", "delta", "ties", "page"} , "blocking"}],
  "years":    [{"key": "2024", "label": "2024–25", "start", "end",
                "cells": {"GL": {"state": "current|stale|review|missing|not_expected", "term_key", "carrier", "policy",
                                 "start", "end", "valued_at", "age_days", "claims", "open", "paid", "reserve", "recovery", "incurred",
                                 "premium", "loss_ratio", "note", "document_ids": []}},
                "claims", "open", "paid", "reserve", "recovery", "incurred", "largest",
                "premium", "loss_ratio", "note"}],
  "attention":[{"id", "kind": "mismatch|finding|missing|stale|dropped|development|attachment|identity",
                "level": "blocking|ask|watch", "title", "detail",
                "document_id", "claim_row_id", "field", "expected", "actual", "delta", "page", "rule", "request_id"}],
  "claims":   [{"row_id", "document_id", "run_id", "number", "line", "carrier", "policy", "year",
                "date_of_loss", "date_reported", "status", "description", "claimant",
                "paid", "reserve", "recovery", "incurred", "valued_at",
                "history": [{"valued_at", "incurred", "document_id"}], "development",
                "page", "method": "digital|vision|manual", "trusted", "note", "dropped",
                "edits": {"incurred_total": {"from", "to"}}}],
  "requests": [{"id", "kind": "missing|stale|dropped|unread", "carrier", "line", "policy", "term", "text"}],
  "request_message": "plain text for the broker"
}
```

Loss-ratio values are percentages as strings with one decimal (`"42.7"`).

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
| `export` | `kind: workbook\|summary\|acord\|request, redact` | answered in `download` |
| `open_document` | `document_id` | the document's own mapping/review screens |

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
- **Premium** is typed by a person (`manual`), never read or inferred. Loss
  ratio = incurred ÷ premium for terms that have both; the account ratio covers
  only those terms and says how many. No premium, no ratio.
- **Trust**: a cell drawn from a run that is not CLEAN is `review` whatever else
  is true, and its ratio says so.
- `as_of` defaults to the day the email was sent, else today.
