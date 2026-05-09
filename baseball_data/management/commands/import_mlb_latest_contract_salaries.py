from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_mlb_latest import (
    SALARY_KINDS,
    current_mlb_season,
    import_mlb_latest_contract_salaries_range,
)


class Command(BaseCommand):
    """
    說明:
    從 Spotrac MLB salary rankings 匯入球員合約年薪。預設 salary-kind=aav，代表
    average annual value，適合作為「平均年薪」或「合約年薪」欄位使用。

    執行方式:
    python manage.py import_mlb_latest_contract_salaries --start-year 2000 --end-year 2026 --salary-kind aav
    python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind base
    python manage.py import_mlb_latest_contract_salaries --start-year 2000 --end-year 2026 --no-create-players
    """
    help = "Import MLB contract salary rankings from Spotrac for one season or a year range."

    def add_arguments(self, parser):
        parser.add_argument(
            "--season",
            type=int,
            default=current_mlb_season(),
            help="Single season to import, or the default end year when --start-year is used.",
        )
        parser.add_argument(
            "--start-year",
            type=int,
            help="First season to import, inclusive. Use with --end-year for a range.",
        )
        parser.add_argument(
            "--end-year",
            type=int,
            help="Last season to import, inclusive. Defaults to --season when omitted.",
        )
        parser.add_argument(
            "--salary-kind",
            choices=sorted(SALARY_KINDS),
            default="aav",
            help="Spotrac ranking column to import. aav means average annual contract value.",
        )
        parser.add_argument(
            "--source-url",
            help="Override the Spotrac URL for a single-season import only.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            help="Limit imported rows per season. Useful for smoke tests.",
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip salaries for players not already in the database.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_mlb_latest_contract_salaries_range(
                season=options["season"],
                start_year=options.get("start_year"),
                end_year=options.get("end_year"),
                salary_kind=options["salary_kind"],
                source_url=options.get("source_url"),
                limit=options.get("limit"),
                create_missing_players=not options["no_create_players"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        seasons = summary.get("seasons", [options["season"]])
        first_season = seasons[0]
        last_season = seasons[-1]
        self.stdout.write(
            self.style.SUCCESS(
                "MLB latest contract salary import finished: "
                f"seasons {first_season}-{last_season}, "
                f"{summary['rows']} rows, {summary['created']} created, "
                f"{summary['updated']} updated, "
                f"{summary['players_created']} players created, "
                f"{summary['skipped']} skipped."
            )
        )
