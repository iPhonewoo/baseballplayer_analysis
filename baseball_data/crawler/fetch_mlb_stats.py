"""
MLB 年度比賽成績匯入 crawler。

用途：
從 Lahman/Rdatasets 的 Batting.csv、Pitching.csv、Fielding.csv 讀取 MLB
年度成績，寫入既有的 BattingStat、PitchingStat、FieldingStat。這些資料會
成為後續用機器學習預測未來合約薪資的主要特徵來源。

主要執行方式：
python manage.py import_mlb_stats --start-year 2020
python manage.py import_mlb_stats --start-year 2020 --stat batting
python manage.py import_mlb_stats --start-year 2020 --stat pitching --stat fielding
python manage.py import_mlb_stats --start-year 2020 --limit 100
python manage.py import_mlb_stats --start-year 2020 --no-create-players

資料寫入：
BattingStat、PitchingStat、FieldingStat。若資料列中的 MLB 球員尚未存在，
預設會用 Lahman People.csv 建立 Player；可用 --no-create-players 關閉。
"""

from collections import defaultdict
from decimal import Decimal, InvalidOperation

import requests

from baseball_data.crawler.fetch_mlb_contracts import (
    TEAMS_CSV_URL,
    build_people_index,
    build_team_index,
    create_mlb_player_from_people_row,
    find_existing_mlb_player,
)
from baseball_data.crawler.fetch_mlb_players import (
    APPEARANCES_CSV_URL,
    HEADERS,
    LAHMAN_BASE_URL,
    PEOPLE_CSV_URL,
    fetch_csv_rows,
    infer_positions,
    to_int,
)
from baseball_data.models import BattingStat, FieldingStat, PitchingStat, Player


BATTING_CSV_URL = f"{LAHMAN_BASE_URL}/Batting.csv"
PITCHING_CSV_URL = f"{LAHMAN_BASE_URL}/Pitching.csv"
FIELDING_CSV_URL = f"{LAHMAN_BASE_URL}/Fielding.csv"

STAT_TYPES = {"batting", "pitching", "fielding"}

FIELDING_POSITION_MAP = {
    "P": "P",
    "C": "C",
    "1B": "1B",
    "2B": "2B",
    "3B": "3B",
    "SS": "SS",
    "LF": "LF",
    "CF": "CF",
    "RF": "RF",
    "OF": "OF",
}


def to_decimal(value, places: str = "0.000") -> Decimal:
    if value in (None, ""):
        return Decimal(places)
    try:
        return Decimal(str(value)).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        return Decimal(places)


def divide_decimal(numerator: int, denominator: int, places: str = "0.000") -> Decimal:
    if not denominator:
        return Decimal(places)
    return (Decimal(numerator) / Decimal(denominator)).quantize(Decimal(places))


def outs_to_baseball_innings(outs: int) -> Decimal:
    innings = outs // 3
    remainder = outs % 3
    return Decimal(f"{innings}.{remainder}").quantize(Decimal("0.0"))


def actual_innings_from_outs(outs: int) -> Decimal:
    if not outs:
        return Decimal("0")
    return Decimal(outs) / Decimal(3)


def filter_year(row: dict, start_year: int | None, end_year: int | None) -> int | None:
    year = to_int(row.get("yearID"))
    if not year:
        return None
    if start_year and year < start_year:
        return None
    if end_year and year > end_year:
        return None
    return year


def add_numeric_fields(target: dict, row: dict, fields: list[str]) -> None:
    for field in fields:
        target[field] += to_int(row.get(field))


def aggregate_batting_rows(rows: list[dict]) -> list[dict]:
    numeric_fields = [
        "G",
        "AB",
        "R",
        "H",
        "X2B",
        "X3B",
        "HR",
        "RBI",
        "SB",
        "CS",
        "BB",
        "SO",
        "HBP",
        "SH",
        "SF",
        "GIDP",
    ]
    grouped = {}

    for row in rows:
        key = (row.get("playerID", ""), row.get("yearID", ""), row.get("teamID", ""))
        if key not in grouped:
            grouped[key] = {
                "playerID": key[0],
                "yearID": key[1],
                "teamID": key[2],
                "lgID": row.get("lgID", ""),
                "raw_rows": [],
                **{field: 0 for field in numeric_fields},
            }
        add_numeric_fields(grouped[key], row, numeric_fields)
        grouped[key]["raw_rows"].append(row)

    return list(grouped.values())


