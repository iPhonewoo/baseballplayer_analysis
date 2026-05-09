from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_mlb_latest import (
    STAT_TYPES,
    current_mlb_season,
    import_mlb_latest_stats_range,
)


class Command(BaseCommand):
    """
    說明:
    從 MLB Stats API 匯入 MLB 球員年度成績。可匯入單一年份，也可指定年度區間，
    例如 2000~2026；資料會寫入現有 BattingStats、PitchingStats、FieldingStats。

    執行方式:
    python manage.py import_mlb_latest_stats --start-year 2000 --end-year 2026
    python manage.py import_mlb_latest_stats --season 2026 --stat-type batting
    python manage.py import_mlb_latest_stats --start-year 2000 --end-year 2026 --no-create-players
    """
    help = "Import MLB stats from MLB Stats API for one season or a year range."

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
            "--stat-type",
            "--stat",
            dest="stat_type",
            action="append",
            choices=sorted(STAT_TYPES),
            help="Import only one stat type. Can be repeated. Defaults to all stat types.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            help="Limit rows per selected stat type per season. Useful for smoke tests.",
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip stats for players not already in the database.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_mlb_latest_stats_range(
                season=options["season"],
                start_year=options.get("start_year"),
                end_year=options.get("end_year"),
                stat_types=options.get("stat_type"),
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
                "MLB latest stats import finished: "
                f"seasons {first_season}-{last_season}, "
                f"batting {summary['batting']}, "
                f"pitching {summary['pitching']}, "
                f"fielding {summary['fielding']}"
            )
        )
