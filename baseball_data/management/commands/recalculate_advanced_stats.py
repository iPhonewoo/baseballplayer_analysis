"""
Django command：重算 MLB/CPBL 年度進階數據。

用途：
- 依資料庫中既有的年度打擊與投球成績計算 OPS+ 與 ERA+。
- 將計算結果寫回 BattingStat.ops_plus 與 PitchingStat.era_plus。
- 讓前端球員成績查詢與薪資模型 feature 可以直接使用進階數據。
- 匯入 MLB StatsAPI 後若有跳過自動重算，可用這支指令補算。

常用操作：
- 重算 MLB 2010 到 2026 年 OPS+ 與 ERA+：
  python manage.py recalculate_advanced_stats --league MLB --start-year 2010 --end-year 2026
  實際來源：資料庫中的 MLB BattingStat 與 PitchingStat
- 重算 MLB 2005 到 2026 年 OPS+ 與 ERA+，用於搭配較早期 free-agents 合約資料：
  python manage.py recalculate_advanced_stats --league MLB --start-year 2005 --end-year 2026
  實際來源：資料庫中的 MLB BattingStat 與 PitchingStat
- 重算 CPBL 2010 到 2026 年 OPS+ 與 ERA+：
  python manage.py recalculate_advanced_stats --league CPBL --start-year 2010 --end-year 2026
  實際來源：資料庫中的 CPBL BattingStat 與 PitchingStat

注意：
- 這支指令不會爬外部網站，只會使用目前資料庫已有的年度成績。
- OPS+ 與 ERA+ 目前是依聯盟年度平均值計算，尚未加入球場因素。
- 若某一年打擊或投球基準資料不足，該年度會被略過並在執行摘要中列出。
"""

from django.core.management.base import BaseCommand

from baseball_data.ml.advanced_stats import recalculate_advanced_stats


class Command(BaseCommand):
    help = "Recalculate OPS+ and ERA+ from existing season stats."

    def add_arguments(self, parser):
        parser.add_argument(
            "--league",
            default="MLB",
            help="League code to recalculate, for example MLB or CPBL.",
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=2010,
            help="First season to recalculate.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=2026,
            help="Last season to recalculate.",
        )

    def handle(self, *args, **options):
        """
        功能：執行 OPS+ 與 ERA+ 重算。
        目的：讓資料庫中的進階數據可直接被前端與訓練模型使用。
        """
        summary = recalculate_advanced_stats(
            start_year=options["start_year"],
            end_year=options["end_year"],
            league=options["league"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Advanced stats recalculation finished: "
                f"{summary['batting_updated']} batting rows, "
                f"{summary['pitching_updated']} pitching rows."
            )
        )
        if summary["skipped_batting_seasons"] or summary["skipped_pitching_seasons"]:
            self.stdout.write(
                self.style.WARNING(
                    "Skipped seasons without enough baseline data: "
                    f"batting={summary['skipped_batting_seasons']}, "
                    f"pitching={summary['skipped_pitching_seasons']}."
                )
            )
