from django.core.management.base import BaseCommand

from baseball_data.crawler.repair_mlb_nationality import repair_unknown_nationalities


class Command(BaseCommand):
    help = "Repair MLB players with nationality=Unknown by refetching Baseball-Reference."

    def add_arguments(self, parser):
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
