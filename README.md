# flipkart-laptop-listing-analysis

Dependency-free Python 3 tool that cleans a **user-provided** CSV export of Flipkart laptop
listings and writes a brand-level summary.

* Standard library only: `argparse`, `csv`, `re`, `sqlite3`, `decimal`, `pathlib`, `unittest`.
* **No dataset is committed and no findings are claimed.** You supply the CSV.

## 1. Data source and provenance (read first)

| Item | Value |
| --- | --- |
| Data source | A Flipkart product listing export **provided by the user**, lawfully obtained by the user |
| Origin URL | https://www.flipkart.com/ - recorded as *origin / provenance only*; this is **not** a verified dataset, licence, or redistribution |
| Capture date | _placeholder - to be recorded by the user_ (date, plus which market/timezone the listing was captured in) |
| Permissions / terms | _placeholder - to be recorded by the user_ (how the export was obtained, which terms apply, what reuse is allowed) |
| Dataset in this repository | None - no CSV, sample rows, or extracts are committed |
| Findings | None claimed - no prices, discounts, or brand statistics are asserted anywhere here |
| Implementation | New implementation written for this repository, AI-assisted (not copied from an existing project) |

This program never fetches web pages. It reads only the file you pass to `--input`. There is
no scraping, crawling, captcha handling, or automated access to Flipkart or any other site.
Record the two placeholder rows above (capture date, permissions) before you share any output.

## 2. Input schema

Required header columns (case-insensitive, any order):

```
title,brand,price,original_price
```

Prices may contain the Indian Rupee symbol, the words `Rs.` / `INR`, thousands separators
(`1,29,990` or `129,990`), and up to two decimal places.

## 3. What the script does

1. Reads the file with `csv.DictReader` and validates the required columns.
2. Parses prices with `decimal.Decimal` (never `float`); unparseable, zero, or negative prices
   are rejected and counted.
3. Drops rows with a blank title or blank brand.
4. De-duplicates on a normalised `title + brand + price` key (case / whitespace / punctuation
   insensitive), keeping the first occurrence.
5. Computes a discount percentage **only** when the original price is valid and
   `original_price >= price`; otherwise the discount column stays empty.
6. Loads cleaned rows into an in-memory SQLite table and aggregates with SQL `GROUP BY`:

```sql
SELECT brand,
       COUNT(*)     AS listing_count,
       SUM(price_paise) AS total_price_paise,
       AVG(price_paise) AS avg_price_paise
FROM   listings
GROUP  BY brand
ORDER  BY listing_count DESC, brand ASC;
```

Prices are stored as integer paise so the SQL average stays exact.

## 4. Commands

```bash
# clean the CSV and write the two outputs into out/
python analysis.py --input path/to/your_listings.csv --output-dir out

# run the unit tests (synthetic rows only)
python analysis.py --self-test
```

Exit codes: `0` success, `2` unreadable input / schema problem, `3` no data rows, `4` cannot write output.

## 5. Outputs

`out/cleaned.csv`

```
source_row,title,brand,price,original_price,discount_pct,notes
```

`out/brand_summary.csv`

```
brand,listing_count,total_listed_price,avg_listed_price
```

Amounts are written as plain decimals rounded half-up to 2 places (no currency symbol).
A run summary (rows read, cleaned, duplicates dropped, rows rejected and why) is printed to
the terminal.

## 6. Testing status

`analysis.py` contains a `unittest` suite (`AnalysisTests`) that uses **explicitly synthetic,
made-up rows only** (titles such as `Synthetic Laptop A`, round prices like `1000.00`). Run it
with `python analysis.py --self-test`.

Status: the suite is committed with the code, but it **has not been executed in the
environment where this repository was created**, so no pass/fail result is claimed here. Run
it locally and record the output in your own notes.

## 7. Import into Power BI (no PBIX is provided or claimed)

1. Run the script to produce `out/cleaned.csv` and `out/brand_summary.csv`.
2. Power BI Desktop -> `Home` -> `Get data` -> `Text/CSV` -> `Connect`.
3. Select `cleaned.csv`, choose `Transform`, and set types: `title` / `brand` = Text,
   `price` / `original_price` / `discount_pct` = Decimal Number, `source_row` = Whole Number.
4. Load `brand_summary.csv` the same way for the pre-aggregated brand table, or build your own
   measure from `cleaned.csv` (for example `Avg listed price = AVERAGE(cleaned[price])`).
5. No `.pbix` file, template, report, or screenshot of a report is included in this repository.

## 8. Limitations

* Only the four documented columns are understood; any extra column in your export is ignored.
* `price` must be present and valid; `original_price` may be blank or unparseable (the row is
  kept, the discount stays empty).
* De-duplication is exact on the normalised key; near-duplicate listing titles are not merged.
* Brand text is used as-is - no manual brand-mapping table ships with the code, so inconsistent
  brand spellings in your export stay separate groups.
* Prices and availability change over time; any result describes only the export you captured.
* The capture date and the permissions/terms for your export are the user's responsibility.
* No dataset, no results, and no conclusions are published with this repository.

## 9. Privacy

Do not commit personal data or credentials. Keep your CSV outside the repository (or in an
ignored folder), and publish only aggregate output you are permitted to share.
