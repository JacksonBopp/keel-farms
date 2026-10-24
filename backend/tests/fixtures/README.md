# Test fixtures

**Synthetic data only.** Real column names, made-up values. Never copy a
row, name, address, code, or amount from a sponsor file into this folder.
`*.csv` is ignored everywhere else in the repo; only this folder's CSVs
can be committed (see the negation in the root `.gitignore`).

## `mobisoft_surveys_synthetic.csv`

Shaped like Mobisoft's "Sales Surveys" export, with one example of every
quirk the real export has. Line numbers count the header as line 1.

| Line | What it shows | Reader result |
|---|---|---|
| 2 | A visit with an order | row, invoice 9001 |
| 3 | The same invoice on a second survey in the same visit | row (key `5002:9001`) |
| 4 | `InvoiceDocNum` 0 — visited, no order; `Type` "On Site" | row, no invoice, amount 0 |
| 5–6 | One survey (`DocNum` 5004) carrying two invoices; two incentive tags; `Type` "None" | two rows |
| 7 | The header repeated mid-file | skipped, reported |
| 8 | A phone call (`Type` "Call") | row, `contact_type` "call" |
| 9 | An amount (here shaped like a date) on a row with no invoice — a safety check | error |
| 10 | Ragged row with an impossible date (month 13) | error |
| 11 | Ragged row (trailing cells missing) that is otherwise fine | row |
| 12 | Exact duplicate of line 2 | error |
| 13 | An invoice number with no amount | error |
| 14 | A customer name with an unescaped comma ("Synthetic Spirits, Inc.") that pushes every later cell one column right | row, name rejoined, reported as realigned |

The importer turns the 8 usable rows (7 surveys) into **5 visits** — one per
account per day, so lines 2–3 are one visit and line 5–6's two invoices one
visit at the larger amount — and **1 call** (line 8).

Tests build an `.xlsx` from the same rows at run time, converting numbers
the way Excel does (so `03022026` becomes `3022026` and `0101` becomes
`101`).
