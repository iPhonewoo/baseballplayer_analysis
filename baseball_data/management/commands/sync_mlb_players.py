"""
Django command：同步 MLB 官方 StatsAPI 的年度球員成績。

用途：
- 使用 MLB 官方 StatsAPI 匯入年度打擊、投球、守備與 seasonAdvanced 進階成績。
- 建立或更新 Player、一般年度成績、AdvancedBattingStat 與 AdvancedPitchingStat。
- 依球員 profile 補上生日、主要守位與現役狀態，並保存一般、進階與守備年度成績所屬的 AL／NL。
- 匯入完成後預設重算 OPS+ 與 ERA+。

常用操作：
- 匯入 MLB 2010 到 2026 年全部一般與進階年度成績，並重算 OPS+ 與 ERA+：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source both --start-year 2010 --end-year 2026
  實際來源：MLB StatsAPI season、seasonAdvanced 與 people endpoint
- 只匯入 MLB 2010 到 2026 年打者一般與進階成績：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source batting --start-year 2010 --end-year 2026
  實際來源：MLB StatsAPI hitting season、seasonAdvanced 與 people endpoint
- 只匯入 MLB 2010 到 2026 年投手一般與進階成績：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source pitching --start-year 2010 --end-year 2026
  實際來源：MLB StatsAPI pitching season、seasonAdvanced 與 people endpoint
- 只匯入 MLB 2010 到 2026 年打者進階成績：
  python manage.py sync_mlb_players --data-source statsapi --source advanced-batting --start-year 2010 --end-year 2026
- 只匯入 MLB 2010 到 2026 年投手進階成績：
  python manage.py sync_mlb_players --data-source statsapi --source advanced-pitching --start-year 2010 --end-year 2026
- 只匯入 MLB 2010 到 2026 年打者與投手進階成績：
  python manage.py sync_mlb_players --data-source statsapi --source advanced --start-year 2010 --end-year 2026
- 只匯入 MLB 2010 到 2026 年守備成績：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source fielding --start-year 2010 --end-year 2026
  實際來源：MLB StatsAPI fielding stats endpoint 與 people endpoint
- 匯入 MLB 2005 到 2026 年全部年度成績，用來增加較早期合約球員的 Player 對應率：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source both --start-year 2005 --end-year 2026
  實際來源：MLB StatsAPI stats endpoint 與 people endpoint
- 匯入 MLB 2010 到 2026 年全部年度成績，但先不重算 OPS+ 與 ERA+：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --source both --start-year 2010 --end-year 2026 --skip-advanced-recalc
  實際來源：MLB StatsAPI stats endpoint 與 people endpoint

注意：
- 預設來源只有官方 StatsAPI，不需要手動輸入網址。
- --with-stats 目前只是相容舊指令；StatsAPI 流程本來就會匯入年度成績。
- `both` 會同步一般打擊、一般投球、守備、打者進階與投手進階；若只要舊版一般資料可用 `standard`。
- 全量 2010 到 2026 會跑比較久，因為每一年會抓五種統計與球員 profile。
- StatsAPI profile 明確回傳 active=true/false 時會更新為 ACTIVE/HISTORICAL；未回傳時保留原狀態。
- migration 後舊球員預設為 UNKNOWN，重新執行本指令後會逐步更新有 profile 的 MLB 球員。
- 舊球隊與年度成績的 MLB 聯盟預設為 UNKNOWN；重新同步相應的一般、進階或守備成績後，會依該季官方 team league 回填 AL／NL。
- 若合約 CSV 匯入時出現 player not found，可把 start-year 往前，例如 2005，增加舊球員被匯入的機率。
"""

from django.core.management.base import BaseCommand

from baseball_data.crawler.fetch_mlb_statsapi import import_statsapi_mlb_stats
from baseball_data.ml.advanced_stats import recalculate_advanced_stats


class Command(BaseCommand):
    help = "Sync MLB players and yearly stats from the official StatsAPI."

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
            choices=(
                "both",
                "standard",
                "batting",
                "pitching",
                "fielding",
                "advanced",
                "advanced-batting",
                "advanced-pitching",
            ),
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
        progress_callback = None
        if not options["no_progress"] and options["verbosity"] > 0:
            progress_callback = self._print_progress

        summary = import_statsapi_mlb_stats(
            start_year=options["start_year"],
            end_year=options["end_year"],
            include_batting=options["source"] in {"both", "standard", "batting"},
            include_pitching=options["source"] in {"both", "standard", "pitching"},
            include_fielding=options["source"] in {"both", "standard", "fielding"},
            include_advanced_batting=options["source"] in {
                "both",
                "batting",
                "advanced",
                "advanced-batting",
            },
            include_advanced_pitching=options["source"] in {
                "both",
                "pitching",
                "advanced",
                "advanced-pitching",
            },
            limit=options["limit"],
            sleep_seconds=options["sleep"],
            profile_batch_size=options["profile_batch_size"],
            progress_callback=progress_callback,
        )
        should_recalculate = options["source"] in {"both", "standard", "batting", "pitching"}
        if should_recalculate and not options["skip_advanced_recalc"]:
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
                f"{summary.get('advanced_batting', 0)} advanced batting rows, "
                f"{summary.get('advanced_pitching', 0)} advanced pitching rows, "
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
