"""
MLB 合約薪資匯入 crawler。

用途：
匯入 MLB 球員年度薪資，寫入 ContractSalary，作為之後機器學習預測
未來合約薪資的 target data。預設資料源是 Lahman Salaries.csv，
也支援自訂 CSV 檔，例如 name_first/name_last/year/team/salary 欄位格式。

主要執行方式：
python manage.py import_mlb_contract_salaries --start-year 1985 --end-year 2016
python manage.py import_mlb_contract_salaries --start-year 2010 --limit 20
python manage.py import_mlb_contract_salaries --source-url data\\mlb_salaries_2024.csv
python manage.py import_mlb_contract_salaries --source-url data\\mlb_salaries_2024.csv --no-create-players

資料寫入：
ContractSalary.player、season、team、salary、currency、contract_type、
source_url、raw_data。
"""

from decimal import Decimal, InvalidOperation

import requests

from baseball_data.crawler.fetch_mlb_players import (
    APPEARANCES_CSV_URL,
    HEADERS,
    LAHMAN_BASE_URL,
    PEOPLE_CSV_URL,
    build_bbref_url,
    fetch_csv_rows,
    get_or_create_nationality,
    infer_positions,
    normalize_country_name,
    parse_birth_date,
    to_int,
)
from baseball_data.models import ContractSalary, Player, Team


SALARIES_CSV_URL = f"{LAHMAN_BASE_URL}/Salaries.csv"
TEAMS_CSV_URL = f"{LAHMAN_BASE_URL}/Teams.csv"

POSITION_ALIASES = {
    "P": "P",
    "SP": "P",
    "RP": "P",
    "RHP": "P",
    "LHP": "P",
    "C": "C",
    "1B": "1B",
    "2B": "2B",
    "3B": "3B",
    "SS": "SS",
    "LF": "LF",
    "CF": "CF",
    "RF": "RF",
    "INF": "IF",
    "IF": "IF",
    "OF": "OF",
    "DH": "DH",
}


