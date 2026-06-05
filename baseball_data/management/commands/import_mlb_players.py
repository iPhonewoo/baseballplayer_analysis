"""
Django command：匯入 MLB 官方 StatsAPI 的年度球員成績。

用途：
- 呼叫 baseball_data.crawler.fetch_mlb_statsapi。
- 匯入 MLB 打擊、投球與守備年度資料。
- 建立或更新 Player、Team、Nationality、BattingStat、PitchingStat、FieldingStat。
"""

from django.core.management.base import BaseCommand

from baseball_data.crawler.fetch_mlb_statsapi import import_statsapi_mlb_stats
from baseball_data.ml.advanced_stats import recalculate_advanced_stats


class Command(BaseCommand):
    help = "Import MLB yearly stats from the official StatsAPI."

    def add_arguments(self, parser):
        """
        功能：定義 MLB 匯入指令參數。
        目的：保留穩定的 StatsAPI 匯入流程，移除已失效的 HTML/FanGraphs 來源。
        """
        parser.add_argument(
            "--data-source",
            choices=("statsapi",),
            default="statsapi",
            help="Data source used for MLB import.",
        )
        parser.add_argument(
            "--source",
            choices=("both", "batting", "pitching", "fielding"),
            default="both",
            help="Stats type to import.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit imported rows per stat type for testing.",
        )
        parser.add_argument(
            "--with-stats",
            action="store_true",
            help="Kept for compatibility. StatsAPI imports yearly stats by design.",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.0,
            help="Seconds to sleep between StatsAPI requests.",
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=2010,
            help="First season to import when --with-stats is used.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=2026,
            help="Last season to import when --with-stats is used.",
        )
        parser.add_argument(
            "--profile-batch-size",
            type=int,
            default=100,
            help="Number of MLB player profiles to fetch per people endpoint request.",
        )
        parser.add_argument(
            "--no-progress",
            action="store_true",
            help="Disable per-season progress output.",
        )
        parser.add_argument(
            "--skip-advanced-recalc",
            action="store_true",
            help="Skip recalculating OPS+ and ERA+ after import.",
        )

    def handle(self, *args, **options):
        """
        功能：執行 MLB 球員匯入。
        目的：呼叫 StatsAPI 匯入流程並輸出建立、更新與成績列數。
        """
        if not options["with_stats"]:
            self.stdout.write(self.style.WARNING("StatsAPI source imports yearly stats; --with-stats is optional."))

        progress_callback = None
        if not options["no_progress"] and options["verbosity"] > 0:
            progress_callback = self._print_progress

        summary = import_statsapi_mlb_stats(
            start_year=options["start_year"],
            end_year=options["end_year"],
            include_batting=options["source"] in {"both", "batting"},
            include_pitching=options["source"] in {"both", "pitching"},
            include_fielding=options["source"] in {"both", "fielding"},
            limit=options["limit"],
            sleep_seconds=options["sleep"],
            profile_batch_size=options["profile_batch_size"],
            progress_callback=progress_callback,
        )
        if not options["skip_advanced_recalc"]:
            try:
                summary["advanced_stats"] = recalculate_advanced_stats(
                    start_year=options["start_year"],
                    end_year=options["end_year"],
                    league="MLB",
                )
            except Exception as exc:
                summary.setdefault("errors", []).append(f"Advanced stats recalculation failed: {exc}")
        self._print_summary(summary)

    def _print_progress(self, group: str, season: int, row_count: int):
        """
        功能：輸出每一年資料取得進度。
        目的：全量匯入需要較長時間，避免使用者誤以為程式卡住。
        """
        self.stdout.write(f"[{season}] {group}: {row_count} rows")

    def _print_summary(self, summary):
        """
        功能：輸出 MLB 匯入摘要。
        目的：讓指令執行後能清楚看到匯入資料量與錯誤摘要。
        """
        self.stdout.write(
            self.style.SUCCESS(
                "MLB import finished: "
                f"{summary['players']} players, "
                f"{summary['created']} created, "
                f"{summary['updated']} updated, "
                f"{summary['skipped']} skipped, "
                f"{summary['batting']} batting rows, "
                f"{summary['pitching']} pitching rows, "
                f"{summary['fielding']} fielding rows, "
                f"{summary.get('profile_requests', 0)} profile requests."
            )
        )
        if summary["errors"]:
            self.stdout.write(self.style.WARNING("Some MLB stats could not be imported:"))
            for error in summary["errors"][:10]:
                self.stdout.write(self.style.WARNING(f"- {error}"))
            if len(summary["errors"]) > 10:
                self.stdout.write(self.style.WARNING(f"... and {len(summary['errors']) - 10} more errors."))
        advanced_stats = summary.get("advanced_stats")
        if advanced_stats:
            self.stdout.write(
                self.style.SUCCESS(
                    "Advanced stats recalculated: "
                    f"{advanced_stats['batting_updated']} batting rows, "
                    f"{advanced_stats['pitching_updated']} pitching rows."
                )
            )
