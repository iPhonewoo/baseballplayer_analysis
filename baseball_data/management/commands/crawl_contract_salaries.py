"""
Django command：爬取公開合約薪資表格並輸出 CSV。

用途：
- 從公開 HTML table 頁面抓取多位球員的合約資料。
- 輸出 import_contract_salaries --csv-file 可直接匯入的標準 CSV。
- CSV 是爬蟲中介格式，不需要手動整理每一筆資料。

常用操作：
- 使用內建 Spotrac preset 一次爬取 2010 到 2026 年：
  python manage.py crawl_contract_salaries --source spotrac --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv
- 爬取公開合約列表頁並輸出 CSV：
  python manage.py crawl_contract_salaries --source-url <公開合約表URL> --output data/mlb_contracts.csv --season 2024
- 一次爬取 2010 到 2026 年的年份頁：
  python manage.py crawl_contract_salaries --source-url-template "https://example.com/contracts/{year}" --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv
- 爬完後匯入資料庫：
  python manage.py import_contract_salaries --csv-file data/mlb_contracts.csv --league MLB
- 爬完後直接匯入資料庫：
  python manage.py crawl_contract_salaries --source-url-template "https://example.com/contracts/{year}" --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv --import-to-db

注意：
- 來源頁必須是伺服器回傳的 HTML table；如果網站用 JavaScript 動態載入或阻擋爬蟲，仍可能抓不到。
- 建議來源表格至少包含 Player、Total Value/Guaranteed、Years/Term、AAV/Avg Salary 等欄位。
- --source-url-template 必須包含 {year}，程式會自動替換成每一年。
"""

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_contract_salaries import (
    crawl_contract_listing_to_csv,
    fetch_contract_listing_rows,
    import_contract_salaries_from_csv,
    write_contract_rows_to_csv,
)


SOURCE_PRESETS = {
    "spotrac": {
        "label": "Spotrac MLB Contracts",
        "url_template": "https://www.spotrac.com/mlb/contracts/_/year/{year}",
    },
}

SOURCE_CHOICES = sorted(SOURCE_PRESETS)


