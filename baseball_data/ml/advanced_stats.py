"""
Advanced stat recalculation helpers.

Usage:
- Imported by management commands after MLB stats are loaded.
- Can be run manually through:
  python manage.py recalculate_advanced_stats --start-year 2010 --end-year 2026

Notes:
- OPS+ and ERA+ are normally park-adjusted. This project currently does not store
  park factors, so these helpers calculate league-adjusted versions from the
  stats already stored in the database.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db.models import Sum

from baseball_data.models import BattingStat, PitchingStat


ONE = Decimal("1")
HUNDRED = Decimal("100")


@dataclass(frozen=True)
class BattingLeagueBaseline:
    season: int
    obp: Decimal
    slg: Decimal


@dataclass(frozen=True)
class PitchingLeagueBaseline:
    season: int
    era: Decimal


def calculate_ops_plus(
    obp: Decimal | int | float | str | None,
    slg: Decimal | int | float | str | None,
    league_obp: Decimal | int | float | str | None,
    league_slg: Decimal | int | float | str | None,
) -> int:
    """
    功能：依 OPS+ 公式計算打者相對聯盟平均的攻擊指標。
    目的：StatsAPI 不直接提供 OPS+，因此以現有 OBP/SLG 與聯盟平均補足。
    """
    player_obp = _to_decimal(obp)
    player_slg = _to_decimal(slg)
    lg_obp = _to_decimal(league_obp)
    lg_slg = _to_decimal(league_slg)
    if lg_obp <= 0 or lg_slg <= 0:
        return 0

    value = HUNDRED * ((player_obp / lg_obp) + (player_slg / lg_slg) - ONE)
    return _round_decimal_to_int(value)


def calculate_era_plus(
    era: Decimal | int | float | str | None,
    league_era: Decimal | int | float | str | None,
) -> int:
    """
    功能：依 ERA+ 公式計算投手相對聯盟平均的失分抑制能力。
    目的：StatsAPI 不直接提供 ERA+，因此以現有 ERA 與聯盟平均補足。
    """
    player_era = _to_decimal(era)
    lg_era = _to_decimal(league_era)
    if player_era <= 0 or lg_era <= 0:
        return 0

    value = HUNDRED * (lg_era / player_era)
    return _round_decimal_to_int(value)


def recalculate_advanced_stats(
    start_year: int = 2010,
    end_year: int = 2026,
    league: str = "MLB",
) -> dict:
    """
    功能：批次重算指定年度範圍內的 OPS+ 與 ERA+。
    目的：讓既有資料與未來重新匯入的資料都能補上可訓練的進階數據。
    """
    summary = {
        "league": league,
        "start_year": start_year,
        "end_year": end_year,
        "batting_updated": 0,
        "pitching_updated": 0,
        "batting_seasons": 0,
        "pitching_seasons": 0,
        "skipped_batting_seasons": [],
        "skipped_pitching_seasons": [],
    }

    for season in range(start_year, end_year + 1):
        batting_baseline = get_batting_league_baseline(season, league=league)
        if batting_baseline:
            updated = _update_batting_ops_plus(season, league, batting_baseline)
            summary["batting_updated"] += updated
            summary["batting_seasons"] += 1
        else:
            summary["skipped_batting_seasons"].append(season)

        pitching_baseline = get_pitching_league_baseline(season, league=league)
        if pitching_baseline:
            updated = _update_pitching_era_plus(season, league, pitching_baseline)
            summary["pitching_updated"] += updated
            summary["pitching_seasons"] += 1
        else:
            summary["skipped_pitching_seasons"].append(season)

    return summary


def get_batting_league_baseline(
    season: int,
    league: str = "MLB",
) -> BattingLeagueBaseline | None:
    """
    功能：計算指定年度聯盟 OBP 與 SLG。
    目的：提供 OPS+ 的聯盟平均基準。
    """
    queryset = BattingStat.objects.filter(season=season, player__league=league)
    queryset = _prefer_non_total_rows(queryset)
    totals = queryset.aggregate(
        hits=Sum("hits"),
        walks=Sum("walks"),
        hit_by_pitch=Sum("hit_by_pitch"),
        at_bats=Sum("at_bats"),
        sacrifice_fly=Sum("sacrifice_fly"),
        total_bases=Sum("total_bases"),
    )

    hits = _to_decimal(totals["hits"])
    walks = _to_decimal(totals["walks"])
    hit_by_pitch = _to_decimal(totals["hit_by_pitch"])
    at_bats = _to_decimal(totals["at_bats"])
    sacrifice_fly = _to_decimal(totals["sacrifice_fly"])
    total_bases = _to_decimal(totals["total_bases"])

    obp_denominator = at_bats + walks + hit_by_pitch + sacrifice_fly
    slg_denominator = at_bats
    if obp_denominator <= 0 or slg_denominator <= 0:
        return None

    return BattingLeagueBaseline(
        season=season,
        obp=(hits + walks + hit_by_pitch) / obp_denominator,
        slg=total_bases / slg_denominator,
    )


def get_pitching_league_baseline(
    season: int,
    league: str = "MLB",
) -> PitchingLeagueBaseline | None:
    """
    功能：計算指定年度聯盟 ERA。
    目的：提供 ERA+ 的聯盟平均基準。
    """
    queryset = PitchingStat.objects.filter(season=season, player__league=league)
    queryset = _prefer_non_total_rows(queryset)
    earned_runs = 0
    outs = 0

    for stat in queryset.only("earned_runs", "innings_pitched"):
        earned_runs += stat.earned_runs
        outs += _innings_to_outs(stat.innings_pitched)

    if earned_runs < 0 or outs <= 0:
        return None

    league_era = Decimal(earned_runs * 27) / Decimal(outs)
    return PitchingLeagueBaseline(season=season, era=league_era)


def _update_batting_ops_plus(
    season: int,
    league: str,
    baseline: BattingLeagueBaseline,
) -> int:
    rows = list(BattingStat.objects.filter(season=season, player__league=league))
    for row in rows:
        row.ops_plus = calculate_ops_plus(row.obp, row.slg, baseline.obp, baseline.slg)
    BattingStat.objects.bulk_update(rows, ["ops_plus"], batch_size=1000)
    return len(rows)


def _update_pitching_era_plus(
    season: int,
    league: str,
    baseline: PitchingLeagueBaseline,
) -> int:
    rows = list(PitchingStat.objects.filter(season=season, player__league=league))
    for row in rows:
        row.era_plus = calculate_era_plus(row.era, baseline.era)
    PitchingStat.objects.bulk_update(rows, ["era_plus"], batch_size=1000)
    return len(rows)


def _prefer_non_total_rows(queryset):
    non_total = queryset.exclude(team_no__iexact="TOT")
    if non_total.exists():
        return non_total
    return queryset


def _to_decimal(value) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")


def _round_decimal_to_int(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _innings_to_outs(value) -> int:
    """
    功能：將棒球局數格式轉成出局數。
    目的：MLB 的 5.1 代表 5 又 1/3 局，不是十進位 5.1 局。
    """
    innings = _to_decimal(value)
    if innings <= 0:
        return 0

    whole = int(innings)
    fractional_digit = int((innings - Decimal(whole)) * Decimal("10"))
    if fractional_digit not in {0, 1, 2}:
        return int(innings * Decimal("3"))
    return whole * 3 + fractional_digit