def aggregate_pitching_rows(rows: list[dict]) -> list[dict]:
    numeric_fields = [
        "W",
        "L",
        "G",
        "GS",
        "CG",
        "SHO",
        "SV",
        "IPouts",
        "H",
        "ER",
        "HR",
        "BB",
        "SO",
        "IBB",
        "WP",
        "HBP",
        "BK",
        "BFP",
        "R",
    ]
    grouped = {}

    for row in rows:
        key = (row.get("playerID", ""), row.get("yearID", ""), row.get("teamID", ""))
        if key not in grouped:
            grouped[key] = {
                "playerID": key[0],
                "yearID": key[1],
                "teamID": key[2],
                "lgID": row.get("lgID", ""),
                "raw_rows": [],
                **{field: 0 for field in numeric_fields},
            }
        add_numeric_fields(grouped[key], row, numeric_fields)
        grouped[key]["raw_rows"].append(row)

    return list(grouped.values())


def aggregate_fielding_rows(rows: list[dict]) -> list[dict]:
    numeric_fields = ["G", "PO", "A", "E", "DP", "PB", "SB", "CS"]
    grouped = {}

    for row in rows:
        position = normalize_fielding_position(row.get("POS", ""))
        key = (
            row.get("playerID", ""),
            row.get("yearID", ""),
            row.get("teamID", ""),
            position,
        )
        if key not in grouped:
            grouped[key] = {
                "playerID": key[0],
                "yearID": key[1],
                "teamID": key[2],
                "position": position,
                "lgID": row.get("lgID", ""),
                "raw_rows": [],
                **{field: 0 for field in numeric_fields},
            }
        add_numeric_fields(grouped[key], row, numeric_fields)
        grouped[key]["raw_rows"].append(row)

    return list(grouped.values())


def normalize_fielding_position(value: str) -> str:
    value = (value or "").upper().strip()
    return FIELDING_POSITION_MAP.get(value, value[:20] or "OF")


def get_player_for_lahman_row(
    row: dict,
    people: dict[str, dict],
    positions: dict[str, str],
    create_missing_players: bool,
) -> tuple[Player | None, bool]:
    player_id = row.get("playerID", "")
    people_row = people.get(player_id)
    if not people_row:
        return None, False

    player = find_existing_mlb_player(people_row)
    if player or not create_missing_players:
        return player, False

    return create_mlb_player_from_people_row(player_id, people_row, positions)


