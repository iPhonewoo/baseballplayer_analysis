"""
Django command：匯入球員合約薪資資料。

用途：
- 呼叫 baseball_data.crawler.fetch_contract_salaries 的合約表格 parser。
- 依 ContractSalary 模型寫入簽約年、合約總值、年限與年均值等 target 欄位。
- 可批次依聯盟匯入，也可指定單一球員與來源 URL。

常用操作：
- 批次測試 MLB 前 5 位球員：
  python manage.py import_contract_salaries --league MLB --limit 5 --sleep 0.2
- 指定單一球員與薪資頁：
  python manage.py import_contract_salaries --player-id <球員ID> --source-url <薪資資料頁URL>
- 從 CSV 匯入合約資料，建議欄位包含 mlb_id/player_name、season、total_value、contract_years、aav：
  python manage.py import_contract_salaries --csv-file data/mlb_contracts.csv
- 限制合約年份：
  python manage.py import_contract_salaries --league MLB --start-year 2010 --end-year 2026

注意：
- 來源頁必須有可解析的薪資/合約 HTML table。
- 若批次結果為 0 rows，通常代表該來源沒有合約表，需改指定其他薪資資料頁。
- StatsAPI 匯入的 reference_url 是內部識別碼，不是合約薪資頁；批次匯入會自動略過這類 URL。
- 批次匯入預設會顯示進度；可用 --progress-every 調整輸出頻率，或 --no-progress 關閉。
"""

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_contract_salaries import (
    import_contract_salaries,
    import_contract_salaries_from_csv,
    import_contract_salaries_for_player,
)
from baseball_data.models import Player


class Command(BaseCommand):
    help = "Import player contract salary rows from salary tables."

    def add_arguments(self, parser):
        """
        功能：定義合約薪資匯入指令參數。
        目的：支援批次依聯盟匯入，或指定單一球員與薪資頁 URL 匯入。
        """
        parser.add_argument(
            "--league",
            default="MLB",
            help="Import players from this league. Use empty string to include all leagues.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit players for testing.",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.0,
            help="Seconds to sleep between actual HTTP requests. Skipped internal URLs do not sleep.",
        )
        parser.add_argument(
            "--timeout",
            type=float,
            default=10.0,
            help="HTTP timeout in seconds for each contract source page.",
        )
        parser.add_argument(
            "--currency",
            default="USD",
            help="Default currency when it cannot be detected from salary text.",
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=2010,
            help="First contract season to import.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=2026,
            help="Last contract season to import.",
        )
        parser.add_argument(
            "--player-id",
            type=int,
            default=None,
            help="Import salary for one existing Player ID.",
        )
        parser.add_argument(
            "--source-url",
            default=None,
            help="Salary page URL for the selected player. Defaults to player.reference_url.",
        )
        parser.add_argument(
            "--csv-file",
            default=None,
            help=(
                "Import contract salary rows from a CSV file. Supported player keys: "
                "player_id, mlb_id, player_name, first_name + last_name."
            ),
        )
        parser.add_argument(
            "--show-skipped",
            action="store_true",
            help="Show internal/non-HTTP skipped source details instead of summarizing them.",
        )
        parser.add_argument(
            "--no-progress",
            action="store_true",
            help="Disable per-player progress output.",
        )
        parser.add_argument(
            "--progress-every",
            type=int,
            default=1,
            help="Print progress every N players. Default: 1.",
        )

    def handle(self, *args, **options):
        """
        功能：執行合約薪資匯入。
        目的：將解析出的薪資列寫入 ContractSalary。
        """
        if options["csv_file"]:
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
            self._print_errors(summary, show_skipped=options["show_skipped"])
            return

        if options["player_id"]:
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
            return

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

    def _print_errors(self, summary, show_skipped=False):
        """
        功能：輸出合約薪資匯入錯誤摘要。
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
        self.stdout.write(self.style.WARNING("Some contract salary sources could not be imported:"))
        for error in visible_errors[:10]:
            self.stdout.write(self.style.WARNING(f"- {error}"))
        if len(visible_errors) > 10:
            self.stdout.write(self.style.WARNING(f"... and {len(visible_errors) - 10} more errors."))
