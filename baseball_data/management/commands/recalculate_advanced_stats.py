"""
Django command：重算 MLB/CPBL 年度進階數據。

用途：
- 依資料庫中既有的年度成績計算 OPS+ 與 ERA+。
- 匯入 MLB StatsAPI 後，可用這支指令補滿進階數據欄位。

操作：
- python manage.py recalculate_advanced_stats --league MLB --start-year 2010 --end-year 2026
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
