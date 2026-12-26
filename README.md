# gstr2b-match

[![CI](https://github.com/Dineshsoni02/gstr2b-match/actions/workflows/ci.yml/badge.svg)](https://github.com/Dineshsoni02/gstr2b-match/actions/workflows/ci.yml)

A local web app for accountants in India who file GST returns for small businesses.

A business can claim the GST on a purchase only if the supplier reported the invoice, so that it is in GSTR-2B, the monthly statement from the tax portal ([section 16(2)(aa)](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/acts/2017_CGST_act/active/chapter5/section16_v1.00.html), [rule 36(4)](https://taxinformation.cbic.gov.in/content/html/tax_repository/gst/rules/cgst_rules/active/chapter5/rule36_v1.00.html)). So every month, each purchase in the books has to be found there, often with VLOOKUP. The two sides rarely agree: `INV/26-27/0045` was booked as `45`, tax was rounded, an invoice was booked twice, a supplier filed late.

This program matches what is certain, asks about the rest, and gives a reason for every pair. It runs on your own computer and sends nothing anywhere.

![Pairs to confirm, each with its reason, and the tax in every group](docs/to-confirm.png)

## Try it

You need Python 3.12 or newer.

```sh
git clone https://github.com/Dineshsoni02/gstr2b-match.git
cd gstr2b-match
python3 -m venv .venv
.venv/bin/pip install -c requirements.lock .
.venv/bin/gstr2b-match
```

On Windows, write `py` instead of `python3`, and `.venv\Scripts\` instead of `.venv/bin/`. Open http://127.0.0.1:8400 and choose **Try it with made-up data**.

For your own files you need the purchase register as CSV or Excel, and GSTR-2B from the portal as JSON or Excel. The program guesses which column of the register is which, and you check that once per client.

## What you get

- Five groups, each with its tax: to confirm, with a difference (tax, date or GSTIN), only in the books, only in GSTR-2B, matched.
- Your answers stay when the portal has a [newer GSTR-2B](https://tutorial.gst.gov.in/userguide/returns/FAQ_IMS_Dashboard.htm) for the month. Purchases that are missing in it are compared again in the next months, until section 16(4) ends the credit.
- A [message for each supplier](docs/ask-suppliers.png) that asks for the missing invoices, and an Excel file with everything.
- One SQLite file in the folder `data`. Deleting a client removes all of its data from it.

## How the matching works

1. **Clean up.** A number is split into prefix, financial year and running number. The check digit of a GSTIN shows a typing mistake. Two rows with the same number are one invoice if GSTR-2B has their sum, and a double booking if it has the amount of one row.
2. **Find plausible pairs.** Only entries that share a number, nearly a number, or an amount are compared. For 10,000 invoices that is about 58,000 pairs instead of 90 million.
3. **Give points** for an equal number, amount or date: the more it helps to tell an invoice from others of the same supplier, the more points (log2 of two frequencies, after Fellegi and Sunter).
4. **Choose all pairs together**, so that every row and every document is used at most once and the sum of the points is as high as possible. This is the assignment problem, solved with shortest augmenting paths. The solver also tells what would be lost without a pair. If that is little, something else fits nearly as well.
5. **Decide by rule.** Points never make a pair certain. For that, the number has to agree, the amounts or the date as well, and nothing else may fit nearly as well. If the GSTIN differs, all three have to agree. The rest are questions.

## Results

All test data is synthetic. A generator writes registers with labelled mistakes: [kinds that accountants and software makers describe, and a few of my own](evaluation/kinds.py). How often they happen in real books is unknown, here about 55% of the rows get one or two. Real files will be harder.

The rules were tuned on other registers. The final test has 40 new ones with 500 invoices each, and seven more kinds of mistakes that were set aside before the tuning. I ran it for the first time when the rules were finished, and have not changed them since.

| | Found automatically | Right pair offered as a question | Not found | Wrong automatic matches |
|---|---:|---:|---:|---:|
| Same GSTIN and number, like VLOOKUP | 69.0% | | 31.0% | 264 of 12,473 |
| The same after a simple clean-up | 72.7% | | 27.3% | 300 of 13,165 |
| gstr2b-match | 87.2% | 12.2% | 0.5% | 2 of 15,438 |

The shares refer to the 17,693 rows whose invoice is also in GSTR-2B. Most wrong matches of the look-up (232 of 264) are double bookings, for which it would claim the credit twice. A register with 500 invoices leaves about 59 rows to answer for.

In both wrong matches, a typing mistake produced the number of another invoice with the same amount, and that invoice was mistyped as well: 32 was booked as 23, and 23 as 233. Of the seven kinds without tuning, three are mostly found, three are mostly asked, and one row for two invoices is not solved ([all kinds](evaluation/results.txt)).

Matching 10,266 rows with 9,366 documents took 1.2 to 3.5 seconds on a laptop (Ryzen 5 5600H), depending on what else was running.

```sh
.venv/bin/python -m evaluation.run final
.venv/bin/python -m evaluation.run speed
```

## Limits

- Nobody uses it yet, and it has never seen a real file from the portal. The formats come from GSTN's [offline tool](https://tutorial.gst.gov.in/offlineutilities/returns/Matching_Offline_Tool.zip) and its [manual](https://tutorial.gst.gov.in/downloads/matchingtool.pdf). An Excel file from the portal may look different, and the quarterly GSTR-2B is untested.
- Imports, input service distributors and e-commerce operators are counted, but not compared. Rows of the register without an invoice number are only listed.
- You cannot join two entries by hand. Correct the register and upload it again.
- Every answer matches the whole month again, which takes seconds with 10,000 invoices.
- There is no password. Only programs on the same computer can open the pages.
- It does not file returns or log in to the portal, and it has no user accounts. It is not tax advice: an invoice in GSTR-2B can still be without credit for other reasons.

## Similar tools

- GSTN's [Matching Offline Tool](https://tutorial.gst.gov.in/downloads/matchingtool.pdf), free, for Windows. The register has to be in its own template. It compares seven facts and lets one of them differ.
- [India Compliance](https://docs.indiacompliance.app/docs/purchase-reconciliation/reconciling_purchase), open source, for purchases in ERPNext.
- [ClearTax](https://docs.cleartax.in/product-help-and-support/clear-finance-cloud/gst-compliance/gstr-2b-vs-pr-recon) and [TallyPrime](https://tallysolutions.com/gst/gstr-2b-reconciliation-mismatches-how-to-fix/), commercial.

This one takes a register from any program, explains each pair, and measures how often it is wrong.

## Development

```sh
.venv/bin/pip install -c requirements.lock -e ".[dev]"
.venv/bin/playwright install chromium   # not needed if you have Chrome
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/mypy
```

Start reading in [`matching/engine.py`](src/gstr2b_match/matching/engine.py). The MIT licence covers everything except `htmx-2.0.11.min.js` (0BSD).
