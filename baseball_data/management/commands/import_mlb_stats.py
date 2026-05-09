"""
Django command: import_mlb_stats

用途：
匯入 MLB 年度打擊、投球、守備成績到 BattingStat、PitchingStat、
FieldingStat。這些年度表現資料會作為合約薪資預測模型的特徵資料。

使用方式：
python manage.py import_mlb_stats --start-year 2020
python manage.py import_mlb_stats --start-year 2020 --end-year 2023
python manage.py import_mlb_stats --start-year 2020 --stat batting
python manage.py import_mlb_stats --start-year 2020 --stat pitching --stat fielding
python manage.py import_mlb_stats --start-year 2020 --limit 100
python manage.py import_mlb_stats --start-year 2020 --no-create-players

選項：
--start-year         只匯入此年份之後的成績。
--end-year           只匯入此年份之前的成績。
--stat               選擇 batting、pitching、fielding，可重複傳入；預設全匯。
--limit              每種 stat 最多匯入幾筆原始列，適合測試。
--no-create-players  遇到不存在的球員時略過，不自動建立 Player。
"""

import argparse

from django.core.management.base import BaseCommand

from baseball_data.crawler.fetch_mlb_stats import STAT_TYPES, import_mlb_stats


class Command(BaseCommand):
    help = "匯入 MLB 年度打擊、投球、守備成績。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_mlb_stats --start-year 2020\n"
            "  python manage.py import_mlb_stats --start-year 2020 --end-year 2023\n"
            "  python manage.py import_mlb_stats --start-year 2020 --stat batting\n"
            "  python manage.py import_mlb_stats --start-year 2020 --stat pitching --stat fielding\n"
            "  python manage.py import_mlb_stats --start-year 2020 --limit 100\n"
            "  python manage.py import_mlb_stats --start-year 2020 --no-create-players"
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=None,
            help="Import stats from this season onward.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=None,
            help="Import stats through this season.",
        )
        parser.add_argument(
            "--stat",
            action="append",
            choices=sorted(STAT_TYPES),
            default=None,
            help="Stat table to import. Can be passed multiple times. Defaults to all.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit source rows per selected stat table for testing.",
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip stat rows when the referenced MLB player is not already in Player.",
        )

    def handle(self, *args, **options):
        summary = import_mlb_stats(
            start_year=options["start_year"],
            end_year=options["end_year"],
            stat_types=options["stat"],
            limit=options["limit"],
            create_missing_players=not options["no_create_players"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "MLB stats import finished: "
                f"batting {summary['batting']['rows']} rows "
                f"({summary['batting']['created']} created, {summary['batting']['updated']} updated), "
                f"pitching {summary['pitching']['rows']} rows "
                f"({summary['pitching']['created']} created, {summary['pitching']['updated']} updated), "
                f"fielding {summary['fielding']['rows']} rows "
                f"({summary['fielding']['created']} created, {summary['fielding']['updated']} updated), "
                f"players created "
                f"{summary['batting']['players_created'] + summary['pitching']['players_created'] + summary['fielding']['players_created']}, "
                f"skipped "
                f"{summary['batting']['skipped'] + summary['pitching']['skipped'] + summary['fielding']['skipped']}."
            )
        )
