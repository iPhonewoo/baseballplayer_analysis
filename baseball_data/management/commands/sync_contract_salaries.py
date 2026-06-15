"""
Django command：同步 MLB 合約薪資資料。

用途：
- 使用內建 Spotrac MLB contracts 與 free-agents 來源爬取合約列表，並輸出標準 CSV。
- 可在同一支指令爬完後直接寫入 ContractSalary。
- 也可將已存在的標準 CSV 匯入資料庫。
- CSV 是爬蟲中介格式，不需要手動整理每一筆資料。

常用操作：
- 爬取 Spotrac MLB contracts 2010 到 2026 年並輸出 CSV：
  python manage.py sync_contract_salaries --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv
  實際爬取：https://www.spotrac.com/mlb/contracts/_/year/2010 到 https://www.spotrac.com/mlb/contracts/_/year/2026
- 爬取 Spotrac MLB contracts 並直接匯入資料庫：
  python manage.py sync_contract_salaries --start-year 2010 --end-year 2026 --output data/mlb_contracts.csv --import-to-db
  實際爬取：https://www.spotrac.com/mlb/contracts/_/year/2010 到 https://www.spotrac.com/mlb/contracts/_/year/2026
- 爬取 Spotrac MLB free-agents 2010 到 2026 年並輸出 CSV：
  python manage.py sync_contract_salaries --source spotrac-free-agents --start-year 2010 --end-year 2026 --output data/mlb_free_agent_contracts.csv
  實際爬取：https://www.spotrac.com/mlb/free-agents/_/year/2010 到 https://www.spotrac.com/mlb/free-agents/_/year/2026
- 爬取 Spotrac MLB free-agents 並直接匯入資料庫：
  python manage.py sync_contract_salaries --source spotrac-free-agents --start-year 2010 --end-year 2026 --output data/mlb_free_agent_contracts.csv --import-to-db
  實際爬取：https://www.spotrac.com/mlb/free-agents/_/year/2010 到 https://www.spotrac.com/mlb/free-agents/_/year/2026
- 已有 data/mlb_contracts.csv 時只匯入資料庫：
  python manage.py sync_contract_salaries --csv-file data/mlb_contracts.csv --league MLB --start-year 2010 --end-year 2026
- 已有 data/mlb_free_agent_contracts.csv 時只匯入資料庫：
  python manage.py sync_contract_salaries --csv-file data/mlb_free_agent_contracts.csv --league MLB --start-year 2010 --end-year 2026

注意：
- 預設來源是 Spotrac MLB contracts；free-agents 可用 --source spotrac-free-agents，不需要手動輸入網址。
- 來源頁必須是伺服器回傳的 HTML table；如果網站用 JavaScript 動態載入或阻擋爬蟲，仍可能抓不到。
- 建議來源表格至少包含 Player、Total Value/Guaranteed、Years/Term、AAV/Avg Salary 等欄位。
"""

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_contract_salaries import (
    crawl_contract_listing_to_csv,
    fetch_contract_listing_rows,
    import_contract_salaries,
    import_contract_salaries_from_csv,
    import_contract_salaries_for_player,
    inspect_contract_listing_url,
    write_contract_rows_to_csv,
)
from baseball_data.models import Player


SOURCE_PRESETS = {
    "spotrac": {
        "label": "Spotrac MLB Contracts",
        "url_template": "https://www.spotrac.com/mlb/contracts/_/year/{year}",
        "verified": True,
    },
    "spotrac-free-agents": {
        "label": "Spotrac MLB Free Agents",
        "url_template": "https://www.spotrac.com/mlb/free-agents/_/year/{year}",
        "verified": True,
    },
}

SOURCE_CHOICES = sorted(SOURCE_PRESETS)


