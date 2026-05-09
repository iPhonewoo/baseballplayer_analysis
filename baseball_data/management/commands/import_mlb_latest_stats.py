"""
Django command: import_mlb_latest_stats

說明:
從 MLB Stats API 匯入最新年度打擊、投球、守備成績，補足 Lahman/Rdatasets
尚未更新到最新球季的問題。

執行方式:
python manage.py import_mlb_latest_stats
python manage.py import_mlb_latest_stats --season 2026
python manage.py import_mlb_latest_stats --season 2026 --stat batting
python manage.py import_mlb_latest_stats --season 2026 --stat pitching --stat fielding --limit 100
python manage.py import_mlb_latest_stats --season 2026 --no-create-players
"""

import argparse

from django.core.management.base import BaseCommand, CommandError

from baseball_data.crawler.fetch_mlb_latest import STAT_TYPES, current_mlb_season, import_mlb_latest_stats


class Command(BaseCommand):
    help = "從 MLB Stats API 匯入最新年度打擊、投球、守備成績。"

    def add_arguments(self, parser):
        parser.formatter_class = argparse.RawTextHelpFormatter
        parser.epilog = (
            "Examples:\n"
            "  python manage.py import_mlb_latest_stats\n"
            "  python manage.py import_mlb_latest_stats --season 2026\n"
            "  python manage.py import_mlb_latest_stats --season 2026 --stat batting\n"
            "  python manage.py import_mlb_latest_stats --season 2026 --stat pitching --stat fielding --limit 100\n"
            "  python manage.py import_mlb_latest_stats --season 2026 --no-create-players"
        )
        parser.add_argument(
            "--season",
            type=int,
            default=current_mlb_season(),
            help="MLB season to import. Defaults to the current calendar year.",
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
            help="Limit imported API splits per selected stat table for testing.",
        )
        parser.add_argument(
            "--no-create-players",
            action="store_true",
            help="Skip stat rows when the referenced MLB player is not already in Player.",
        )

    def handle(self, *args, **options):
        try:
            summary = import_mlb_latest_stats(
                season=options["season"],
                stat_types=options["stat"],
                limit=options["limit"],
                create_missing_players=not options["no_create_players"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "MLB latest stats import finished: "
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
