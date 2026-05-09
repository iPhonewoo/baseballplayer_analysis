"""
Django command: import_cpbl_players

用途：
匯入 CPBL 球員名單，可選擇同時匯入打擊、投球、守備成績。底層邏輯在
baseball_data.crawler.fetch_cpbl_players。

使用方式：
python manage.py import_cpbl_players
python manage.py import_cpbl_players --team 台鋼雄鷹
python manage.py import_cpbl_players --team 台鋼雄鷹 --team 中信兄弟
python manage.py import_cpbl_players --with-stats
python manage.py import_cpbl_players --team 台鋼雄鷹 --with-stats --sleep 0.5
python manage.py import_cpbl_players --with-stats --kind-code A

選項：
--team        指定球隊，可重複傳入。
--sleep       每隊之間等待秒數，避免過度密集請求。
--with-stats  同時匯入三類成績。
--kind-code   CPBL API 的成績類型代碼，預設 A。
"""

import argparse

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_cpbl_players import CPBL_TEAM_URLS, import_cpbl_players


class Command(BaseCommand):
    help = "匯入 CPBL 球員名單，可選擇同時匯入打擊、投球、守備成績。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_cpbl_players\n"
            "  python manage.py import_cpbl_players --team 台鋼雄鷹\n"
            "  python manage.py import_cpbl_players --team 台鋼雄鷹 --with-stats --sleep 0.5\n"
            "  python manage.py import_cpbl_players --with-stats --kind-code A"
        )
        """
        功能：定義匯入 CPBL 球員指令可接受的參數。
        目的：讓使用者可以選擇單一球隊、調整爬取間隔，並決定是否同步匯入成績。
        """
        parser.add_argument(
            "--team",
            action="append",
            choices=sorted(CPBL_TEAM_URLS.keys()),
            help="Import only the selected CPBL team. Can be passed multiple times.",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=0.3,
            help="Seconds to sleep between team requests.",
        )
        parser.add_argument(
            "--with-stats",
            action="store_true",
            help="Also import batting, pitching, and fielding stats for each player.",
        )
        parser.add_argument(
            "--kind-code",
            default="A",
            help="CPBL stat kind code. A means first-team regular season stats.",
        )

    def handle(self, *args, **options):
        """
        功能：執行 CPBL 球員匯入指令。
        目的：讀取命令列參數、呼叫球員與成績匯入流程，並輸出執行結果。
        """
        team_names = options["team"]
        if team_names:
            unknown = set(team_names) - set(CPBL_TEAM_URLS)
            if unknown:
                raise CommandError(f"Unknown CPBL team(s): {', '.join(sorted(unknown))}")

        summary = import_cpbl_players(
            team_names=team_names,
            sleep_seconds=options["sleep"],
            include_stats=options["with_stats"],
            kind_code=options["kind_code"],
        )

        self.stdout.write(
            self.style.SUCCESS(
                "CPBL import finished: "
                f"{summary['players']} players, "
                f"{summary['created']} created, "
                f"{summary['updated']} updated, "
                f"{summary['teams']} teams, "
                f"{summary['batting_stats']} batting rows, "
                f"{summary['pitching_stats']} pitching rows, "
                f"{summary['fielding_stats']} fielding rows."
            )
        )
