# LossLift

Reads the loss runs a broker sends, checks every claim against the total the carrier printed, and lays the account's loss history out by policy year.

A loss run is a carrier's list of a customer's past claims. Someone at a broker or an MGA usually re-keys it by hand, and one misread figure moves the loss ratio an underwriter prices from. In the sample below, one wrong digit turns 52.6% into 111.5%.

**The value is not extraction. It is reconciliation.** Anyone can paste a PDF into an LLM; nobody trusts the output. LossLift ties every extracted number back to the totals printed on the document and flags every mismatch.

## Status

Working, and not in use by anyone yet. About 3,600 tests pass.

It has been run on six real carrier documents. The claim counts match the count
on each document, but only after the reader was fixed using those same six
files, every one still comes back **Needs review**, and nobody has yet scored
the money on them against a hand-checked key. See
[What has been measured](#what-has-been-measured) and
[Before this ships](#before-this-ships).

## See the account screen

Python 3.11 or newer. From the repository folder:

```bash
pip install -r demo/requirements.txt
python -m ui --sample
```

It opens in your browser and runs only on your computer. The sample is a
made-up submission: one broker's email with seven files, built as real PDFs and
read by the real reader when you open it. One page is a scan; its reading is
replayed from a saved answer with one figure changed on purpose, so there is
something to catch.

On Windows, `demo/start.ps1` does the same from any folder.

What it does with your own `.eml` or PDFs, and what it doesn't, is in
[docs/account-workspace.md](docs/account-workspace.md).

## The document screens

These open one document at a time: mapping unknown columns, every check, and
the spreadsheet export. Python 3.11 or newer.

```bash
git clone https://github.com/keeferelliott45-alt/Loss-Lift.git
cd Loss-Lift
pip install -r requirements.txt
streamlit run app.py
```

That opens the app at http://localhost:8501.

No API key is needed for digital PDFs, which is most loss runs. A Gemini key
is used only for two things: mapping column headers the built-in vocabulary
does not recognise, and reading scanned pages. Copy `.env.example` to `.env`
to configure it.

## Try it

A fresh clone has no PDFs to open — fixture documents are generated rather
than committed, so no loss run ever lands in this repository. Make yourself a
set of realistic ones:

```bash
python -m tests.golden.generate --pdf-dir samples
```

That writes a set of synthetic loss runs to `samples/` (git-ignored). Drag any
of them onto the upload screen. Each one is built to exercise something
different:

| File | What it shows |
|---|---|
| `us_basic.pdf` | The ordinary case. Should come back green. |
| `arithmetic_error.pdf` | One row's incurred is overstated by 10,000. R-01 catches it, the badge goes amber, and editing the cell turns it green. |
| `eu_format.pdf` | `1.234,56` and `dd/mm/yyyy`. Same claims as `us_basic`, same answers. |
| `mainframe_trailing_minus.pdf` | `3,500.00-` negatives and `-0-` zeros. |
| `accounting_negatives.pdf` | `(1,234.56)` negatives, and a claim where subrogation recovered more than was paid. |
| `wc_medical.pdf` | Workers comp, fourteen columns including medical. |
| `multipage_repeat_header.pdf` | Three pages with the header repeated on each. |
| `nulls_not_zeros.pdf` | `N/A`, a blank cell and a true `-0-` in the same column. They must not come back the same. |
| `unknown_format.pdf` | Headers the vocabulary cannot place, so the mapping screen appears. Map them once and re-upload: it maps itself. |
| `ruled_table.pdf` | A ruled grid, which takes the other extraction path. |
| `scanned.pdf` | No text layer. Needs a Gemini key, or it reports the pages it skipped. |
| `qa_travelers_clean.pdf` | Currency-prefixed amounts, footer count written `Claims: 2`. |
| `qa_mainframe_credit.pdf` | Recoveries printed as credits (`250.00-`) next to `-0-` zeros. |
| `qa_european_credit.pdf` | EUR amounts and `dd.mm.yyyy` dates under a US-formatted header. |
| `qa_dirty_errors.pdf` | Three genuine defects at once: R-01, R-08 and R-09. |

A quick tour: upload `arithmetic_error.pdf`, look at the amber badge and the
exception underneath it, change that row's total incurred from `41400.00` to
`31400.00`, and watch the badge turn green as the checks re-run. Then export
and open the Exceptions and Source Info sheets.

**Saved emails.** A broker's email saved as `.eml` can be uploaded too: every
attachment is listed with what happened to it, the loss-run PDFs are read, and
the submission is summarised as one account with evidence back to each page.
`python scripts/demo_submission.py` walks a synthetic one through the whole
workflow. Details, limits and privacy boundaries: `docs/submission-workspace.md`.

## How it works

Seven stages, each a separate module, each testable without Streamlit.

| Stage | Module | What it does |
|---|---|---|
| 0 Ingest | `core/ingest.py` | Hash, validate, stage to temp storage |
| 1 Classify | `core/classify.py` | Per page: digital or scanned (<50 extractable chars) |
| 2a Digital | `core/extract_digital.py` | pdfplumber tables, then word-position clustering |
| 2b Vision | `core/extract_vision.py` | Scanned pages only, 300 DPI, confidence capped at 0.85 |
| 3 Map | `core/profiles.py` | Column labels → canonical fields; saved per carrier |
| 4 Normalise | `core/normalize.py` | Numbers, dates, status vocabulary |
| 5 Reconcile | `core/reconcile.py` | The rules, R-01 to R-29 |
| 6 Review | `app.py` + `core/pipeline.py` | Editable table, checks re-run on every edit |
| 7 Export | `core/export.py` | Claims, Exceptions, Source Info |

Above the documents sits the account: `core/loss_history.py` merges them by
policy year and line, `core/workspace.py` turns that into what the screen
shows, and `ui/` serves it on your own machine.

### Three decisions worth knowing about

**Numbers are never read by an LLM on a digital PDF.** `1,234.56` and
`1.234,56` are the same amount written two ways, and getting that wrong is
how a loss ratio silently moves. The parser derives the document's convention
from its own numbers, and where a token is genuinely ambiguous — `1.234` with
no evidence either way — it returns null with `AMBIGUOUS_SEPARATOR` and asks a
human, rather than guessing.

**A null is never a zero.** `0.00` and "no data" are different facts. Every
unparseable field carries a reason code, and the golden-file harness counts
nulls-silently-read-as-zero as a separate, must-be-zero metric.

**Conventions are inferred, never assumed.** Three document-level questions
have no universal answer: are numbers written `1,234.56` or `1.234,56`, is
`03/04` March or April, and does the recovery column hold the amount recovered
or a credit? Each is settled from the document's own evidence — the numbers,
the dates, and whether the rows' arithmetic works — and each is reported as
proven or assumed. Taking the absolute value of every recovery would make the
credit case pass too, and would also erase a genuine recovery reversal and
quietly repair a document that is actually wrong.

**Column mappings are learned per carrier.** The fingerprint hashes the
carrier name, the column labels, and which header-block labels the template
prints — never their values. A second document from the same carrier
therefore matches even though the insured, policy number and valuation date
all differ, and costs zero LLM calls.

## Reconciliation

Twenty-nine rules (`core/reconcile.py`). The ones that matter most check the
extraction against something the *carrier* printed rather than something this
app computed. R-04 and R-05 are the plainest of them:

- **R-04** every money column sums to the printed footer total
- **R-05** the row count equals the printed claim count

A document with no `ERROR` finding shows a green **Reconciled** badge; anything
else is amber **Needs review**. Warnings never block an export.

What this cannot catch: two misreads that cancel out, a wrong description or
date, and anything on a carrier's report that prints no total. The account
screen says when a run printed no total to check against.

## What has been measured

```bash
python -m tests.golden.report
```

```
ALL                          100.00% (238/238) 100.00% (348/348)   64/64

nulls silently read as zero: 0
money threshold (99.5%): PASS
```

Thirteen digital fixtures, including four that reproduce carrier layouts which
produced false findings in QA.

**Read this number with care.** It is measured against synthetic fixtures this
repository generates, and 100% here does not predict 100% on a real carrier's
PDF.

Two harder looks:

- **Six real carrier documents** (`benchmark/results.csv`). On the first run two
  of them gave no claims at all and one gave 162 rows where the carrier printed
  28 claims. After fixes made on those same files, all six give the right
  number of claims, and all six still need review. Money was never scored.
- **80 synthetic loss runs written by someone else, with answer keys**, read
  once with nothing tuned. 14 are scans and were not read. On the other 66 it
  found 277 of 606 claims: three of the five layouts in full, two not at all,
  which it reported as needing a mapping. Every amount and date it read on those
  277 matched the key, apart from the sign on four recoveries. None of the 66 came back clean, so this says nothing yet
  about how often a clean badge would be wrong.

## Testing

```bash
pytest                              # about 3,600 tests
python -m tests.golden.report       # accuracy table
```

Fixture PDFs are generated at test time and never committed — `.gitignore`
excludes `*.pdf` and the spec forbids shipping loss-run documents. The expected
CSVs under `tests/golden/expected/` are committed so a reviewer can read what
the pipeline is supposed to produce. Regenerate them deliberately:

```bash
python -m tests.golden.generate --write-expected
```

## Data handling

Loss runs contain claimant names and injury descriptions — personal data, and
this app is a processor.

- Uploads are held in a temp directory and deleted on request after export.
- `data/profiles/` stores **format structure only**. An explicit whitelist
  refuses to write anything else, and raises rather than dropping it quietly,
  so a leak fails the write instead of hiding.
- Claims are never persisted; they live in the Streamlit session.
- The export has a redaction toggle that drops claimant names and loss
  descriptions.
- Test fixtures are synthetic. No real customer document is in this repo.

## Before this ships

The spec's own section 15 is the binding constraint, and it is not met yet:

1. **Get 10 real loss runs, with the money scored.** Six have been read and
   their claims counted. None has been scored cell by cell.
2. **Run the discovery calls.** Eight to twelve conversations asking only
   "walk me through how you handle loss runs today". If fewer than four
   describe it as a real recurring pain, the build does not start.

Kill criteria: no pilot commitments by week 6, or fewer than three paying
customers by week 10.

## Stack

Python 3.11+ · plain JavaScript (account screen) · Streamlit (document screens) · pdfplumber · PyMuPDF · Pydantic v2 · openpyxl ·
Gemini (column mapping and scanned pages only). Free tiers throughout.

## Spec

`CLAUDE.md` is the source of truth for the data model, the pipeline and the
reconciliation rules.
