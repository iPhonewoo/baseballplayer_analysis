"""
Django command: import_mlb_latest_contract_salaries

說明:
從 Spotrac MLB salary rankings 匯入最新合約平均年薪或年度 base salary，
補足 Lahman Salaries.csv 只到 2016 年的限制。

執行方式:
python manage.py import_mlb_latest_contract_salaries
python manage.py import_mlb_latest_contract_salaries --season 2026
python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind aav
python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind base --limit 100
python manage.py import_mlb_latest_contract_salaries --season 2026 --no-create-players
"""

import argparse

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_mlb_latest import (
    SALARY_KINDS,
    current_mlb_season,
    import_mlb_latest_contract_salaries,
)


class Command(BaseCommand):
    help = "從 Spotrac 匯入最新 MLB 合約年薪資料。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_mlb_latest_contract_salaries\n"
            "  python manage.py import_mlb_latest_contract_salaries --season 2026\n"
            "  python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind aav\n"
            "  python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind base --limit 100\n"
            "  python manage.py import_mlb_latest_contract_salaries --season 2026 --no-create-players"
        )
        parser.add_argument(
            "--season",
            type=int,
            default=current_mlb_season(),
            help="Salary season to import. Defaults to the current calendar year.",
        )
        parser.add_argument(
            "--salary-kind",
            choices=sorted(SALARY_KINDS),
            default="aav",
            help="aav imports contract average; base imports base salary.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=None,
            help="Limit imported salary rows for testing.",
        )
        parser.add_argument(
            "--source-url",
            default=None,
            help="Override the generated Spotrac rankings URL.",
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip salary rows when the referenced MLB player is not already in Player.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_mlb_latest_contract_salaries(
                season=options["season"],
                salary_kind=options["salary_kind"],
                limit=options["limit"],
                create_missing_players=not options["no_create_players"],
                source_url=options["source_url"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "MLB latest salary import finished: "
                f"{summary['rows']} rows, "
                f"{summary['created']} created, "
                f"{summary['updated']} updated, "
                f"{summary['players_created']} players created, "
                f"{summary['skipped']} skipped."
            )
        )
