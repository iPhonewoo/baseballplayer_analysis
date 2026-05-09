"""
Django command: repair_mlb_nationalities

用途：
修復 MLB 球員國籍為 Unknown 的資料。命令會找出有 reference_url 的球員，
重新讀取 Baseball-Reference 頁面並解析出生國家。

使用方式：
python manage.py repair_mlb_nationalities
python manage.py repair_mlb_nationalities --limit 20
python manage.py repair_mlb_nationalities --limit 20 --sleep 1.5

選項：
--limit  限制修復球員數，適合先小批測試。
--sleep  每位球員請求間隔秒數，避免過度密集請求。
"""

import argparse

from django.core.management.base import BaseCommand

from baseball_data.crawler.repair_mlb_nationality import repair_unknown_nationalities


class Command(BaseCommand):
    help = "重新讀取 Baseball-Reference，修復 MLB 球員 Unknown 國籍。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py repair_mlb_nationalities\n"
            "  python manage.py repair_mlb_nationalities --limit 20\n"
            "  python manage.py repair_mlb_nationalities --limit 20 --sleep 1.5"
        )
        """
        功能：定義修補 MLB 國籍指令可接受的參數。
        目的：讓使用者限制修補筆數並控制每次請求的等待時間。
        """
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit number of players to repair (for testing).",
        )
        parser.add_argument(
            "--sleep",
            type=float,
            default=1.0,
            help="Sleep seconds between requests (polite crawling).",
        )

    def handle(self, *args, **options):
        """
        功能：執行 MLB 國籍修補指令。
        目的：讀取命令列參數、呼叫修補流程，並回報完成筆數。
        """
        limit = options["limit"]
        sleep_seconds = options["sleep"]

        self.stdout.write("🔧 Start repairing Unknown nationalities...")
        fixed = repair_unknown_nationalities(limit=limit, sleep_seconds=sleep_seconds)
        self.stdout.write(self.style.SUCCESS(f"Done. Fixed: {fixed}"))