class Command(BaseCommand):
    help = "Crawl public contract salary tables and export a CSV import file."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            choices=SOURCE_CHOICES,
            default=None,
            help="Built-in contract data source preset.",
        )
        parser.add_argument(
            "--source-url",
            default=None,
            help="Public HTML page URL that contains a contract/salary table.",
        )
        parser.add_argument(
            "--source-url-template",
            default=None,
            help='Yearly URL template. Must include "{year}", for example https://example.com/contracts/{year}.',
        )
        parser.add_argument(
            "--output",
            default="data/mlb_contracts.csv",
            help="Output CSV path. Default: data/mlb_contracts.csv.",
        )
        parser.add_argument(
            "--season",
            type=int,
            default=None,
            help="Default contract season when the source table has no season/start year column.",
        )
        parser.add_argument(
            "--signing-year",
            type=int,
            default=None,
            help="Default signing year when the source table has no signed year column.",
        )
        parser.add_argument(
            "--currency",
            default="USD",
            help="Default currency when it cannot be detected from source text.",
        )
        parser.add_argument(
            "--timeout",
            type=float,
            default=10.0,
            help="HTTP timeout in seconds.",
        )
        parser.add_argument(
            "--max-pages",
            type=int,
            default=20,
            help="Maximum pagination pages to follow for each year/source page. Default: 20.",
        )
        parser.add_argument(
            "--import-to-db",
            action="store_true",
            help="Import the generated CSV into ContractSalary after crawling.",
        )
        parser.add_argument(
            "--league",
            default="MLB",
            help="League used when --import-to-db matches players by name. Default: MLB.",
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=2010,
            help="First year to crawl with --source-url-template, and first contract season to import.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=2026,
            help="Last year to crawl with --source-url-template, and last contract season to import.",
        )

    def handle(self, *args, **options):
        source = options["source"]
        source_url = options["source_url"]
        source_url_template = options["source_url_template"]
        source_option_count = sum(bool(value) for value in (source, source_url, source_url_template))
        if source_option_count != 1:
            raise CommandError("Provide exactly one of --source, --source-url, or --source-url-template.")
        if source:
            preset = SOURCE_PRESETS[source]
            source_url_template = preset["url_template"]
            options["source_url_template"] = source_url_template
            self.stdout.write(f"Using source preset: {preset['label']}")
        if source_url_template and "{year}" not in source_url_template:
            raise CommandError('--source-url-template must include "{year}".')
        if options["start_year"] > options["end_year"]:
            raise CommandError("--start-year cannot be greater than --end-year.")

        if source_url and not options["season"] and not options["signing_year"]:
            self.stdout.write(
                self.style.WARNING(
                    "No --season or --signing-year was provided. "
                    "Rows without a season/start year in the source table will be skipped."
                )
            )

        try:
            if source_url_template:
                crawl_summary = self._crawl_year_range(options)
            else:
                crawl_summary = crawl_contract_listing_to_csv(
                    source_url=source_url,
                    output_path=options["output"],
                    default_currency=options["currency"],
                    default_season=options["season"],
                    default_signing_year=options["signing_year"],
                    timeout_seconds=options["timeout"],
                    max_pages=options["max_pages"],
                )
        except Exception as exc:
            raise CommandError(f"Contract salary crawl failed: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                "Contract salary crawl finished: "
                f"{crawl_summary['rows']} rows written to {crawl_summary['output_path']}."
            )
        )
        if crawl_summary.get("pages"):
            self.stdout.write(
                f"Tried {crawl_summary['pages']} pages; "
                f"{crawl_summary.get('successful_pages', crawl_summary['pages'])} succeeded."
            )
        if crawl_summary.get("errors"):
            self.stdout.write(self.style.WARNING("Some contract pages could not be crawled:"))
            for error in crawl_summary["errors"][:10]:
                self.stdout.write(self.style.WARNING(f"- {error}"))
            if len(crawl_summary["errors"]) > 10:
                self.stdout.write(
                    self.style.WARNING(f"... and {len(crawl_summary['errors']) - 10} more errors.")
                )

        if not options["import_to_db"]:
            return
        if crawl_summary["rows"] == 0:
            self.stdout.write(
                self.style.WARNING(
                    "Skipped database import because the crawl produced 0 rows. "
                    "Fix the source URL/preset first, then rerun with --import-to-db."
                )
            )
            return

        import_summary = import_contract_salaries_from_csv(
            options["output"],
            league=options["league"],
            start_year=options["start_year"],
            end_year=options["end_year"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Contract salary CSV import finished: "
                f"{import_summary['rows']} rows, "
                f"{import_summary['saved']} rows saved, "
                f"{import_summary['skipped']} skipped."
            )
        )
        if import_summary.get("errors"):
            self.stdout.write(self.style.WARNING("Some CSV rows could not be imported:"))
            for error in import_summary["errors"][:10]:
                self.stdout.write(self.style.WARNING(f"- {error}"))
            if len(import_summary["errors"]) > 10:
                self.stdout.write(
                    self.style.WARNING(f"... and {len(import_summary['errors']) - 10} more errors.")
                )

    def _crawl_year_range(self, options):
        """
        功能：依年份範圍批次爬取合約表。
        目的：支援 2010~2026 這類多年資料一次輸出成同一份 CSV。
        """
        all_rows = []
        errors = []
        successful_pages = 0
        for year in range(options["start_year"], options["end_year"] + 1):
            source_url = options["source_url_template"].format(year=year)
            self.stdout.write(f"[{year}] Crawling {source_url}")
            try:
                rows = fetch_contract_listing_rows(
                    source_url,
                    default_currency=options["currency"],
                    default_season=year,
                    default_signing_year=options["signing_year"],
                    timeout_seconds=options["timeout"],
                    max_pages=options["max_pages"],
                )
            except Exception as exc:
                errors.append(f"{year}: {exc}")
                continue
            successful_pages += 1
            all_rows.extend(rows)
            self.stdout.write(f"[{year}] {len(rows)} rows")

        write_contract_rows_to_csv(all_rows, options["output"])
        return {
            "source_url": options["source_url_template"],
            "output_path": options["output"],
            "pages": options["end_year"] - options["start_year"] + 1,
            "successful_pages": successful_pages,
            "rows": len(all_rows),
            "errors": errors,
        }
