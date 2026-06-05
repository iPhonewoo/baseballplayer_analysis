"""
Django command：匯入 CPBL 球員與年度成績。

用途：
- 呼叫 baseball_data.crawler.fetch_cpbl_players 的 CPBL 官網爬蟲。
- 可匯入全部球隊或指定球隊。
- 搭配 --with-stats 時會同步寫入打擊、投球與守備年度成績。

常用操作：
- 匯入全部 CPBL 球員：
  python manage.py import_cpbl_players
- 匯入指定球隊：
  python manage.py import_cpbl_players --team 中信兄弟
- 匯入指定球隊與成績：
  python manage.py import_cpbl_players --team 中信兄弟 --with-stats --sleep 1.0

注意：
- --kind-code 預設 A，代表一軍例行賽。
- 大量匯入時建議提高 --sleep。
"""

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_cpbl_players import CPBL_TEAM_URLS, import_cpbl_players


class Command(BaseCommand):
    help = "Import CPBL players from cpbl.com.tw."

    def add_arguments(self, parser):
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
