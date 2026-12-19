#!/usr/bin/env python3
"""Clean a user-provided Flipkart laptop listing CSV and summarise it by brand.

Standard library only. The input CSV must be supplied by the user. This program
does not download, scrape, crawl, or otherwise automate access to any website,
and no dataset is shipped with this repository.

Expected header columns (case-insensitive, any order):
    title,brand,price,original_price

Usage:
    python analysis.py --input listings.csv --output-dir out
    python analysis.py --self-test
"""

from __future__ import annotations

import argparse
import csv
import re
import sqlite3
import sys
import unittest
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

REQUIRED_COLUMNS = ("title", "brand", "price", "original_price")
CLEANED_COLUMNS = (
    "source_row",
    "title",
    "brand",
    "price",
    "original_price",
    "discount_pct",
    "notes",
)
SUMMARY_COLUMNS = ("brand", "listing_count", "total_listed_price", "avg_listed_price")

CURRENCY_PATTERN = re.compile(r"(?:rs\.?|inr|\u20b9|[$\u20ac\u00a3])", re.IGNORECASE)
SEPARATOR_PATTERN = re.compile(r"[,\s_]")
NUMBER_PATTERN = re.compile(r"^\d+(?:\.\d{1,2})?$")
CENTS = Decimal("0.01")
ONE = Decimal("1")
PAISE_PER_RUPEE = Decimal("100")
PERCENT = Decimal("100")

EXIT_OK = 0
EXIT_INPUT = 2
EXIT_EMPTY = 3
EXIT_OUTPUT = 4

BRAND_SUMMARY_SQL = """
SELECT brand,
       COUNT(*)         AS listing_count,
       SUM(price_paise) AS total_price_paise,
       AVG(price_paise) AS avg_price_paise
FROM   listings
GROUP  BY brand
ORDER  BY listing_count DESC, brand ASC
"""


class InputError(Exception):
    """The input file cannot be read or does not match the expected schema."""


class EmptyInputError(InputError):
    """The input file has a header but no usable data rows."""


def parse_price(raw: Optional[str]) -> Tuple[Optional[Decimal], Optional[str]]:
    """Parse an Indian Rupee price string into a Decimal.

    Accepts currency symbols/words, thousands separators and up to two decimal
    places. Returns (value, error) where exactly one of the two is None.
    Unparseable, zero and negative prices are rejected (value is None).
    """
    if raw is None:
        return None, "missing value"
    text = SEPARATOR_PATTERN.sub("", CURRENCY_PATTERN.sub("", raw.strip()))
    if not text:
        return None, "empty price"
    if not NUMBER_PATTERN.match(text):
        return None, "unrecognised price %r" % raw.strip()
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None, "unrecognised price %r" % raw.strip()
    if value == 0:
        return None, "non-positive price"
    return value, None


