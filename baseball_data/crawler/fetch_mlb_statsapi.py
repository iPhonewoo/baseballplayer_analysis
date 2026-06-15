"""
MLB 官方 Stats API 年度成績匯入器。

用途：
- 使用 MLB 官方 JSON API 匯入年度打擊、投球、守備與 seasonAdvanced 進階資料。
- 作為目前 MLB 年度成績的主要穩定來源。
- 寫入 Player、Team、Nationality、一般年度成績與打者/投手進階年度成績。

常用操作：
- 小量測試：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --start-year 2024 --end-year 2024 --limit 5
- 匯入 2010-2026：
  python manage.py sync_mlb_players --data-source statsapi --with-stats --start-year 2010 --end-year 2026
- 只匯入打擊：
  python manage.py sync_mlb_players --data-source statsapi --source batting --with-stats --start-year 2024 --end-year 2024

注意：
- MLB Stats API 是官方 JSON 資料源，穩定度通常比 HTML 爬蟲好。
- 官方 seasonAdvanced 提供 BABIP、ISO、K/9、BB/9、Whiff% 等，但不提供 WAR。
- OPS+/ERA+ 仍由專案重算，WAR 需其他資料源補齊。
"""

import time
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation

import requests
from django.db import connection

from baseball_data.models import (
    AdvancedBattingStat,
    AdvancedPitchingStat,
    BattingStat,
    FieldingStat,
    Nationality,
    PitchingStat,
    Player,
    Team,
)
from baseball_data.crawler.utils import get_or_create_nationality, short_code


BASE_URL = "https://statsapi.mlb.com/api/v1"
VALID_POSITIONS = {choice[0] for choice in Player.POSITION_CHOICES}
POSITION_CODE_MAP = {
    "1": "P",
    "2": "C",
    "3": "1B",
    "4": "2B",
    "5": "3B",
    "6": "SS",
    "7": "LF",
    "8": "CF",
    "9": "RF",
    "10": "DH",
    "11": "DH",
}
POSITION_NAME_MAP = {
    "PITCHER": "P",
    "CATCHER": "C",
    "FIRST BASE": "1B",
    "FIRST BASEMAN": "1B",
    "SECOND BASE": "2B",
    "SECOND BASEMAN": "2B",
    "THIRD BASE": "3B",
    "THIRD BASEMAN": "3B",
    "SHORTSTOP": "SS",
    "LEFT FIELD": "LF",
    "LEFT FIELDER": "LF",
    "CENTER FIELD": "CF",
    "CENTER FIELDER": "CF",
    "CENTRE FIELD": "CF",
    "RIGHT FIELD": "RF",
    "RIGHT FIELDER": "RF",
    "OUTFIELD": "OF",
    "OUTFIELDER": "OF",
    "DESIGNATED HITTER": "DH",
}


def _ensure_model_table(model) -> None:
    """在發送 MLB 請求前確認 migration 已建立目標資料表。"""
    table_name = model._meta.db_table
    if table_name not in connection.introspection.table_names():
        raise RuntimeError(
            f'database table "{table_name}" does not exist; '
            "run `python manage.py migrate` before syncing advanced stats"
        )


def _clean(value):
    if value is None:
        return ""
    return value


def _to_int(value) -> int:
    value = _clean(value)
    if value == "":
        return 0
    try:
        return int(Decimal(str(value).replace(",", "")))
    except (InvalidOperation, ValueError):
        return 0


def _to_decimal(value, places: str = "0.000") -> Decimal:
    value = _clean(value)
    if value == "":
        return Decimal(places)
    try:
        return Decimal(str(value).replace(",", "")).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        return Decimal(places)


def _to_optional_int(value) -> int | None:
    value = _clean(value)
    if value == "":
        return None
    try:
        return int(Decimal(str(value).replace(",", "")))
    except (InvalidOperation, ValueError):
        return None


def _to_optional_decimal(value, places: str = "0.0000") -> Decimal | None:
    value = _clean(value)
    if value == "":
        return None
    try:
        return Decimal(str(value).replace(",", "")).quantize(Decimal(places))
    except (InvalidOperation, ValueError):
        return None


