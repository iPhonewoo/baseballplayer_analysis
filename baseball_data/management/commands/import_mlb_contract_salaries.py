"""
Django command: import_mlb_contract_salaries

用途：
匯入 MLB 年度薪資資料到 ContractSalary，作為機器學習預測未來合約薪資的
目標欄位資料。底層邏輯在 baseball_data.crawler.fetch_mlb_contracts。

使用方式：
python manage.py import_mlb_contract_salaries
python manage.py import_mlb_contract_salaries --start-year 1985 --end-year 2016
python manage.py import_mlb_contract_salaries --start-year 2010 --limit 100
python manage.py import_mlb_contract_salaries --source-url data/mlb_salaries_2024.csv
python manage.py import_mlb_contract_salaries --source-url data/mlb_salaries_2024.csv --no-create-players

選項：
--start-year         只匯入此年份之後的薪資。
--end-year           只匯入此年份之前的薪資。
--limit              限制匯入筆數，適合測試。
--source-url         CSV URL 或本機 CSV 路徑。
--no-create-players  遇到不存在的球員時略過，不自動建立 Player。
"""

import argparse
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_mlb_contracts import (
    SALARIES_CSV_URL,
    import_mlb_contract_salaries,
)


class Command(BaseCommand):
    help = "匯入 MLB 年度薪資資料到 ContractSalary。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_mlb_contract_salaries\n"
            "  python manage.py import_mlb_contract_salaries --start-year 1985 --end-year 2016\n"
            "  python manage.py import_mlb_contract_salaries --start-year 2010 --limit 100\n"
            "  python manage.py import_mlb_contract_salaries --source-url data/mlb_salaries_2024.csv\n"
            "  python manage.py import_mlb_contract_salaries --source-url data/mlb_salaries_2024.csv --no-create-players"
        )
        parser.add_argument(
            "--start-year",
            type=int,
            default=None,
            help="Import salaries from this season onward.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            default=None,
            help="Import salaries through this season.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit imported salary rows for testing.",
        )
        parser.add_argument(
            "--source-url",
            default=SALARIES_CSV_URL,
            help=(
                "CSV URL or local path. Supports Lahman columns, or "
                "name_first/name_last/year/team/salary-style columns."
            ),
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip salary rows when the referenced MLB player is not already in Player.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_mlb_contract_salaries(
                start_year=options["start_year"],
                end_year=options["end_year"],
                limit=options["limit"],
                create_missing_players=not options["no_create_players"],
                source_url=options["source_url"],
            )
        except FileNotFoundError as exc:
            source_url = options["source_url"]
            normalized_path = Path(source_url.replace("\\", "/"))
            raise CommandError(
                f"{exc}\n"
                f"Current working directory: {Path.cwd()}\n"
                f"Expected local CSV path: {normalized_path}\n"
                "If you want to import the default Lahman salary dataset, omit --source-url:\n"
                "  python manage.py import_mlb_contract_salaries --no-create-players"
            ) from exc
        self.stdout.write(
            self.style.SUCCESS(
                "MLB salary import finished: "
                f"{summary['rows']} rows, "
                f"{summary['created']} created, "
                f"{summary['updated']} updated, "
                f"{summary['players_created']} players created, "
                f"{summary['skipped']} skipped."
            )
        )
