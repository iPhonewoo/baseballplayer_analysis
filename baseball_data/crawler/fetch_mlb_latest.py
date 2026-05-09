"""
MLB latest data crawler.

說明:
從 MLB Stats API 匯入 2000~2026 等年度區間的打擊、投球、守備成績，並從
Spotrac MLB salary rankings 匯入同年度區間的合約平均年薪或年度 base salary。

執行方式:
python manage.py import_mlb_latest_stats --start-year 2000 --end-year 2026
python manage.py import_mlb_latest_stats --season 2026 --stat-type batting --limit 100
python manage.py import_mlb_latest_contract_salaries --start-year 2000 --end-year 2026 --salary-kind aav
python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind base --limit 100
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from baseball_data.models import BattingStat, ContractSalary, FieldingStat, Nationality, PitchingStat, Player, Team


MLB_STATS_API_URL = "https://statsapi.mlb.com/api/v1/stats"
MLB_PLAYER_URL = "https://www.mlb.com/player/{player_id}"
SPOTRAC_RANKING_URL = "https://www.spotrac.com/mlb/rankings/player/_/year/{season}/sort/{sort_key}"

STAT_TYPES = {"batting", "pitching", "fielding"}
STAT_GROUPS = {
    "batting": "hitting",
    "pitching": "pitching",
    "fielding": "fielding",
}
SALARY_KINDS = {
    "aav": ("contract_average", "spotrac_contract_average"),
    "base": ("cap_base", "spotrac_base_salary"),
}

MLB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

POSITION_ALIASES = {
    "P": "P",
    "SP": "P",
    "RP": "P",
    "C": "C",
    "1B": "1B",
    "2B": "2B",
    "3B": "3B",
    "SS": "SS",
    "LF": "LF",
    "CF": "CF",
    "RF": "RF",
    "DH": "DH",
    "OF": "OF",
    "IF": "IF",
}

TEAM_ABBR_NAMES = {
    "ARI": "Arizona Diamondbacks",
    "ATL": "Atlanta Braves",
    "BAL": "Baltimore Orioles",
    "BOS": "Boston Red Sox",
    "CHC": "Chicago Cubs",
    "CIN": "Cincinnati Reds",
    "CLE": "Cleveland Guardians",
    "COL": "Colorado Rockies",
    "CWS": "Chicago White Sox",
    "DET": "Detroit Tigers",
    "HOU": "Houston Astros",
    "KC": "Kansas City Royals",
    "LAA": "Los Angeles Angels",
    "LAD": "Los Angeles Dodgers",
    "MIA": "Miami Marlins",
    "MIL": "Milwaukee Brewers",
    "MIN": "Minnesota Twins",
    "NYM": "New York Mets",
    "NYY": "New York Yankees",
    "OAK": "Oakland Athletics",
    "ATH": "Athletics",
    "PHI": "Philadelphia Phillies",
    "PIT": "Pittsburgh Pirates",
    "SD": "San Diego Padres",
    "SEA": "Seattle Mariners",
    "SF": "San Francisco Giants",
    "STL": "St. Louis Cardinals",
    "TB": "Tampa Bay Rays",
    "TEX": "Texas Rangers",
    "TOR": "Toronto Blue Jays",
    "WSH": "Washington Nationals",
}


def current_mlb_season() -> int:
    return date.today().year


def resolve_seasons(
    *,
    season: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
) -> list[int]:
    if start_year is None and end_year is None:
        return [season or current_mlb_season()]

    if start_year is None:
        start = season or end_year or current_mlb_season()
    else:
        start = start_year

    if end_year is None:
        end = season or current_mlb_season()
    else:
        end = end_year

    if start > end:
        raise ValueError(f"start year {start} cannot be greater than end year {end}")

    return list(range(start, end + 1))


def empty_latest_stats_summary() -> dict[str, dict[str, int]]:
    return {
        stat_type: {
            "rows": 0,
            "created": 0,
            "updated": 0,
            "players_created": 0,
            "skipped": 0,
        }
        for stat_type in STAT_TYPES
    }


def merge_latest_stats_summary(
    target: dict[str, dict[str, int]],
    source: dict[str, dict[str, int]],
) -> None:
    for stat_type in STAT_TYPES:
        source_item = source.get(stat_type, {})
        target_item = target.setdefault(
            stat_type,
            {
                "rows": 0,
                "created": 0,
                "updated": 0,
                "players_created": 0,
                "skipped": 0,
            },
        )
        for key in ("rows", "created", "updated", "players_created", "skipped"):
            target_item[key] += source_item.get(key, 0)


def empty_latest_contract_summary() -> dict[str, int]:
    return {
        "rows": 0,
        "created": 0,
        "updated": 0,
        "players_created": 0,
        "skipped": 0,
    }


def merge_latest_contract_summary(
    target: dict[str, int],
    source: dict[str, int],
) -> None:
    for key in ("rows", "created", "updated", "players_created", "skipped"):
        target[key] += source.get(key, 0)


def import_mlb_latest_stats_range(
    *,
    season: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    stat_types: Sequence[str] | None = None,
    limit: int | None = None,
    create_missing_players: bool = True,
) -> dict[str, object]:
    """
    說明:
    依年度區間匯入 MLB Stats API 的球員成績。若沒有傳入 start_year/end_year，
    會維持原本單一 season 的行為。limit 會套用在每個年度、每個 stat type。

    執行方式:
    python manage.py import_mlb_latest_stats --start-year 2000 --end-year 2026
    python manage.py import_mlb_latest_stats --season 2026 --stat-type batting
    """
    seasons = resolve_seasons(
        season=season,
        start_year=start_year,
        end_year=end_year,
    )
    summary = empty_latest_stats_summary()
    summary["seasons"] = seasons

    for selected_season in seasons:
        season_summary = import_mlb_latest_stats(
            season=selected_season,
            stat_types=stat_types,
            limit=limit,
            create_missing_players=create_missing_players,
        )
        merge_latest_stats_summary(summary, season_summary)

    return summary


def import_mlb_latest_stats(
    season: int | None = None,
    stat_types: list[str] | None = None,
    limit: int | None = None,
    create_missing_players: bool = True,
) -> dict:
    season = season or current_mlb_season()
    selected_stats = set(stat_types or STAT_TYPES)
    unknown_stats = selected_stats - STAT_TYPES
    if unknown_stats:
        raise ValueError(f"Unknown MLB stat type(s): {', '.join(sorted(unknown_stats))}")

    session = requests.Session()
    session.headers.update(MLB_HEADERS)
    summary = {
        "batting": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
        "pitching": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
        "fielding": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
    }

    if "batting" in selected_stats:
        summary["batting"] = import_mlb_api_batting_stats(
            fetch_mlb_api_stat_splits("batting", season, session)[:limit],
            create_missing_players=create_missing_players,
        )
    if "pitching" in selected_stats:
        summary["pitching"] = import_mlb_api_pitching_stats(
            fetch_mlb_api_stat_splits("pitching", season, session)[:limit],
            create_missing_players=create_missing_players,
        )
    if "fielding" in selected_stats:
        summary["fielding"] = import_mlb_api_fielding_stats(
            fetch_mlb_api_stat_splits("fielding", season, session)[:limit],
            create_missing_players=create_missing_players,
        )

    return summary


def fetch_mlb_api_stat_splits(stat_type: str, season: int, session: requests.Session) -> list[dict]:
    response = session.get(
        MLB_STATS_API_URL,
        params={
            "stats": "season",
            "group": STAT_GROUPS[stat_type],
            "season": season,
            "playerPool": "ALL",
            "sportIds": 1,
            "limit": 5000,
        },
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    return data.get("stats", [{}])[0].get("splits", [])


def import_mlb_api_batting_stats(
    splits: list[dict],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}
    for split in splits:
        player, player_created = get_or_create_mlb_api_player(split, create_missing_players)
        if player_created:
            summary["players_created"] += 1
        if not player:
            summary["skipped"] += 1
            continue

        stat = split.get("stat", {})
        team = split.get("team", {})
        season = to_int(split.get("season"))
        team_no = str(team.get("id") or "")
        if not season or not team_no:
            summary["skipped"] += 1
            continue

        hits = to_int(stat.get("hits"))
        doubles = to_int(stat.get("doubles"))
        triples = to_int(stat.get("triples"))
        homers = to_int(stat.get("homeRuns"))
        singles = max(hits - doubles - triples - homers, 0)
        _, created = BattingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            defaults={
                "team_name": team.get("name", ""),
                "games": to_int(stat.get("gamesPlayed")),
                "plate_appearances": to_int(stat.get("plateAppearances")),
                "at_bats": to_int(stat.get("atBats")),
                "runs": to_int(stat.get("runs")),
                "hits": hits,
                "single": singles,
                "double": doubles,
                "triple": triples,
                "hrs": homers,
                "total_bases": to_int(stat.get("totalBases")),
                "rbi": to_int(stat.get("rbi")),
                "walks": to_int(stat.get("baseOnBalls")),
                "k": to_int(stat.get("strikeOuts")),
                "hit_by_pitch": to_int(stat.get("hitByPitch")),
                "sacrifice_hit": to_int(stat.get("sacBunts")),
                "sacrifice_fly": to_int(stat.get("sacFlies")),
                "stolen_bases": to_int(stat.get("stolenBases")),
                "caught_stealing": to_int(stat.get("caughtStealing")),
                "ground_into_double_play": to_int(stat.get("groundIntoDoublePlay")),
                "goao": to_decimal(stat.get("groundOutsToAirouts")),
                "ops": to_decimal(stat.get("ops")),
                "avg": to_decimal(stat.get("avg")),
                "obp": to_decimal(stat.get("obp")),
                "slg": to_decimal(stat.get("slg")),
                "raw_data": {"source": "MLB Stats API hitting", "split": split},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1
    return summary


def import_mlb_api_pitching_stats(
    splits: list[dict],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}
    for split in splits:
        player, player_created = get_or_create_mlb_api_player(split, create_missing_players)
        if player_created:
            summary["players_created"] += 1
        if not player:
            summary["skipped"] += 1
            continue

        stat = split.get("stat", {})
        team = split.get("team", {})
        season = to_int(split.get("season"))
        team_no = str(team.get("id") or "")
        games = to_int(stat.get("gamesPitched") or stat.get("gamesPlayed"))
        starts = to_int(stat.get("gamesStarted"))
        if not season or not team_no:
            summary["skipped"] += 1
            continue

        _, created = PitchingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            defaults={
                "team_name": team.get("name", ""),
                "games": games,
                "starts": starts,
                "relief_appearances": max(games - starts, 0),
                "complete_games": to_int(stat.get("completeGames")),
                "shutouts": to_int(stat.get("shutouts")),
                "wins": to_int(stat.get("wins")),
                "loses": to_int(stat.get("losses")),
                "saves": to_int(stat.get("saves")),
                "blown_saves": to_int(stat.get("blownSaves")),
                "holds": to_int(stat.get("holds")),
                "innings_pitched": to_decimal(stat.get("inningsPitched"), "0.0"),
                "batters_faced": to_int(stat.get("battersFaced")),
                "pitch_count": to_int(stat.get("numberOfPitches")),
                "hits_allowed": to_int(stat.get("hits")),
                "homeruns_allowed": to_int(stat.get("homeRuns")),
                "k": to_int(stat.get("strikeOuts")),
                "walks": to_int(stat.get("baseOnBalls")),
                "intentional_walks": to_int(stat.get("intentionalWalks")),
                "hit_by_pitch": to_int(stat.get("hitBatsmen") or stat.get("hitByPitch")),
                "wild_pitches": to_int(stat.get("wildPitches")),
                "balks": to_int(stat.get("balks")),
                "runs": to_int(stat.get("runs")),
                "earned_runs": to_int(stat.get("earnedRuns")),
                "era": to_decimal(stat.get("era")),
                "whip": to_decimal(stat.get("whip")),
                "avg_allowed": to_decimal(stat.get("avg")),
                "raw_data": {"source": "MLB Stats API pitching", "split": split},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1
    return summary


def import_mlb_api_fielding_stats(
    splits: list[dict],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}
    for split in splits:
        player, player_created = get_or_create_mlb_api_player(split, create_missing_players)
        if player_created:
            summary["players_created"] += 1
        if not player:
            summary["skipped"] += 1
            continue

        stat = split.get("stat", {})
        team = split.get("team", {})
        season = to_int(split.get("season"))
        team_no = str(team.get("id") or "")
        position = normalize_position(split.get("position", {}).get("abbreviation", ""))
        if not season or not team_no or not position:
            summary["skipped"] += 1
            continue

        _, created = FieldingStat.objects.update_or_create(
            player=player,
            season=season,
            team_no=team_no,
            position=position,
            defaults={
                "team_name": team.get("name", ""),
                "games": to_int(stat.get("gamesPlayed") or stat.get("games")),
                "total_year_games": to_int(stat.get("gamesPlayed") or stat.get("games")),
                "chances": to_int(stat.get("chances")),
                "putouts": to_int(stat.get("putOuts")),
                "assists": to_int(stat.get("assists")),
                "errors": to_int(stat.get("errors")),
                "double_plays": to_int(stat.get("doublePlays")),
                "triple_plays": to_int(stat.get("triplePlays")),
                "passed_balls": to_int(stat.get("passedBalls")),
                "caught_stealing": to_int(stat.get("caughtStealing")),
                "stolen_bases_allowed": to_int(stat.get("stolenBases")),
                "caught_stealing_pct": to_decimal(stat.get("caughtStealingPercentage")),
                "fielding_pct": to_decimal(stat.get("fielding")),
                "raw_data": {"source": "MLB Stats API fielding", "split": split},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1
    return summary


def import_mlb_latest_contract_salaries_range(
    *,
    season: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    salary_kind: str = "aav",
    source_url: str | None = None,
    limit: int | None = None,
    create_missing_players: bool = True,
) -> dict[str, object]:
    """
    說明:
    依年度區間匯入 Spotrac MLB salary rankings。salary_kind='aav' 代表合約平均年薪，
    更符合「合約年薪」作為模型因變數的需求。source_url 僅適合單一年份匯入。

    執行方式:
    python manage.py import_mlb_latest_contract_salaries --start-year 2000 --end-year 2026 --salary-kind aav
    python manage.py import_mlb_latest_contract_salaries --season 2026 --salary-kind base
    """
    seasons = resolve_seasons(
        season=season,
        start_year=start_year,
        end_year=end_year,
    )
    if source_url and len(seasons) != 1:
        raise ValueError("source_url can only be used with a single season import")

    summary = empty_latest_contract_summary()
    summary["seasons"] = seasons

    for selected_season in seasons:
        season_summary = import_mlb_latest_contract_salaries(
            season=selected_season,
            salary_kind=salary_kind,
            source_url=source_url,
            limit=limit,
            create_missing_players=create_missing_players,
        )
        merge_latest_contract_summary(summary, season_summary)

    return summary


def import_mlb_latest_contract_salaries(
    season: int | None = None,
    salary_kind: str = "aav",
    limit: int | None = None,
    create_missing_players: bool = True,
    source_url: str | None = None,
) -> dict:
    season = season or current_mlb_season()
    if salary_kind not in SALARY_KINDS:
        raise ValueError(f"Unknown salary kind: {salary_kind}")

    sort_key, contract_type = SALARY_KINDS[salary_kind]
    source_url = source_url or SPOTRAC_RANKING_URL.format(season=season, sort_key=sort_key)
    session = requests.Session()
    session.headers.update(MLB_HEADERS)
    salary_rows = fetch_spotrac_salary_rows(source_url, session=session)

    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}
    for row in salary_rows[:limit]:
        player, player_created = find_or_create_spotrac_player(row, create_missing_players)
        if player_created:
            summary["players_created"] += 1
        if not player:
            summary["skipped"] += 1
            continue

        team = get_or_create_team_from_abbr(row["team_abbr"])
        _, created = ContractSalary.objects.update_or_create(
            player=player,
            season=season,
            team=team,
            defaults={
                "salary": row["salary"],
                "currency": "USD",
                "contract_type": contract_type,
                "source_url": source_url,
                "raw_data": {
                    "source": "Spotrac MLB rankings",
                    "row": {**row, "salary": str(row["salary"])},
                },
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1
    return summary


def fetch_spotrac_salary_rows(source_url: str, session: requests.Session | None = None) -> list[dict]:
    session = session or requests.Session()
    response = session.get(source_url, headers=MLB_HEADERS, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    rows = []
    seen_player_ids = set()
    for item in soup.select("li.list-group-item"):
        link = item.find("a", href=lambda href: href and "/redirect/player/" in href)
        value = item.select_one("span.medium")
        if not link or not value:
            continue
        salary = parse_money(value.get_text(" ", strip=True))
        if salary <= 0:
            continue

        player_id = link["href"].rstrip("/").split("/")[-1]
        if player_id in seen_player_ids:
            continue
        seen_player_ids.add(player_id)
        first_name, last_name = split_name(link.get_text(" ", strip=True))
        team_abbr, position = parse_spotrac_team_position(item)
        rows.append(
            {
                "spotrac_player_id": player_id,
                "first_name": first_name,
                "last_name": last_name,
                "full_name": link.get_text(" ", strip=True),
                "team_abbr": team_abbr,
                "position": position,
                "salary": salary,
                "source_player_url": urljoin(source_url, link["href"]),
            }
        )
    return rows


def get_or_create_mlb_api_player(split: dict, create_missing_players: bool) -> tuple[Player | None, bool]:
    player_data = split.get("player", {})
    player_id = player_data.get("id")
    first_name = player_data.get("firstName") or split_name(player_data.get("fullName", ""))[0]
    last_name = player_data.get("lastName") or split_name(player_data.get("fullName", ""))[1]
    if not first_name or not last_name:
        return None, False

    player_url = MLB_PLAYER_URL.format(player_id=player_id) if player_id else ""
    player = Player.objects.filter(reference_url=player_url).first() if player_url else None
    if not player:
        player = Player.objects.filter(first_name=first_name, last_name=last_name, league="MLB").first()
    if player:
        update_player_basics(player, split, player_url)
        return player, False
    if not create_missing_players:
        return None, False

    team = get_or_create_team_from_split(split)
    player = Player.objects.create(
        first_name=first_name,
        last_name=last_name,
        position=normalize_position(split.get("position", {}).get("abbreviation", "")),
        team=team,
        nationality=get_unknown_nationality(),
        reference_url=player_url or None,
        league="MLB",
    )
    return player, True


def find_or_create_spotrac_player(row: dict, create_missing_players: bool) -> tuple[Player | None, bool]:
    first_name = row["first_name"]
    last_name = row["last_name"]
    player = Player.objects.filter(first_name=first_name, last_name=last_name, league="MLB").first()
    if player:
        return player, False
    if not create_missing_players:
        return None, False
    player = Player.objects.create(
        first_name=first_name,
        last_name=last_name,
        position=normalize_position(row["position"]),
        team=get_or_create_team_from_abbr(row["team_abbr"]),
        nationality=get_unknown_nationality(),
        reference_url=row["source_player_url"],
        league="MLB",
    )
    return player, True


def update_player_basics(player: Player, split: dict, player_url: str) -> None:
    fields = []
    team = get_or_create_team_from_split(split)
    position = normalize_position(split.get("position", {}).get("abbreviation", ""))
    if team and player.team_id != team.id:
        player.team = team
        fields.append("team")
    if position and player.position != position:
        player.position = position
        fields.append("position")
    if player.league != "MLB":
        player.league = "MLB"
        fields.append("league")
    if player_url and not player.reference_url:
        player.reference_url = player_url
        fields.append("reference_url")
    if fields:
        player.save(update_fields=fields)


def get_or_create_team_from_split(split: dict) -> Team | None:
    team_data = split.get("team", {})
    name = team_data.get("name", "")
    if not name:
        return None
    team, _ = Team.objects.get_or_create(name=name)
    return team


def get_or_create_team_from_abbr(team_abbr: str) -> Team | None:
    team_abbr = (team_abbr or "").strip().upper()
    if not team_abbr:
        return None
    team_name = TEAM_ABBR_NAMES.get(team_abbr, team_abbr)
    team, _ = Team.objects.get_or_create(name=team_name)
    return team


def get_unknown_nationality() -> Nationality:
    nationality, _ = Nationality.objects.get_or_create(
        name="Unknown",
        defaults={"code": "UN"},
    )
    return nationality


def split_name(full_name: str) -> tuple[str, str]:
    parts = (full_name or "").strip().split()
    if not parts:
        return "", ""
    return parts[0], " ".join(parts[1:])


def parse_spotrac_team_position(item) -> tuple[str, str]:
    small = item.find("small")
    text = small.get_text(" ", strip=True) if small else ""
    if "," not in text:
        return text.strip().upper(), ""
    team_abbr, position = text.split(",", 1)
    return team_abbr.strip().upper(), normalize_position(position.strip().split("/")[0])


def normalize_position(value: str) -> str:
    value = (value or "").upper().strip()
    if "/" in value:
        value = value.split("/", 1)[0]
    return POSITION_ALIASES.get(value, "OF")


def parse_money(value: str) -> Decimal:
    cleaned = re.sub(r"[^0-9.]", "", value or "")
    if not cleaned:
        return Decimal("0.00")
    return Decimal(cleaned).quantize(Decimal("0.01"))


def to_int(value) -> int:
    if value in (None, "", ".---", "-.--"):
        return 0
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return 0


def to_decimal(value, places: str = "0.000") -> Decimal:
    if value in (None, "", ".---", "-.--"):
        return Decimal(places)
    try:
        return Decimal(str(value).replace(",", "")).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        return Decimal(places)