def _to_date(value) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _split_name(full_name: str) -> tuple[str, str]:
    parts = str(full_name).strip().split(" ", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def _normalize_mlb_position(value) -> str | None:
    if not value:
        return None
    text = str(value).strip().upper()
    if text in VALID_POSITIONS:
        return text
    if text in POSITION_CODE_MAP:
        return POSITION_CODE_MAP[text]
    if text in {"SP", "RP", "LHP", "RHP"}:
        return "P"
    return POSITION_NAME_MAP.get(text)


def _position_from_payload(payload) -> str | None:
    if not payload:
        return None
    if isinstance(payload, dict):
        for key in ("abbreviation", "code", "name", "type"):
            position = _normalize_mlb_position(payload.get(key))
            if position:
                return position
        return None
    return _normalize_mlb_position(payload)


def _chunks(values: list[str], size: int):
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _player_id_from_split(split: dict) -> str:
    player_data = split.get("player") or {}
    player_id = player_data.get("id")
    return str(player_id) if player_id else ""


def _prefetch_player_profiles(
    splits: list[dict],
    session: requests.Session,
    profile_cache: dict[str, dict],
    batch_size: int = 100,
) -> int:
    """
    功能：批次讀取並快取 MLB StatsAPI 球員詳細資料。
    目的：避免為每一筆年度成績逐一呼叫 people endpoint，讓 2010~2026 全量匯入可以穩定跑完。
    """
    player_ids = sorted(
        {
            player_id
            for player_id in (_player_id_from_split(split) for split in splits)
            if player_id and player_id not in profile_cache
        }
    )
    request_count = 0
    for batch in _chunks(player_ids, max(batch_size, 1)):
        fetched_ids = set()
        try:
            response = session.get(
                f"{BASE_URL}/people",
                params={"personIds": ",".join(batch)},
                timeout=30,
            )
            response.raise_for_status()
            request_count += 1
            for profile in response.json().get("people", []):
                player_id = str(profile.get("id") or "")
                if not player_id:
                    continue
                profile_cache[player_id] = profile
                fetched_ids.add(player_id)
        except Exception:
            fetched_ids = set()

        for player_id in batch:
            if player_id not in fetched_ids:
                profile_cache[player_id] = {}
    return request_count


def _resolve_player_position(
    split: dict,
    default_position: str,
    profile_cache: dict[str, dict],
) -> tuple[str, bool]:
    """
    功能：解析 MLB 球員真實位置。
    目的：避免把所有打者都用預設值寫成 DH。
    """
    player_data = split.get("player") or {}
    profile = profile_cache.get(str(player_data.get("id") or ""), {})
    position = _position_from_payload(profile.get("primaryPosition"))
    if position:
        return position, True

    position = (
        _position_from_payload(player_data.get("primaryPosition"))
        or _position_from_payload(player_data.get("position"))
        or _position_from_payload(split.get("position"))
    )
    if position:
        return position, True

    return default_position, False


def _unknown_nationality() -> Nationality:
    return get_or_create_nationality("Unknown")


def _mlb_league_from_team_payload(team: dict) -> str:
    league = team.get("league") or {}
    league_id = str(league.get("id") or "")
    league_name = str(league.get("name") or league.get("nameShort") or "").lower()
    if league_id == "103" or "american" in league_name:
        return Team.MLBLeague.AMERICAN
    if league_id == "104" or "national" in league_name:
        return Team.MLBLeague.NATIONAL
    return Team.MLBLeague.UNKNOWN


def _team_from_split(split: dict) -> Team | None:
    team = split.get("team") or {}
    name = team.get("name") or team.get("abbreviation") or ""
    if not name:
        return None
    team_id = _to_optional_int(team.get("id"))
    team_object = Team.objects.filter(mlb_id=team_id).first() if team_id else None
    if team_object is None:
        team_object = Team.objects.filter(name=name).first()
    if team_object is None:
        team_object = Team(name=name)

    changed_fields = []
    if team_object.name != name:
        team_object.name = name
        changed_fields.append("name")
    if team_id and team_object.mlb_id != team_id:
        team_object.mlb_id = team_id
        changed_fields.append("mlb_id")
    mlb_league = _mlb_league_from_team_payload(team)
    if mlb_league != Team.MLBLeague.UNKNOWN and team_object.mlb_league != mlb_league:
        team_object.mlb_league = mlb_league
        changed_fields.append("mlb_league")
    if team_object.pk:
        if changed_fields:
            team_object.save(update_fields=changed_fields)
    else:
        team_object.save()
    return team_object


def _team_no(team: dict) -> str:
    """
    功能：取得可寫入 team_no 的短球隊代碼。
    目的：避免把完整隊名寫進 max_length=20 的 team_no 欄位。
    """
    value = (
        team.get("abbreviation")
        or team.get("teamCode")
        or team.get("fileCode")
        or team.get("id")
        or "MLB"
    )
    return short_code(value)


def _fielding_position(split: dict, stat: dict) -> str:
    position = (
        _position_from_payload(split.get("position"))
        or _position_from_payload(stat.get("position"))
        or _position_from_payload((split.get("player") or {}).get("primaryPosition"))
        or "FLD"
    )
    return short_code(position, max_length=20)


def _to_caught_stealing_pct(caught_stealing: int, stolen_bases_allowed: int, stat: dict) -> Decimal:
    attempts = caught_stealing + stolen_bases_allowed
    if attempts > 0:
        return (Decimal(caught_stealing) / Decimal(attempts)).quantize(Decimal("0.000"))

    for key in ("caughtStealingPercentage", "caughtStealingPct", "catcherCaughtStealingPct"):
        if stat.get(key) not in {None, ""}:
            return _to_decimal(stat.get(key))
    return Decimal("0.000")


def _player_from_split(
    split: dict,
    default_position: str,
    profile_cache: dict[str, dict],
) -> tuple[Player, bool]:
    player_data = split.get("player") or {}
    full_name = player_data.get("fullName") or player_data.get("name") or ""
    first_name, last_name = _split_name(full_name)
    player_id = player_data.get("id") or f"{first_name}-{last_name}"
    team = _team_from_split(split)
    reference_url = f"mlbstatsapi://player/{player_id}"
    position, has_explicit_position = _resolve_player_position(split, default_position, profile_cache)
    existing_player = Player.objects.filter(reference_url=reference_url).first()
    if existing_player and not has_explicit_position and existing_player.position:
        position = existing_player.position
    profile = profile_cache.get(str(player_id), {})
    birth_date = _to_date(profile.get("birthDate") or player_data.get("birthDate"))
    active = profile.get("active")

    defaults = {
        "first_name": first_name,
        "last_name": last_name,
        "position": position,
        "team": team,
        "nationality": _unknown_nationality(),
        "league": "MLB",
    }
    if birth_date or not existing_player or not existing_player.birth_date:
        defaults["birth_date"] = birth_date
    if isinstance(active, bool):
        defaults["career_status"] = (
            Player.CareerStatus.ACTIVE if active else Player.CareerStatus.HISTORICAL
        )
    player, created = Player.objects.update_or_create(
        reference_url=reference_url,
        defaults=defaults,
    )
    return player, created


def fetch_statsapi_splits(
    group: str,
    season: int,
    session: requests.Session | None = None,
    stats_type: str = "season",
) -> list[dict]:
    """
    功能：向 MLB Stats API 取得單一年份的 season splits。
    目的：讓打擊、投球與守備匯入共用官方 JSON 請求流程。
    """
    session = session or requests.Session()
    response = session.get(
        f"{BASE_URL}/stats",
        params={
            "stats": stats_type,
            "group": group,
            "season": season,
            "playerPool": "ALL",
            "sportIds": 1,
            "limit": 10000,
            "hydrate": "team(league)",
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    splits = []
    for stat_group in payload.get("stats", []):
        splits.extend(stat_group.get("splits", []))
    return splits


def import_statsapi_batting_stats(
    start_year: int,
    end_year: int,
    limit: int | None = None,
    session: requests.Session | None = None,
    sleep_seconds: float = 0.2,
    profile_cache: dict[str, dict] | None = None,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """
    功能：匯入 MLB 官方年度打擊資料。
    目的：建立 Player 與 BattingStat，作為薪資模型 feature。
    """
    summary = {"players": 0, "created": 0, "updated": 0, "batting": 0, "profile_requests": 0}
    session = session or requests.Session()
    profile_cache = profile_cache if profile_cache is not None else {}

    for season in range(start_year, end_year + 1):
        splits = fetch_statsapi_splits("hitting", season, session=session)
        if limit:
            splits = splits[:limit]
        summary["profile_requests"] += _prefetch_player_profiles(
            splits,
            session,
            profile_cache,
            batch_size=profile_batch_size,
        )
        if progress_callback:
            progress_callback("hitting", season, len(splits))

        for split in splits:
            player, created = _player_from_split(split, "DH", profile_cache=profile_cache)
            if created:
                summary["created"] += 1
            else:
                summary["updated"] += 1
            summary["players"] += 1

            stat = split.get("stat") or {}
            team = split.get("team") or {}
            team_no = _team_no(team)
            hits = _to_int(stat.get("hits"))
            doubles = _to_int(stat.get("doubles"))
            triples = _to_int(stat.get("triples"))
            homers = _to_int(stat.get("homeRuns"))

            BattingStat.objects.update_or_create(
                player=player,
                season=season,
                team_no=team_no,
                defaults={
                    "team_name": team.get("name") or team_no,
                    "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
                    "games": _to_int(stat.get("gamesPlayed")),
                    "plate_appearances": _to_int(stat.get("plateAppearances")),
                    "at_bats": _to_int(stat.get("atBats")),
                    "runs": _to_int(stat.get("runs")),
                    "hits": hits,
                    "single": max(hits - doubles - triples - homers, 0),
                    "double": doubles,
                    "triple": triples,
                    "hrs": homers,
                    "total_bases": _to_int(stat.get("totalBases")),
                    "rbi": _to_int(stat.get("rbi")),
                    "walks": _to_int(stat.get("baseOnBalls")),
                    "k": _to_int(stat.get("strikeOuts")),
                    "hit_by_pitch": _to_int(stat.get("hitByPitch")),
                    "sacrifice_hit": _to_int(stat.get("sacBunts")),
                    "sacrifice_fly": _to_int(stat.get("sacFlies")),
                    "stolen_bases": _to_int(stat.get("stolenBases")),
                    "caught_stealing": _to_int(stat.get("caughtStealing")),
                    "ground_into_double_play": _to_int(stat.get("groundIntoDoublePlay")),
                    "ops": _to_decimal(stat.get("ops")),
                    "avg": _to_decimal(stat.get("avg")),
                    "obp": _to_decimal(stat.get("obp")),
                    "slg": _to_decimal(stat.get("slg")),
                    "ops_plus": 0,
                    "war": Decimal("0.00"),
                    "raw_data": {
                        "source": "mlb-statsapi",
                        "advanced_note": "WAR is not provided by official season endpoint; OPS+ is recalculated from stored league averages.",
                        "split": split,
                    },
                },
            )
            summary["batting"] += 1
        time.sleep(sleep_seconds)
    return summary


def import_statsapi_pitching_stats(
    start_year: int,
    end_year: int,
    limit: int | None = None,
    session: requests.Session | None = None,
    sleep_seconds: float = 0.2,
    profile_cache: dict[str, dict] | None = None,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """
    功能：匯入 MLB 官方年度投球資料。
    目的：建立 Player 與 PitchingStat，作為薪資模型 feature。
    """
    summary = {"players": 0, "created": 0, "updated": 0, "pitching": 0, "profile_requests": 0}
    session = session or requests.Session()
    profile_cache = profile_cache if profile_cache is not None else {}

    for season in range(start_year, end_year + 1):
        splits = fetch_statsapi_splits("pitching", season, session=session)
        if limit:
            splits = splits[:limit]
        summary["profile_requests"] += _prefetch_player_profiles(
            splits,
            session,
            profile_cache,
            batch_size=profile_batch_size,
        )
        if progress_callback:
            progress_callback("pitching", season, len(splits))

        for split in splits:
            player, created = _player_from_split(split, "P", profile_cache=profile_cache)
            if created:
                summary["created"] += 1
            else:
                summary["updated"] += 1
            summary["players"] += 1

            stat = split.get("stat") or {}
            team = split.get("team") or {}
            team_no = _team_no(team)

            PitchingStat.objects.update_or_create(
                player=player,
                season=season,
                team_no=team_no,
                defaults={
                    "team_name": team.get("name") or team_no,
                    "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
                    "games": _to_int(stat.get("gamesPlayed")),
                    "starts": _to_int(stat.get("gamesStarted")),
                    "complete_games": _to_int(stat.get("completeGames")),
                    "shutouts": _to_int(stat.get("shutouts")),
                    "wins": _to_int(stat.get("wins")),
                    "loses": _to_int(stat.get("losses")),
                    "saves": _to_int(stat.get("saves")),
                    "blown_saves": _to_int(stat.get("blownSaves")),
                    "holds": _to_int(stat.get("holds")),
                    "innings_pitched": _to_decimal(stat.get("inningsPitched"), "0.0"),
                    "batters_faced": _to_int(stat.get("battersFaced")),
                    "pitch_count": _to_int(stat.get("numberOfPitches")),
                    "hits_allowed": _to_int(stat.get("hits")),
                    "homeruns_allowed": _to_int(stat.get("homeRuns")),
                    "k": _to_int(stat.get("strikeOuts")),
                    "walks": _to_int(stat.get("baseOnBalls")),
                    "intentional_walks": _to_int(stat.get("intentionalWalks")),
                    "hit_by_pitch": _to_int(stat.get("hitByPitch")),
                    "wild_pitches": _to_int(stat.get("wildPitches")),
                    "balks": _to_int(stat.get("balks")),
                    "runs": _to_int(stat.get("runs")),
                    "earned_runs": _to_int(stat.get("earnedRuns")),
                    "era": _to_decimal(stat.get("era")),
                    "whip": _to_decimal(stat.get("whip")),
                    "avg_allowed": _to_decimal(stat.get("avg")),
                    "era_plus": 0,
                    "war": Decimal("0.00"),
                    "raw_data": {
                        "source": "mlb-statsapi",
                        "advanced_note": "WAR is not provided by official season endpoint; ERA+ is recalculated from stored league averages.",
                        "split": split,
                    },
                },
            )
            summary["pitching"] += 1
        time.sleep(sleep_seconds)
    return summary


def import_statsapi_advanced_batting_stats(
    start_year: int,
    end_year: int,
    limit: int | None = None,
    session: requests.Session | None = None,
    sleep_seconds: float = 0.2,
    profile_cache: dict[str, dict] | None = None,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """匯入 MLB 官方 `seasonAdvanced` 打者年度進階數據。"""
    _ensure_model_table(AdvancedBattingStat)
    summary = {"players": 0, "created": 0, "updated": 0, "advanced_batting": 0, "profile_requests": 0}
    session = session or requests.Session()
    profile_cache = profile_cache if profile_cache is not None else {}

    for season in range(start_year, end_year + 1):
        splits = fetch_statsapi_splits("hitting", season, session=session, stats_type="seasonAdvanced")
        if limit:
            splits = splits[:limit]
        summary["profile_requests"] += _prefetch_player_profiles(
            splits,
            session,
            profile_cache,
            batch_size=profile_batch_size,
        )
        if progress_callback:
            progress_callback("advanced-hitting", season, len(splits))

        for split in splits:
            player, created = _player_from_split(split, "DH", profile_cache=profile_cache)
            summary["created" if created else "updated"] += 1
            summary["players"] += 1
            stat = split.get("stat") or {}
            team = split.get("team") or {}
            team_no = _team_no(team)

            AdvancedBattingStat.objects.update_or_create(
                player=player,
                season=season,
                team_no=team_no,
                defaults={
                    "team_name": team.get("name") or team_no,
                    "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
                    "age": _to_optional_int(stat.get("age")),
                    "plate_appearances": _to_optional_int(stat.get("plateAppearances")),
                    "total_bases": _to_optional_int(stat.get("totalBases")),
                    "left_on_base": _to_optional_int(stat.get("leftOnBase")),
                    "sacrifice_bunts": _to_optional_int(stat.get("sacBunts")),
                    "sacrifice_flies": _to_optional_int(stat.get("sacFlies")),
                    "babip": _to_optional_decimal(stat.get("babip")),
                    "extra_base_hits": _to_optional_int(stat.get("extraBaseHits")),
                    "hit_by_pitch": _to_optional_int(stat.get("hitByPitch")),
                    "gidp": _to_optional_int(stat.get("gidp")),
                    "gidp_opportunities": _to_optional_int(stat.get("gidpOpp")),
                    "number_of_pitches": _to_optional_int(stat.get("numberOfPitches")),
                    "pitches_per_plate_appearance": _to_optional_decimal(stat.get("pitchesPerPlateAppearance")),
                    "walks_per_plate_appearance": _to_optional_decimal(stat.get("walksPerPlateAppearance")),
                    "strikeouts_per_plate_appearance": _to_optional_decimal(stat.get("strikeoutsPerPlateAppearance")),
                    "home_runs_per_plate_appearance": _to_optional_decimal(stat.get("homeRunsPerPlateAppearance")),
                    "walks_per_strikeout": _to_optional_decimal(stat.get("walksPerStrikeout")),
                    "isolated_power": _to_optional_decimal(stat.get("iso")),
                    "reached_on_error": _to_optional_int(stat.get("reachedOnError")),
                    "walkoffs": _to_optional_int(stat.get("walkoffs")),
                    "flyouts": _to_optional_int(stat.get("flyouts")),
                    "total_swings": _to_optional_int(stat.get("totalSwings")),
                    "swing_and_misses": _to_optional_int(stat.get("swingAndMisses")),
                    "balls_in_play": _to_optional_int(stat.get("ballsInPlay")),
                    "popouts": _to_optional_int(stat.get("popouts")),
                    "lineouts": _to_optional_int(stat.get("lineouts")),
                    "groundouts": _to_optional_int(stat.get("groundouts")),
                    "fly_hits": _to_optional_int(stat.get("flyHits")),
                    "pop_hits": _to_optional_int(stat.get("popHits")),
                    "ground_hits": _to_optional_int(stat.get("groundHits")),
                    "line_hits": _to_optional_int(stat.get("lineHits")),
                    "raw_data": {"source": "mlb-statsapi-seasonAdvanced", "split": split},
                },
            )
            summary["advanced_batting"] += 1
        time.sleep(sleep_seconds)
    return summary


def import_statsapi_advanced_pitching_stats(
    start_year: int,
    end_year: int,
    limit: int | None = None,
    session: requests.Session | None = None,
    sleep_seconds: float = 0.2,
    profile_cache: dict[str, dict] | None = None,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """匯入 MLB 官方 `seasonAdvanced` 投手年度進階數據。"""
    _ensure_model_table(AdvancedPitchingStat)
    summary = {"players": 0, "created": 0, "updated": 0, "advanced_pitching": 0, "profile_requests": 0}
    session = session or requests.Session()
    profile_cache = profile_cache if profile_cache is not None else {}

    for season in range(start_year, end_year + 1):
        splits = fetch_statsapi_splits("pitching", season, session=session, stats_type="seasonAdvanced")
        if limit:
            splits = splits[:limit]
        summary["profile_requests"] += _prefetch_player_profiles(
            splits,
            session,
            profile_cache,
            batch_size=profile_batch_size,
        )
        if progress_callback:
            progress_callback("advanced-pitching", season, len(splits))

        for split in splits:
            player, created = _player_from_split(split, "P", profile_cache=profile_cache)
            summary["created" if created else "updated"] += 1
            summary["players"] += 1
            stat = split.get("stat") or {}
            team = split.get("team") or {}
            team_no = _team_no(team)

            AdvancedPitchingStat.objects.update_or_create(
                player=player,
                season=season,
                team_no=team_no,
                defaults={
                    "team_name": team.get("name") or team_no,
                    "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
                    "age": _to_optional_int(stat.get("age")),
                    "winning_percentage": _to_optional_decimal(stat.get("winningPercentage")),
                    "runs_per_nine": _to_optional_decimal(stat.get("runsScoredPer9")),
                    "batters_faced": _to_optional_int(stat.get("battersFaced")),
                    "babip": _to_optional_decimal(stat.get("babip")),
                    "obp_against": _to_optional_decimal(stat.get("obp")),
                    "slg_against": _to_optional_decimal(stat.get("slg")),
                    "ops_against": _to_optional_decimal(stat.get("ops")),
                    "strikeouts_per_nine": _to_optional_decimal(stat.get("strikeoutsPer9")),
                    "walks_per_nine": _to_optional_decimal(stat.get("baseOnBallsPer9")),
                    "home_runs_per_nine": _to_optional_decimal(stat.get("homeRunsPer9")),
                    "hits_per_nine": _to_optional_decimal(stat.get("hitsPer9")),
                    "strikeout_walk_ratio": _to_optional_decimal(stat.get("strikeoutsToWalks")),
                    "stolen_bases": _to_optional_int(stat.get("stolenBases")),
                    "caught_stealing": _to_optional_int(stat.get("caughtStealing")),
                    "quality_starts": _to_optional_int(stat.get("qualityStarts")),
                    "games_finished": _to_optional_int(stat.get("gamesFinished")),
                    "doubles": _to_optional_int(stat.get("doubles")),
                    "triples": _to_optional_int(stat.get("triples")),
                    "gidp": _to_optional_int(stat.get("gidp")),
                    "gidp_opportunities": _to_optional_int(stat.get("gidpOpp")),
                    "wild_pitches": _to_optional_int(stat.get("wildPitches")),
                    "balks": _to_optional_int(stat.get("balks")),
                    "pickoffs": _to_optional_int(stat.get("pickoffs")),
                    "total_swings": _to_optional_int(stat.get("totalSwings")),
                    "swing_and_misses": _to_optional_int(stat.get("swingAndMisses")),
                    "strikeout_minus_walk_percentage": _to_optional_decimal(stat.get("strikeoutsMinusWalksPercentage")),
                    "gidp_percentage": _to_optional_decimal(stat.get("gidpPercentage")),
                    "batters_faced_per_game": _to_optional_decimal(stat.get("battersFacedPerGame")),
                    "bunts_failed": _to_optional_int(stat.get("buntsFailed")),
                    "bunts_missed_tipped": _to_optional_int(stat.get("buntsMissedTipped")),
                    "whiff_percentage": _to_optional_decimal(stat.get("whiffPercentage")),
                    "balls_in_play": _to_optional_int(stat.get("ballsInPlay")),
                    "run_support": _to_optional_int(stat.get("runSupport")),
                    "strike_percentage": _to_optional_decimal(stat.get("strikePercentage")),
                    "pitches_per_inning": _to_optional_decimal(stat.get("pitchesPerInning")),
                    "pitches_per_plate_appearance": _to_optional_decimal(stat.get("pitchesPerPlateAppearance")),
                    "walks_per_plate_appearance": _to_optional_decimal(stat.get("walksPerPlateAppearance")),
                    "strikeouts_per_plate_appearance": _to_optional_decimal(stat.get("strikeoutsPerPlateAppearance")),
                    "home_runs_per_plate_appearance": _to_optional_decimal(stat.get("homeRunsPerPlateAppearance")),
                    "walks_per_strikeout": _to_optional_decimal(stat.get("walksPerStrikeout")),
                    "isolated_power_against": _to_optional_decimal(stat.get("iso")),
                    "flyouts": _to_optional_int(stat.get("flyouts")),
                    "popouts": _to_optional_int(stat.get("popouts")),
                    "lineouts": _to_optional_int(stat.get("lineouts")),
                    "groundouts": _to_optional_int(stat.get("groundouts")),
                    "fly_hits": _to_optional_int(stat.get("flyHits")),
                    "pop_hits": _to_optional_int(stat.get("popHits")),
                    "line_hits": _to_optional_int(stat.get("lineHits")),
                    "ground_hits": _to_optional_int(stat.get("groundHits")),
                    "inherited_runners": _to_optional_int(stat.get("inheritedRunners")),
                    "inherited_runners_scored": _to_optional_int(stat.get("inheritedRunnersScored")),
                    "bequeathed_runners": _to_optional_int(stat.get("bequeathedRunners")),
                    "bequeathed_runners_scored": _to_optional_int(stat.get("bequeathedRunnersScored")),
                    "innings_pitched_per_game": _to_optional_decimal(stat.get("inningsPitchedPerGame")),
                    "flyball_percentage": _to_optional_decimal(stat.get("flyballPercentage")),
                    "raw_data": {"source": "mlb-statsapi-seasonAdvanced", "split": split},
                },
            )
            summary["advanced_pitching"] += 1
        time.sleep(sleep_seconds)
    return summary


def import_statsapi_fielding_stats(
    start_year: int,
    end_year: int,
    limit: int | None = None,
    session: requests.Session | None = None,
    sleep_seconds: float = 0.2,
    profile_cache: dict[str, dict] | None = None,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """
    功能：匯入 MLB 官方年度守備資料。
    目的：建立 Player 與 FieldingStat，提供守備率、捕手阻殺率與守位 feature。
    """
    summary = {"players": 0, "created": 0, "updated": 0, "fielding": 0, "profile_requests": 0}
    session = session or requests.Session()
    profile_cache = profile_cache if profile_cache is not None else {}

    for season in range(start_year, end_year + 1):
        splits = fetch_statsapi_splits("fielding", season, session=session)
        if limit:
            splits = splits[:limit]
        summary["profile_requests"] += _prefetch_player_profiles(
            splits,
            session,
            profile_cache,
            batch_size=profile_batch_size,
        )
        if progress_callback:
            progress_callback("fielding", season, len(splits))

        for split in splits:
            stat = split.get("stat") or {}
            position = _fielding_position(split, stat)
            default_position = position if position in VALID_POSITIONS else "OF"
            player, created = _player_from_split(split, default_position, profile_cache=profile_cache)
            if created:
                summary["created"] += 1
            else:
                summary["updated"] += 1
            summary["players"] += 1

            team = split.get("team") or {}
            team_no = _team_no(team)
            caught_stealing = _to_int(stat.get("caughtStealing"))
            stolen_bases_allowed = _to_int(stat.get("stolenBases"))

            FieldingStat.objects.update_or_create(
                player=player,
                season=season,
                team_no=team_no,
                position=position,
                defaults={
                    "team_name": team.get("name") or team_no,
                    "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
                    "games": _to_int(stat.get("gamesPlayed") or stat.get("games")),
                    "total_year_games": _to_int(stat.get("gamesPlayed") or stat.get("games")),
                    "chances": _to_int(stat.get("chances")),
                    "putouts": _to_int(stat.get("putOuts") or stat.get("putouts")),
                    "assists": _to_int(stat.get("assists")),
                    "errors": _to_int(stat.get("errors")),
                    "double_plays": _to_int(stat.get("doublePlays")),
                    "triple_plays": _to_int(stat.get("triplePlays")),
                    "passed_balls": _to_int(stat.get("passedBall") or stat.get("passedBalls")),
                    "caught_stealing": caught_stealing,
                    "stolen_bases_allowed": stolen_bases_allowed,
                    "caught_stealing_pct": _to_caught_stealing_pct(caught_stealing, stolen_bases_allowed, stat),
                    "fielding_pct": _to_decimal(stat.get("fielding") or stat.get("fieldingPercentage")),
                    "raw_data": {
                        "source": "mlb-statsapi",
                        "split": split,
                    },
                },
            )
            summary["fielding"] += 1
        time.sleep(sleep_seconds)
    return summary


def import_statsapi_mlb_stats(
    start_year: int = 2010,
    end_year: int = 2026,
    include_batting: bool = True,
    include_pitching: bool = True,
    include_fielding: bool = False,
    include_advanced_batting: bool = False,
    include_advanced_pitching: bool = False,
    limit: int | None = None,
    sleep_seconds: float = 0.2,
    profile_batch_size: int = 100,
    progress_callback: Callable[[str, int, int], None] | None = None,
) -> dict:
    """
    功能：透過 MLB 官方 Stats API 匯入年度打擊、投球與守備資料。
    目的：作為被 HTML 來源 403 時的穩定替代資料來源。
    """
    summary = {
        "players": 0,
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "batting": 0,
        "pitching": 0,
        "fielding": 0,
        "advanced_batting": 0,
        "advanced_pitching": 0,
        "profile_requests": 0,
        "errors": [],
    }
    session = requests.Session()
    profile_cache = {}

    if include_batting:
        try:
            batting = import_statsapi_batting_stats(
                start_year,
                end_year,
                limit,
                session,
                sleep_seconds,
                profile_cache=profile_cache,
                profile_batch_size=profile_batch_size,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            summary["skipped"] += 1
            summary["errors"].append(f"Stats API batting import failed: {exc}")
        else:
            for key in ("players", "created", "updated", "batting"):
                summary[key] += batting[key]
            summary["profile_requests"] += batting["profile_requests"]

    if include_pitching:
        try:
            pitching = import_statsapi_pitching_stats(
                start_year,
                end_year,
                limit,
                session,
                sleep_seconds,
                profile_cache=profile_cache,
                profile_batch_size=profile_batch_size,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            summary["skipped"] += 1
            summary["errors"].append(f"Stats API pitching import failed: {exc}")
        else:
            for key in ("players", "created", "updated", "pitching"):
                summary[key] += pitching[key]
            summary["profile_requests"] += pitching["profile_requests"]

    if include_advanced_batting:
        try:
            advanced_batting = import_statsapi_advanced_batting_stats(
                start_year,
                end_year,
                limit,
                session,
                sleep_seconds,
                profile_cache=profile_cache,
                profile_batch_size=profile_batch_size,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            summary["skipped"] += 1
            summary["errors"].append(f"Stats API advanced batting import failed: {exc}")
        else:
            for key in ("players", "created", "updated", "advanced_batting"):
                summary[key] += advanced_batting[key]
            summary["profile_requests"] += advanced_batting["profile_requests"]

    if include_advanced_pitching:
        try:
            advanced_pitching = import_statsapi_advanced_pitching_stats(
                start_year,
                end_year,
                limit,
                session,
                sleep_seconds,
                profile_cache=profile_cache,
                profile_batch_size=profile_batch_size,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            summary["skipped"] += 1
            summary["errors"].append(f"Stats API advanced pitching import failed: {exc}")
        else:
            for key in ("players", "created", "updated", "advanced_pitching"):
                summary[key] += advanced_pitching[key]
            summary["profile_requests"] += advanced_pitching["profile_requests"]

    if include_fielding:
        try:
            fielding = import_statsapi_fielding_stats(
                start_year,
                end_year,
                limit,
                session,
                sleep_seconds,
                profile_cache=profile_cache,
                profile_batch_size=profile_batch_size,
                progress_callback=progress_callback,
            )
        except Exception as exc:
            summary["skipped"] += 1
            summary["errors"].append(f"Stats API fielding import failed: {exc}")
        else:
            for key in ("players", "created", "updated", "fielding"):
                summary[key] += fielding[key]
            summary["profile_requests"] += fielding["profile_requests"]

    return summary
