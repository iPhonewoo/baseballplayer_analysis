"""
Django command: import_mlb_players

用途：
從 Lahman/Rdatasets CSV 匯入 MLB 球員基本資料。底層邏輯在
baseball_data.crawler.fetch_mlb_players。

使用方式：
python manage.py import_mlb_players
python manage.py import_mlb_players --since-year 2020
python manage.py import_mlb_players --since-year 2015 --limit 50
python manage.py import_mlb_players --all

選項：
--since-year  匯入 finalGame 在該年份之後的球員，預設 2020。
--all         匯入 Lahman People 表中的所有球員。
--limit       限制筆數，適合測試。
"""

import argparse

from django.core.management.base import BaseCommand

from baseball_data.crawler.fetch_mlb_players import import_mlb_players


class Command(BaseCommand):
    help = "從 Lahman CSV 匯入 MLB 球員基本資料。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_mlb_players\n"
            "  python manage.py import_mlb_players --since-year 2020\n"
            "  python manage.py import_mlb_players --since-year 2015 --limit 50\n"
            "  python manage.py import_mlb_players --all"
        )
        parser.add_argument(
            "--since-year",
            type=int,
            default=2020,
            help="Import players whose final MLB season is this year or later.",
        )
        parser.add_argument(
            "--all",
            action="store_true",
            help="Import every player in the Lahman People table.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit rows for testing.",
        )

    def handle(self, *args, **options):
        since_year = None if options["all"] else options["since_year"]
        summary = import_mlb_players(
            since_year=since_year,
            limit=options["limit"],
        )
        self.stdout.write(
            self.style.SUCCESS(
                "MLB import finished: "
                f"{summary['players']} players, "
                f"{summary['created']} created, "
                f"{summary['updated']} updated."
            )
        )