class Command(BaseCommand):
    help = "Sync public MLB contract salary tables from built-in sources or CSV."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            choices=SOURCE_CHOICES,
            default=None,
            help="Built-in contract data source preset. Defaults to spotrac in crawl mode.",
        )
        parser.add_argument(
            "--source-url",
            default=None,
            help="Advanced: public HTML page URL that contains a contract/salary table.",
        )
        parser.add_argument(
            "--source-url-template",
            default=None,
            help='Advanced: yearly URL template. Must include "{year}".',
        )
        parser.add_argument(
            "--csv-file",
            default=None,
            help=(
                "Import contract salary rows from an existing CSV file. Supported player keys: "
                "player_id, mlb_id, player_name, first_name + last_name."
            ),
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
            "--inspect-source",
            action="store_true",
            help=(
                "Inspect source HTML tables and print headers/sample rows without writing CSV. "
                "Useful for checking candidate sources such as Spotrac free agents."
            ),
        )
        parser.add_argument(
            "--inspect-sample-rows",
            type=int,
            default=2,
            help="Sample rows to print per inspected table. Default: 2.",
        )
        parser.add_argument(
            "--inspect-max-tables",
            type=int,
            default=5,
            help="Maximum tables to print per inspected page. Default: 5.",
        )
        parser.add_argument(
            "--import-to-db",
            action="store_true",
            help="Import the generated CSV into ContractSalary after crawling.",
        )
        parser.add_argument(
            "--import-existing-player-urls",
            action="store_true",
            help=(
                "Advanced: import from existing Player.reference_url values. "
                "StatsAPI players usually use internal mlbstatsapi:// references, so CSV import is preferred."
            ),
        )
        parser.add_argument(
            "--league",
            default="MLB",
            help="League used when matching players by name. Default: MLB.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit players when using --import-existing-player-urls.",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.0,
            help="Seconds to sleep between actual HTTP requests when using --import-existing-player-urls.",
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
        parser.add_argument(
            "--player-id",
            type=int,
            default=None,
            help="Advanced: import salary for one existing Player ID.",
        )
        parser.add_argument(
            "--show-skipped",
            action="store_true",
            help="Show internal/non-HTTP skipped source details instead of summarizing them.",
        )
        parser.add_argument(
            "--no-progress",
            action="store_true",
            help="Disable per-player progress output when using --import-existing-player-urls.",
        )
        parser.add_argument(
            "--progress-every",
            type=int,
            default=1,
            help="Print progress every N players. Default: 1.",
        )

    def handle(self, *args, **options):
        source = options["source"]
        source_url = options["source_url"]
        source_url_template = options["source_url_template"]
        csv_file = options["csv_file"]
        player_id = options["player_id"]

        if options["start_year"] > options["end_year"]:
            raise CommandError("--start-year cannot be greater than --end-year.")

        if csv_file:
            if source or source_url or source_url_template or player_id or options["import_existing_player_urls"]:
                raise CommandError("--csv-file cannot be combined with crawl or player URL options.")
            self._import_csv_file(options)
            return

        if player_id:
            if source or source_url_template or options["import_existing_player_urls"]:
                raise CommandError("--player-id can only be combined with --source-url.")
            self._import_single_player(options)
            return

        if options["import_existing_player_urls"]:
            if source or source_url or source_url_template:
                raise CommandError("--import-existing-player-urls cannot be combined with crawl source options.")
            self._import_existing_player_urls(options)
            return

        if not source and not source_url and not source_url_template:
            source = "spotrac"
            options["source"] = source

        source_option_count = sum(bool(value) for value in (source, source_url, source_url_template))
        if source_option_count != 1:
            raise CommandError("Provide exactly one crawl source: --source, --source-url, or --source-url-template.")
        if source:
            preset = SOURCE_PRESETS[source]
            source_url_template = preset["url_template"]
            options["source_url_template"] = source_url_template
            self.stdout.write(f"Using source preset: {preset['label']}")
            self.stdout.write(f"URL template: {source_url_template}")
            if not preset.get("verified", False):
                self.stdout.write(
                    self.style.WARNING(
                        "This source is a candidate source. Use --inspect-source first to confirm "
                        "that the page contains contract value, years, and AAV columns in server-rendered HTML."
                    )
                )
        if source_url_template and "{year}" not in source_url_template:
            raise CommandError('--source-url-template must include "{year}".')

        if source_url and not options["season"] and not options["signing_year"]:
            self.stdout.write(
                self.style.WARNING(
                    "No --season or --signing-year was provided. "
                    "Rows without a season/start year in the source table will be skipped."
                )
            )

        if options["inspect_source"]:
            if options["import_to_db"]:
                raise CommandError("--inspect-source cannot be combined with --import-to-db.")
            if source_url_template:
                self._inspect_year_range(options)
            else:
                inspection = inspect_contract_listing_url(
                    source_url,
                    timeout_seconds=options["timeout"],
                    sample_rows=options["inspect_sample_rows"],
                    max_tables=options["inspect_max_tables"],
                )
                self._print_inspection(inspection)
            return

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
        self._print_errors(import_summary, title="Some CSV rows could not be imported:")

    def _import_csv_file(self, options):
        """
        功能：從標準 CSV 匯入合約薪資。
        目的：讓同一支 command 支援「已爬完，只重新匯入 DB」的流程。
        """
        summary = import_contract_salaries_from_csv(
            options["csv_file"],
            league=options["league"],
            start_year=options["start_year"],
            end_year=options["end_year"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Contract salary CSV import finished: "
                f"{summary['rows']} rows, "
                f"{summary['saved']} rows saved, "
                f"{summary['skipped']} skipped."
            )
        )
        self._print_errors(summary, title="Some CSV rows could not be imported:")

    def _import_single_player(self, options):
        """
        功能：匯入單一球員合約薪資。
        目的：保留進階除錯時指定球員與來源頁的能力。
        """
        try:
            player = Player.objects.get(id=options["player_id"])
        except Player.DoesNotExist as exc:
            raise CommandError(f"Player not found: {options['player_id']}") from exc

        summary = import_contract_salaries_for_player(
            player,
            source_url=options["source_url"],
            default_currency=options["currency"],
            start_year=options["start_year"],
            end_year=options["end_year"],
            timeout_seconds=options["timeout"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Contract salary import finished: "
                f"1 player, {summary['saved']} rows saved, {summary['skipped']} skipped."
            )
        )
        self._print_errors(summary, show_skipped=options["show_skipped"])

    def _import_existing_player_urls(self, options):
        """
        功能：批次嘗試匯入 Player.reference_url 上的合約資料。
        目的：保留舊流程，但避免一般使用者誤把 StatsAPI internal URL 當合約來源。
        """
        progress_callback = None
        if not options["no_progress"] and options["verbosity"] > 0:
            progress_callback = self._build_progress_callback(options["progress_every"])

        summary = import_contract_salaries(
            league=options["league"],
            limit=options["limit"],
            sleep_seconds=options["sleep"],
            default_currency=options["currency"],
            start_year=options["start_year"],
            end_year=options["end_year"],
            timeout_seconds=options["timeout"],
            progress_callback=progress_callback,
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Contract salary import finished: "
                f"{summary['players']} players, "
                f"{summary['saved']} rows saved, "
                f"{summary['skipped']} skipped, "
                f"{summary.get('requests', 0)} HTTP requests."
            )
        )
        self._print_errors(summary, show_skipped=options["show_skipped"])

    def _build_progress_callback(self, progress_every):
        """
        功能：建立批次匯入進度輸出 callback。
        目的：避免全量匯入時長時間沒有任何畫面回饋，誤以為程式卡住。
        """
        every = max(int(progress_every or 1), 1)

        def callback(index, total, player, stage, result):
            should_print = index == 1 or index == total or index % every == 0
            if stage == "start" and should_print:
                self.stdout.write(f"[{index}/{total}] Processing {player}...")
                return

            if stage != "finish":
                return

            has_detail = result.get("saved") or result.get("skipped") or result.get("errors")
            if not should_print and not has_detail:
                return

            if result.get("saved"):
                status = f"saved {result['saved']} rows"
            elif result.get("requested"):
                status = "no usable salary rows"
            else:
                status = "skipped without HTTP request"
            self.stdout.write(f"[{index}/{total}] {player}: {status}")

        return callback

    def _print_errors(
        self,
        summary,
        title="Some contract salary sources could not be imported:",
        show_skipped=False,
    ):
        """
        功能：輸出合約薪資錯誤摘要。
        目的：讓不可抓取 URL 或 HTTP 失敗不會變成 traceback，但使用者仍看得到原因。
        """
        errors = summary.get("errors", [])
        if not errors:
            return
        internal_source_errors = [
            error for error in errors if "unsupported contract source URL scheme" in error
        ]
        visible_errors = [
            error for error in errors if error not in internal_source_errors
        ]
        if internal_source_errors and not show_skipped:
            self.stdout.write(
                self.style.WARNING(
                    "Skipped "
                    f"{len(internal_source_errors)} internal/non-HTTP player references "
                    "(for example mlbstatsapi://player/<id>). "
                    "Use --csv-file for StatsAPI players, or --show-skipped to list them."
                )
            )
        else:
            visible_errors = errors

        if not visible_errors:
            return
        self.stdout.write(self.style.WARNING(title))
        for error in visible_errors[:10]:
            self.stdout.write(self.style.WARNING(f"- {error}"))
        if len(visible_errors) > 10:
            self.stdout.write(self.style.WARNING(f"... and {len(visible_errors) - 10} more errors."))

    def _inspect_year_range(self, options):
        """
        功能：依年份範圍檢查候選來源頁面 table。
        目的：確認 free-agents 等來源是否有可爬合約資料，而不輸出 CSV 或寫 DB。
        """
        for year in range(options["start_year"], options["end_year"] + 1):
            source_url = options["source_url_template"].format(year=year)
            self.stdout.write(f"[{year}] Inspecting {source_url}")
            try:
                inspection = inspect_contract_listing_url(
                    source_url,
                    timeout_seconds=options["timeout"],
                    sample_rows=options["inspect_sample_rows"],
                    max_tables=options["inspect_max_tables"],
                )
            except Exception as exc:
                self.stdout.write(self.style.WARNING(f"[{year}] Inspect failed: {exc}"))
                continue
            self._print_inspection(inspection)

    def _print_inspection(self, inspection):
        """
        功能：輸出來源頁 table 檢查結果。
        目的：讓使用者可以看到來源欄位是否包含合約金額、年限與 AAV。
        """
        self.stdout.write(f"Inspected URL: {inspection.get('source_url') or '(unknown)'}")
        self.stdout.write(f"HTML tables found: {inspection['table_count']}")
        if not inspection["tables"]:
            self.stdout.write(
                self.style.WARNING(
                    "No HTML tables found. The data may be loaded by JavaScript or blocked from server-rendered HTML."
                )
            )
            return

        for table in inspection["tables"]:
            marker = "salary-like" if table["looks_like_salary"] else "not salary-like"
            label_parts = [f"Table {table['index']}", marker]
            if table["id"]:
                label_parts.append(f"id={table['id']}")
            if table["caption"]:
                label_parts.append(f"caption={table['caption']}")
            self.stdout.write(" | ".join(label_parts))
            self.stdout.write(f"  rows: {table['row_count']}")
            self.stdout.write(f"  headers: {', '.join(table['headers']) or '(none)'}")
            for index, sample in enumerate(table["samples"], start=1):
                preview = ", ".join(f"{key}={value}" for key, value in list(sample.items())[:8])
                self.stdout.write(f"  sample {index}: {preview}")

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