def normalize_text(raw: Optional[str]) -> str:
    """Normalise text for the de-duplication key (case, punctuation, spacing)."""
    if raw is None:
        return ""
    text = unicodedata.normalize("NFKC", str(raw)).casefold()
    text = re.sub(r"[^\w\s.]+", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def money(value: Decimal) -> str:
    """Format a Decimal as a plain string with two decimal places."""
    return str(value.quantize(CENTS, rounding=ROUND_HALF_UP))


def to_paise(value: Decimal) -> int:
    """Convert rupees to an integer paise count so SQL maths stays exact."""
    return int((value * PAISE_PER_RUPEE).quantize(ONE, rounding=ROUND_HALF_UP))


def discount_percent(
    price: Decimal, original_price: Optional[Decimal]
) -> Optional[Decimal]:
    """Return the discount percentage, or None when it cannot be computed.

    A discount is only reported when the original price is valid and is greater
    than or equal to the listed price.
    """
    if price is None or original_price is None:
        return None
    if original_price >= price:
        discount = (original_price - price) * PERCENT / original_price
        return discount.quantize(CENTS, rounding=ROUND_HALF_UP)
    return None


def read_listing_rows(input_path: Path) -> List[Dict[str, str]]:
    """Read the user supplied CSV with csv.DictReader and validate its columns."""
    if not input_path.is_file():
        raise InputError("input file not found: %s" % input_path)
    with input_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        raw_names = list(reader.fieldnames or [])
        if not raw_names:
            raise InputError(
                "input file is empty: no header row found in %s" % input_path
            )
        names = [(name or "").strip().lower() for name in raw_names]
        missing = [column for column in REQUIRED_COLUMNS if column not in names]
        if missing:
            raise InputError(
                "missing required column(s): %s (columns found: %s)"
                % (", ".join(missing), ", ".join(n for n in raw_names if n))
            )
        rows = []
        for row in reader:
            rows.append(
                {
                    name: (row.get(raw) or "").strip()
                    for name, raw in zip(names, raw_names)
                }
            )
        return rows


def clean_rows(
    rows: Sequence[Dict[str, str]],
) -> Tuple[List[Dict[str, object]], Dict[str, int], Dict[str, int]]:
    """Validate, normalise and de-duplicate raw CSV rows.

    Returns (cleaned_rows, stats, rejection_reasons). Prices are Decimal objects.
    The de-duplication key is the normalised title + brand + price, and the
    first occurrence wins.
    """
    cleaned: List[Dict[str, object]] = []
    seen = set()
    stats = {"read": len(rows), "cleaned": 0, "duplicates": 0, "rejected": 0}
    reasons: Dict[str, int] = {}

    def reject(reason: str) -> None:
        stats["rejected"] += 1
        reasons[reason] = reasons.get(reason, 0) + 1

    for row in rows:
        title = (row.get("title") or "").strip()
        brand = (row.get("brand") or "").strip()
        price, price_error = parse_price(row.get("price"))
        notes: List[str] = []
        if not title:
            reject("blank title")
            continue
        if not brand:
            reject("blank brand")
            continue
        if price is None:
            reject(str(price_error))
            continue
        original_price, original_error = parse_price(row.get("original_price"))
        if original_price is None and (row.get("original_price") or ""):
            notes.append(str(original_error))
        key = (normalize_text(title), normalize_text(brand), money(price))
        if key in seen:
            stats["duplicates"] += 1
            continue
        seen.add(key)
        cleaned.append(
            {
                "source_row": len(cleaned) + 1,
                "title": title,
                "brand": brand,
                "price": price,
                "original_price": original_price,
                "discount_pct": discount_percent(price, original_price),
                "notes": "; ".join(notes),
            }
        )
    stats["cleaned"] = len(cleaned)
    return cleaned, stats, reasons


def summarise_by_brand(rows: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    """Aggregate cleaned rows in an in-memory SQLite table using GROUP BY brand."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE listings ("
            " source_row INTEGER NOT NULL,"
            " title TEXT NOT NULL,"
            " brand TEXT NOT NULL,"
            " price_paise INTEGER NOT NULL,"
            " discount_pct TEXT)"
        )
        connection.executemany(
            "INSERT INTO listings (source_row, title, brand, price_paise, discount_pct)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                (
                    row["source_row"],
                    row["title"],
                    row["brand"],
                    to_paise(row["price"]),
                    None if row["discount_pct"] is None else str(row["discount_pct"]),
                )
                for row in rows
            ],
        )
        summary = []
        for brand, count, total_paise, avg_paise in connection.execute(BRAND_SUMMARY_SQL):
            summary.append(
                {
                    "brand": brand,
                    "listing_count": int(count),
                    "total_listed_price": money(Decimal(total_paise) / PAISE_PER_RUPEE),
                    "avg_listed_price": money(Decimal(str(avg_paise)) / PAISE_PER_RUPEE),
                }
            )
        return summary
    finally:
        connection.close()


def write_csv(
    path: Path, columns: Sequence[str], rows: Iterable[Dict[str, object]]
) -> None:
    """Write rows to a CSV file using the given column order."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})


def cleaned_output_row(row: Dict[str, object]) -> Dict[str, object]:
    """Render one cleaned row as CSV-friendly strings."""
    return {
        "source_row": row["source_row"],
        "title": row["title"],
        "brand": row["brand"],
        "price": money(row["price"]),
        "original_price": (
            "" if row["original_price"] is None else money(row["original_price"])
        ),
        "discount_pct": (
            "" if row["discount_pct"] is None else str(row["discount_pct"])
        ),
        "notes": row["notes"],
    }


def run_pipeline(input_path: Path, output_dir: Path) -> int:
    """Clean the input CSV, aggregate it by brand and write both output files."""
    rows = read_listing_rows(input_path)
    if not rows:
        raise EmptyInputError(
            "no data rows in %s: the header was read but the file has no listings"
            % input_path
        )
    cleaned, stats, reasons = clean_rows(rows)
    if not cleaned:
        raise EmptyInputError(
            "no usable rows left in %s after validation and de-duplication" % input_path
        )
    summary = summarise_by_brand(cleaned)
    if output_dir.exists() and not output_dir.is_dir():
        raise InputError("output path exists and is not a directory: %s" % output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cleaned_path = output_dir / "cleaned.csv"
    summary_path = output_dir / "brand_summary.csv"
    write_csv(
        cleaned_path,
        CLEANED_COLUMNS,
        [cleaned_output_row(row) for row in cleaned],
    )
    write_csv(summary_path, SUMMARY_COLUMNS, summary)
    print("input file         : %s" % input_path)
    print("rows read          : %d" % stats["read"])
    print("rows kept (cleaned): %d" % stats["cleaned"])
    print("duplicates dropped : %d" % stats["duplicates"])
    print("rows rejected      : %d" % stats["rejected"])
    for reason, count in sorted(reasons.items()):
        print("  - %s: %d" % (reason, count))
    print("wrote              : %s" % cleaned_path)
    print("wrote              : %s" % summary_path)
    return EXIT_OK


def run_self_test() -> int:
    """Run the unittest suite that lives in this same file."""
    suite = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return EXIT_OK if result.wasSuccessful() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="analysis.py",
        description=(
            "Clean a user-provided Flipkart laptop listing CSV export and write "
            "cleaned.csv plus brand_summary.csv. No dataset is bundled."
        ),
    )
    parser.add_argument(
        "--input",
        "-i",
        required=True,
        help="path to your own listing CSV (columns: title,brand,price,original_price)",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        default="out",
        help="directory for cleaned.csv and brand_summary.csv (default: out)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        argv.remove("--self-test")
        return run_self_test()
    args = build_parser().parse_args(argv)
    try:
        return run_pipeline(Path(args.input), Path(args.output_dir))
    except EmptyInputError as error:
        print("error: %s" % error, file=sys.stderr)
        return EXIT_EMPTY
    except InputError as error:
        print("error: %s" % error, file=sys.stderr)
        return EXIT_INPUT
    except OSError as error:
        print("error: cannot read or write files: %s" % error, file=sys.stderr)
        return EXIT_OUTPUT


class AnalysisTests(unittest.TestCase):
    """Unit tests. Every row below is synthetic, made-up test data only."""

    def setUp(self) -> None:
        self.rows = [
            {
                "title": "Synthetic Laptop A",
                "brand": "Brand X",
                "price": "1,000.00",
                "original_price": "Rs. 1,500",
            },
            {
                "title": "synthetic  laptop a",
                "brand": "brand x",
                "price": "\u20b91000",
                "original_price": "",
            },
            {
                "title": "Synthetic Laptop B",
                "brand": "Brand X",
                "price": "2000",
                "original_price": "1500",
            },
            {
                "title": "Synthetic Laptop C",
                "brand": "Brand Y",
                "price": "0",
                "original_price": "500",
            },
            {
                "title": "Synthetic Laptop D",
                "brand": "Brand Y",
                "price": "not-a-price",
                "original_price": "500",
            },
            {
                "title": "",
                "brand": "Brand Z",
                "price": "500",
                "original_price": "500",
            },
        ]

    def test_parse_price_accepts_symbols_and_separators(self) -> None:
        self.assertEqual(parse_price("\u20b91,29,990")[0], Decimal("129990"))
        self.assertEqual(parse_price("Rs. 1,099.50")[0], Decimal("1099.50"))
        self.assertEqual(parse_price("INR 45000")[0], Decimal("45000"))
        self.assertEqual(parse_price(" 2,500.25 ")[0], Decimal("2500.25"))

    def test_parse_price_rejects_invalid_and_nonpositive(self) -> None:
        for bad in ["", "   ", "abc", "-500", "0", "0.00", "N/A", "1.234"]:
            value, error = parse_price(bad)
            self.assertIsNone(value, bad)
            self.assertIsNotNone(error, bad)

    def test_discount_only_when_original_price_is_valid_and_not_lower(self) -> None:
        self.assertEqual(
            discount_percent(Decimal("800"), Decimal("1000")), Decimal("20.00")
        )
        self.assertEqual(
            discount_percent(Decimal("1000"), Decimal("1000")), Decimal("0.00")
        )
        self.assertIsNone(discount_percent(Decimal("1000"), None))
        self.assertIsNone(discount_percent(Decimal("1000"), Decimal("900")))

    def test_deduplicate_uses_normalised_title_brand_and_price(self) -> None:
        cleaned, stats, reasons = clean_rows(self.rows)
        self.assertEqual(stats["duplicates"], 1)
        self.assertEqual([row["title"] for row in cleaned], [
            "Synthetic Laptop A",
            "Synthetic Laptop B",
        ])
        self.assertEqual([row["brand"] for row in cleaned], ["Brand X", "Brand X"])
        self.assertEqual(reasons.get("blank title"), 1)
        self.assertEqual(reasons.get("non-positive price"), 1)
        self.assertEqual(reasons.get("unrecognised price 'not-a-price'"), 1)

    def test_discount_and_notes_for_cleaned_rows(self) -> None:
        cleaned, stats, _ = clean_rows(self.rows)
        first = cleaned[0]
        self.assertEqual(first["discount_pct"], Decimal("33.33"))
        self.assertIsNone(cleaned[1]["discount_pct"])
        self.assertIsNone(cleaned[1]["original_price"])

    def test_sql_group_by_counts_and_average_listed_price(self) -> None:
        cleaned, _, _ = clean_rows(self.rows)
        summary = summarise_by_brand(cleaned)
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["brand"], "Brand X")
        self.assertEqual(summary[0]["listing_count"], 2)
        self.assertEqual(summary[0]["avg_listed_price"], "1500.00")

    def test_missing_required_columns_are_reported_clearly(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            path.write_text("title,brand,price\nSynthetic Laptop A,Brand X,1000\n")
            with self.assertRaises(InputError) as ctx:
                read_listing_rows(path)
        self.assertIn("missing required column(s): original_price", str(ctx.exception))

    def test_empty_file_is_reported_clearly(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.csv"
            path.write_text("")
            with self.assertRaises(InputError):
                read_listing_rows(path)

    def test_header_only_file_produces_no_rows(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "header.csv"
            path.write_text("title,brand,price,original_price\n")
            self.assertEqual(read_listing_rows(path), [])

    def test_pipeline_writes_cleaned_and_brand_summary(self) -> None:
        import csv as csv_module
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            source = tmp_path / "listings.csv"
            source.write_text(
                "title,brand,price,original_price\n"
                "Synthetic Laptop A,Brand X,\"Rs. 1,000.00\",Rs. 1,500\n"
                "Synthetic Laptop B,Brand X,2000,1500\n",
                encoding="utf-8",
            )
            out_dir = tmp_path / "out"
            self.assertEqual(run_pipeline(source, out_dir), EXIT_OK)
            with (out_dir / "cleaned.csv").open(encoding="utf-8") as handle:
                cleaned_rows = list(csv_module.DictReader(handle))
            with (out_dir / "brand_summary.csv").open(encoding="utf-8") as handle:
                summary_rows = list(csv_module.DictReader(handle))
        self.assertEqual(len(cleaned_rows), 2)
        self.assertEqual(cleaned_rows[0]["price"], "1000.00")
        self.assertEqual(cleaned_rows[0]["discount_pct"], "33.33")
        self.assertEqual(len(summary_rows), 1)
        self.assertEqual(summary_rows[0]["listing_count"], "2")
        self.assertEqual(summary_rows[0]["avg_listed_price"], "1500.00")


if __name__ == "__main__":
    sys.exit(main())