def to_money(value) -> Decimal:
    if value in (None, ""):
        return Decimal("0.00")
    try:
        return Decimal(str(value).replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return Decimal("0.00")


def first_value(row: dict, *keys: str) -> str:
    lowered = {key.lower(): value for key, value in row.items()}
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return str(value).strip()
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return str(value).strip()
    return ""


def normalize_position(value: str) -> str:
    value = (value or "").upper().strip()
    if "/" in value:
        value = value.split("/", 1)[0]
    return POSITION_ALIASES.get(value, "OF")


def fetch_salary_rows(
    source_url: str = SALARIES_CSV_URL,
    session: requests.Session | None = None,
) -> list[dict]:
    return fetch_csv_rows(source_url, session=session)


def build_people_index(rows: list[dict]) -> dict[str, dict]:
    return {row["playerID"]: row for row in rows if row.get("playerID")}


def build_team_index(rows: list[dict]) -> tuple[dict[tuple[int, str], str], dict[str, str]]:
    by_year = {}
    latest = {}

    for row in rows:
        team_id = row.get("teamID", "")
        year = to_int(row.get("yearID"))
        name = (row.get("name") or team_id).strip() or team_id
        if not team_id or not year:
            continue
        by_year[(year, team_id)] = name
        if team_id not in latest or year >= latest[team_id][0]:
            latest[team_id] = (year, name)

    latest_names = {team_id: value[1] for team_id, value in latest.items()}
    return by_year, latest_names


def get_or_create_team(name: str) -> Team:
    team, _ = Team.objects.get_or_create(name=name)
    return team


def find_existing_mlb_player(people_row: dict) -> Player | None:
    reference_url = build_bbref_url(people_row.get("bbrefID", ""))
    if reference_url:
        player = Player.objects.filter(reference_url=reference_url).first()
        if player:
            return player

    first_name = (people_row.get("nameFirst") or "").strip()
    last_name = (people_row.get("nameLast") or "").strip()
    if not first_name or not last_name:
        return None

    return Player.objects.filter(
        first_name=first_name,
        last_name=last_name,
        league="MLB",
    ).first()


def create_mlb_player_from_people_row(
    player_id: str,
    people_row: dict,
    positions: dict[str, str],
) -> tuple[Player, bool]:
    existing = find_existing_mlb_player(people_row)
    if existing:
        return existing, False

    first_name = (people_row.get("nameFirst") or "").strip()
    last_name = (people_row.get("nameLast") or "").strip()
    if not first_name or not last_name:
        raise ValueError(f"Cannot create MLB player without a name: {player_id}")

    nationality = get_or_create_nationality(
        (people_row.get("birthCountry") or "Unknown").strip() or "Unknown"
    )
    player = Player.objects.create(
        first_name=first_name,
        last_name=last_name,
        position=positions.get(player_id, "OF"),
        nationality=nationality,
        birth_date=parse_birth_date(people_row),
        reference_url=build_bbref_url(people_row.get("bbrefID", "")) or None,
        league="MLB",
    )
    return player, True


def find_or_create_player_from_direct_salary_row(
    row: dict,
    create_missing_players: bool,
) -> tuple[Player | None, bool]:
    first_name = first_value(row, "name_first", "first_name", "first", "Name First")
    last_name = first_value(row, "name_last", "last_name", "last", "Name Last")

    full_name = first_value(row, "name", "player", "Player")
    if (not first_name or not last_name) and full_name:
        parts = full_name.split()
        first_name = first_name or (parts[0] if parts else "")
        last_name = last_name or (" ".join(parts[1:]) if len(parts) > 1 else "")

    if not first_name or not last_name:
        return None, False

    player = Player.objects.filter(
        first_name=first_name,
        last_name=last_name,
        league="MLB",
    ).first()
    if player or not create_missing_players:
        return player, False

    country = first_value(row, "birthCountry", "country", "nationality") or "Unknown"
    nationality = get_or_create_nationality(normalize_country_name(country))
    player = Player.objects.create(
        first_name=first_name,
        last_name=last_name,
        position=normalize_position(first_value(row, "position", "pos")),
        nationality=nationality,
        league="MLB",
    )
    return player, True


def import_mlb_contract_salaries(
    start_year: int | None = None,
    end_year: int | None = None,
    limit: int | None = None,
    create_missing_players: bool = True,
    source_url: str = SALARIES_CSV_URL,
) -> dict:
    session = requests.Session()
    session.headers.update(HEADERS)

    salary_rows = fetch_salary_rows(source_url=source_url, session=session)
    uses_lahman_schema = any(row.get("playerID") for row in salary_rows)
    people = {}
    positions = {}
    team_by_year = {}
    latest_team_names = {}
    if uses_lahman_schema:
        people = build_people_index(fetch_csv_rows(PEOPLE_CSV_URL, session=session))
        positions = infer_positions(fetch_csv_rows(APPEARANCES_CSV_URL, session=session))
        team_by_year, latest_team_names = build_team_index(
            fetch_csv_rows(TEAMS_CSV_URL, session=session)
        )

    summary = {
        "rows": 0,
        "players_created": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
    }

    for row in salary_rows:
        year = to_int(first_value(row, "yearID", "year", "season"))
        if not year:
            summary["skipped"] += 1
            continue
        if start_year and year < start_year:
            continue
        if end_year and year > end_year:
            continue

        player_id = row.get("playerID", "")
        if player_id:
            people_row = people.get(player_id)
            if not people_row:
                summary["skipped"] += 1
                continue

            player = find_existing_mlb_player(people_row)
            if not player and create_missing_players:
                player, player_created = create_mlb_player_from_people_row(
                    player_id,
                    people_row,
                    positions,
                )
                if player_created:
                    summary["players_created"] += 1
        else:
            player, player_created = find_or_create_player_from_direct_salary_row(
                row,
                create_missing_players,
            )
            if player_created:
                summary["players_created"] += 1

        if not player:
            summary["skipped"] += 1
            continue

        team_id = row.get("teamID", "")
        team_name = (
            team_by_year.get((year, team_id))
            or latest_team_names.get(team_id)
            or first_value(row, "team", "team_name", "Team")
            or team_id
        )
        team = get_or_create_team(team_name) if team_name else None

        _, created = ContractSalary.objects.update_or_create(
            player=player,
            season=year,
            team=team,
            defaults={
                "salary": to_money(first_value(row, "salary", "Salary", "avg_annual")),
                "currency": "USD",
                "contract_type": first_value(row, "contract_type", "type") or "annual_salary",
                "source_url": source_url,
                "raw_data": {
                    "source": "Lahman Salaries" if player_id else "salary_csv",
                    "playerID": player_id,
                    "teamID": team_id,
                    "lgID": row.get("lgID", ""),
                    "yearID": year,
                    "salary": first_value(row, "salary", "Salary", "avg_annual"),
                    "row": row,
                },
            },
        )

        summary["rows"] += 1
        if created:
            summary["created"] += 1
        else:
            summary["updated"] += 1

        if limit and summary["rows"] >= limit:
            break

    return summary