def import_mlb_batting_stats(
    rows: list[dict],
    people: dict[str, dict],
    positions: dict[str, str],
    team_by_year: dict[tuple[int, str], str],
    latest_team_names: dict[str, str],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}

    for row in aggregate_batting_rows(rows):
        year = to_int(row.get("yearID"))
        team_no = row.get("teamID", "")
        player, player_created = get_player_for_lahman_row(
            row,
            people,
            positions,
            create_missing_players,
        )
        if player_created:
            summary["players_created"] += 1
        if not player or not year or not team_no:
            summary["skipped"] += 1
            continue

        hits = row["H"]
        doubles = row["X2B"]
        triples = row["X3B"]
        homers = row["HR"]
        singles = max(hits - doubles - triples - homers, 0)
        total_bases = hits + doubles + (2 * triples) + (3 * homers)
        plate_appearances = row["AB"] + row["BB"] + row["HBP"] + row["SH"] + row["SF"]
        avg = divide_decimal(hits, row["AB"])
        obp = divide_decimal(hits + row["BB"] + row["HBP"], row["AB"] + row["BB"] + row["HBP"] + row["SF"])
        slg = divide_decimal(total_bases, row["AB"])
        ops = (obp + slg).quantize(Decimal("0.000"))
        team_name = team_by_year.get((year, team_no)) or latest_team_names.get(team_no) or team_no

        _, created = BattingStat.objects.update_or_create(
            player=player,
            season=year,
            team_no=team_no,
            defaults={
                "team_name": team_name,
                "games": row["G"],
                "plate_appearances": plate_appearances,
                "at_bats": row["AB"],
                "runs": row["R"],
                "hits": hits,
                "single": singles,
                "double": doubles,
                "triple": triples,
                "hrs": homers,
                "total_bases": total_bases,
                "rbi": row["RBI"],
                "walks": row["BB"],
                "k": row["SO"],
                "hit_by_pitch": row["HBP"],
                "sacrifice_hit": row["SH"],
                "sacrifice_fly": row["SF"],
                "stolen_bases": row["SB"],
                "caught_stealing": row["CS"],
                "ground_into_double_play": row["GIDP"],
                "goao": Decimal("0.000"),
                "ops": ops,
                "avg": avg,
                "obp": obp,
                "slg": slg,
                "raw_data": {"source": "Lahman Batting", "rows": row["raw_rows"]},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1

    return summary


def import_mlb_pitching_stats(
    rows: list[dict],
    people: dict[str, dict],
    positions: dict[str, str],
    team_by_year: dict[tuple[int, str], str],
    latest_team_names: dict[str, str],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}

    for row in aggregate_pitching_rows(rows):
        year = to_int(row.get("yearID"))
        team_no = row.get("teamID", "")
        player, player_created = get_player_for_lahman_row(
            row,
            people,
            positions,
            create_missing_players,
        )
        if player_created:
            summary["players_created"] += 1
        if not player or not year or not team_no:
            summary["skipped"] += 1
            continue

        outs = row["IPouts"]
        actual_innings = actual_innings_from_outs(outs)
        era = Decimal("0.000")
        whip = Decimal("0.000")
        if actual_innings:
            era = ((Decimal(row["ER"]) * Decimal(9)) / actual_innings).quantize(Decimal("0.000"))
            whip = ((Decimal(row["BB"] + row["H"])) / actual_innings).quantize(Decimal("0.000"))
        team_name = team_by_year.get((year, team_no)) or latest_team_names.get(team_no) or team_no

        _, created = PitchingStat.objects.update_or_create(
            player=player,
            season=year,
            team_no=team_no,
            defaults={
                "team_name": team_name,
                "games": row["G"],
                "starts": row["GS"],
                "relief_appearances": max(row["G"] - row["GS"], 0),
                "complete_games": row["CG"],
                "shutouts": row["SHO"],
                "wins": row["W"],
                "loses": row["L"],
                "saves": row["SV"],
                "blown_saves": 0,
                "holds": 0,
                "innings_pitched": outs_to_baseball_innings(outs),
                "batters_faced": row["BFP"],
                "pitch_count": 0,
                "hits_allowed": row["H"],
                "homeruns_allowed": row["HR"],
                "k": row["SO"],
                "walks": row["BB"],
                "intentional_walks": row["IBB"],
                "hit_by_pitch": row["HBP"],
                "wild_pitches": row["WP"],
                "balks": row["BK"],
                "runs": row["R"],
                "earned_runs": row["ER"],
                "era": era,
                "whip": whip,
                "avg_allowed": to_decimal(row["raw_rows"][0].get("BAOpp")),
                "raw_data": {"source": "Lahman Pitching", "rows": row["raw_rows"]},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1

    return summary


def import_mlb_fielding_stats(
    rows: list[dict],
    people: dict[str, dict],
    positions: dict[str, str],
    team_by_year: dict[tuple[int, str], str],
    latest_team_names: dict[str, str],
    create_missing_players: bool,
) -> dict:
    summary = {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0}

    for row in aggregate_fielding_rows(rows):
        year = to_int(row.get("yearID"))
        team_no = row.get("teamID", "")
        position = row.get("position", "")
        player, player_created = get_player_for_lahman_row(
            row,
            people,
            positions,
            create_missing_players,
        )
        if player_created:
            summary["players_created"] += 1
        if not player or not year or not team_no or not position:
            summary["skipped"] += 1
            continue

        chances = row["PO"] + row["A"] + row["E"]
        fielding_pct = divide_decimal(row["PO"] + row["A"], chances)
        caught_stealing_pct = divide_decimal(row["CS"], row["CS"] + row["SB"])
        team_name = team_by_year.get((year, team_no)) or latest_team_names.get(team_no) or team_no

        _, created = FieldingStat.objects.update_or_create(
            player=player,
            season=year,
            team_no=team_no,
            position=position,
            defaults={
                "team_name": team_name,
                "games": row["G"],
                "total_year_games": row["G"],
                "chances": chances,
                "putouts": row["PO"],
                "assists": row["A"],
                "errors": row["E"],
                "double_plays": row["DP"],
                "triple_plays": 0,
                "passed_balls": row["PB"],
                "caught_stealing": row["CS"],
                "stolen_bases_allowed": row["SB"],
                "caught_stealing_pct": caught_stealing_pct,
                "fielding_pct": fielding_pct,
                "raw_data": {"source": "Lahman Fielding", "rows": row["raw_rows"]},
            },
        )
        summary["rows"] += 1
        summary["created" if created else "updated"] += 1

    return summary


def fetch_stat_rows(
    stat_type: str,
    session: requests.Session,
    source_urls: dict[str, str] | None = None,
) -> list[dict]:
    source_urls = source_urls or {}
    urls = {
        "batting": source_urls.get("batting") or BATTING_CSV_URL,
        "pitching": source_urls.get("pitching") or PITCHING_CSV_URL,
        "fielding": source_urls.get("fielding") or FIELDING_CSV_URL,
    }
    return fetch_csv_rows(urls[stat_type], session=session)


def import_mlb_stats(
    start_year: int | None = None,
    end_year: int | None = None,
    stat_types: list[str] | None = None,
    limit: int | None = None,
    create_missing_players: bool = True,
    source_urls: dict[str, str] | None = None,
) -> dict:
    selected_stats = set(stat_types or STAT_TYPES)
    unknown_stats = selected_stats - STAT_TYPES
    if unknown_stats:
        raise ValueError(f"Unknown MLB stat type(s): {', '.join(sorted(unknown_stats))}")

    session = requests.Session()
    session.headers.update(HEADERS)

    people = build_people_index(fetch_csv_rows(PEOPLE_CSV_URL, session=session))
    positions = infer_positions(fetch_csv_rows(APPEARANCES_CSV_URL, session=session))
    team_by_year, latest_team_names = build_team_index(fetch_csv_rows(TEAMS_CSV_URL, session=session))

    summary = {
        "batting": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
        "pitching": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
        "fielding": {"rows": 0, "players_created": 0, "created": 0, "updated": 0, "skipped": 0},
    }

    if "batting" in selected_stats:
        rows = [
            row for row in fetch_stat_rows("batting", session, source_urls)
            if filter_year(row, start_year, end_year)
        ]
        summary["batting"] = import_mlb_batting_stats(
            rows[:limit] if limit else rows,
            people,
            positions,
            team_by_year,
            latest_team_names,
            create_missing_players,
        )

    if "pitching" in selected_stats:
        rows = [
            row for row in fetch_stat_rows("pitching", session, source_urls)
            if filter_year(row, start_year, end_year)
        ]
        summary["pitching"] = import_mlb_pitching_stats(
            rows[:limit] if limit else rows,
            people,
            positions,
            team_by_year,
            latest_team_names,
            create_missing_players,
        )

    if "fielding" in selected_stats:
        rows = [
            row for row in fetch_stat_rows("fielding", session, source_urls)
            if filter_year(row, start_year, end_year)
        ]
        summary["fielding"] = import_mlb_fielding_stats(
            rows[:limit] if limit else rows,
            people,
            positions,
            team_by_year,
            latest_team_names,
            create_missing_players,
        )

    return summary
