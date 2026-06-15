import json
import math
from statistics import mean

from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from baseball_data.ml.training import get_feature_options, get_position_options, train_salary_model
from baseball_data.models import (
    AdvancedBattingStat,
    AdvancedPitchingStat,
    BattingStat,
    ContractSalary,
    FieldingStat,
    PitchingStat,
    Player,
    Team,
)


CAREER_STATUS_LABELS = {
    Player.CareerStatus.ACTIVE: "現役",
    Player.CareerStatus.HISTORICAL: "歷史球員",
    Player.CareerStatus.UNKNOWN: "狀態未知",
}
MLB_LEAGUE_LABELS = {
    Team.MLBLeague.AMERICAN: "美國聯盟",
    Team.MLBLeague.NATIONAL: "國家聯盟",
    Team.MLBLeague.UNKNOWN: "聯盟未知",
}

HITTER_COMPARISON_METRICS = (
    ("avg", "AVG", True),
    ("obp", "OBP", True),
    ("slg", "SLG", True),
    ("ops", "OPS", True),
    ("ops_plus", "OPS+", True),
    ("hrs", "HR", True),
    ("rbi", "RBI", True),
    ("stolen_bases", "SB", True),
)
PITCHER_COMPARISON_METRICS = (
    ("era", "ERA", False),
    ("whip", "WHIP", False),
    ("era_plus", "ERA+", True),
    ("wins", "W", True),
    ("saves", "SV", True),
    ("k", "K", True),
)
HITTER_ADVANCED_COMPARISON_METRICS = (
    ("babip", "BABIP", True),
    ("isolated_power", "ISO", True),
    ("pitches_per_plate_appearance", "P/PA", True),
    ("walks_per_plate_appearance", "BB/PA", True),
    ("strikeouts_per_plate_appearance", "K/PA", False),
    ("home_runs_per_plate_appearance", "HR/PA", True),
    ("walks_per_strikeout", "BB/K", True),
)
PITCHER_ADVANCED_COMPARISON_METRICS = (
    ("babip", "BABIP", False),
    ("obp_against", "OBP-A", False),
    ("slg_against", "SLG-A", False),
    ("ops_against", "OPS-A", False),
    ("strikeouts_per_nine", "K/9", True),
    ("walks_per_nine", "BB/9", False),
    ("home_runs_per_nine", "HR/9", False),
    ("hits_per_nine", "H/9", False),
    ("strikeout_walk_ratio", "K/BB", True),
    ("strikeout_minus_walk_percentage", "K-BB%", True),
    ("whiff_percentage", "Whiff%", True),
    ("strike_percentage", "Strike%", True),
    ("pitches_per_inning", "P/IP", False),
    ("quality_starts", "QS", True),
)
FIELDING_COMPARISON_METRICS = (
    ("fielding_pct", "守備率", True),
)
CATCHER_FIELDING_COMPARISON_METRICS = (
    ("fielding_pct", "守備率", True),
    ("caught_stealing_pct", "阻殺率", True),
)


def _career_status_filter(request) -> str:
    return request.GET.get("career_status", "").strip().upper()


def _career_status_error(career_status: str) -> JsonResponse | None:
    allowed = {Player.CareerStatus.ACTIVE, Player.CareerStatus.HISTORICAL}
    if career_status and career_status not in allowed:
        return JsonResponse({"error": "career_status must be ACTIVE or HISTORICAL"}, status=400)
    return None


def _mlb_league_filter(request) -> str:
    return request.GET.get("mlb_league", "").strip().upper()


def _mlb_league_error(mlb_league: str) -> JsonResponse | None:
    allowed = {Team.MLBLeague.AMERICAN, Team.MLBLeague.NATIONAL}
    if mlb_league and mlb_league not in allowed:
        return JsonResponse({"error": "mlb_league must be AL or NL"}, status=400)
    return None


@ensure_csrf_cookie
def training_dashboard(request):
    """
    功能：顯示合約薪資模型訓練頁。
    目的：讓使用者選球員、選 feature，並執行隨機森林訓練。
    """
    return render(request, "baseball_data/training_dashboard.html")


@require_GET
def feature_options_api(request):
    """
    功能：回傳投手或野手可訓練 feature。
    目的：前端切換角色時動態更新 feature 勾選清單。
    """
    role = request.GET.get("role", "hitter")
    position = request.GET.get("position", "").strip().upper()
    if role not in {"hitter", "pitcher"}:
        return JsonResponse({"error": "role must be hitter or pitcher"}, status=400)
    position_options = get_position_options(role)
    allowed_positions = {option["value"] for option in position_options}
    if position and position not in allowed_positions:
        return JsonResponse({"error": "position is not valid for the selected role"}, status=400)
    return JsonResponse(
        {
            "features": get_feature_options(role, position),
            "positions": position_options,
        }
    )


@require_GET
def contract_players_api(request):
    """
    功能：回傳已有合約資料的 MLB 球員。
    目的：支援下拉/關鍵字選取訓練樣本。
    """
    role = request.GET.get("role", "hitter")
    position = request.GET.get("position", "").strip().upper()
    career_status = _career_status_filter(request)
    mlb_league = _mlb_league_filter(request)
    query = request.GET.get("q", "").strip()
    try:
        start_year = int(request.GET.get("start_year") or 2010)
        end_year = int(request.GET.get("end_year") or 2026)
    except (TypeError, ValueError):
        return JsonResponse({"error": "start_year and end_year must be numbers"}, status=400)

    if role not in {"hitter", "pitcher"}:
        return JsonResponse({"error": "role must be hitter or pitcher"}, status=400)
    career_status_error = _career_status_error(career_status)
    if career_status_error:
        return career_status_error
    mlb_league_error = _mlb_league_error(mlb_league)
    if mlb_league_error:
        return mlb_league_error
    allowed_positions = {option["value"] for option in get_position_options(role)}
    if position and position not in allowed_positions:
        return JsonResponse({"error": "position is not valid for the selected role"}, status=400)
    if start_year > end_year:
        return JsonResponse({"error": "start_year must be earlier than or equal to end_year"}, status=400)

    players = Player.objects.filter(
        league="MLB",
        contract_salaries__isnull=False,
        contract_salaries__signing_year__gte=start_year,
        contract_salaries__signing_year__lte=end_year,
    ).annotate(
        contract_count=Count(
            "contract_salaries",
            filter=Q(
                contract_salaries__signing_year__gte=start_year,
                contract_salaries__signing_year__lte=end_year,
            ),
            distinct=True,
        )
    ).distinct()

    if role == "pitcher":
        players = players.filter(position="P")
    else:
        players = players.exclude(position="P")
        if position:
            players = players.filter(position=position)
    if career_status:
        players = players.filter(career_status=career_status)
    if mlb_league:
        players = players.filter(team__mlb_league=mlb_league)

    if query:
        players = players.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(team__name__icontains=query)
        )

    data = [
        {
            "id": player.id,
            "name": str(player),
            "position": player.position,
            "team": player.team.name if player.team else "",
            "career_status": player.career_status,
            "career_status_label": CAREER_STATUS_LABELS[player.career_status],
            "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
            "mlb_league_label": MLB_LEAGUE_LABELS[
                player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN
            ],
            "contract_count": player.contract_count,
        }
        for player in players.order_by("last_name", "first_name")[:100]
    ]
    return JsonResponse({"players": data})


@require_GET
def player_filter_options_api(request):
    """
    功能：回傳球員查詢頁可用的球隊與守位選項。
    目的：讓前端可依球隊、守位篩選 MLB 球員。
    """
    teams = [
        {"id": team.id, "name": team.name}
        for team in Team.objects.filter(players__league="MLB").distinct().order_by("name")
    ]
    position_labels = dict(Player.POSITION_CHOICES)
    positions = [
        {"value": position, "label": position_labels.get(position, position)}
        for position in Player.objects.filter(league="MLB")
        .exclude(position="")
        .values_list("position", flat=True)
        .distinct()
        .order_by("position")
    ]
    return JsonResponse({"teams": teams, "positions": positions})


@require_GET
def player_search_api(request):
    """
    功能：依球隊、守位與關鍵字搜尋 MLB 球員。
    目的：提供球員成績查詢頁的可選球員名單。
    """
    query = request.GET.get("q", "").strip()
    team_id = request.GET.get("team_id", "").strip()
    position = request.GET.get("position", "").strip()
    career_status = _career_status_filter(request)
    mlb_league = _mlb_league_filter(request)

    career_status_error = _career_status_error(career_status)
    if career_status_error:
        return career_status_error
    mlb_league_error = _mlb_league_error(mlb_league)
    if mlb_league_error:
        return mlb_league_error

    players = Player.objects.filter(league="MLB").select_related("team").annotate(
        contract_count=Count("contract_salaries", distinct=True),
        batting_count=Count("batting_stats", distinct=True),
        pitching_count=Count("pitching_stats", distinct=True),
    )
    if team_id.isdigit():
        players = players.filter(team_id=int(team_id))
    if position:
        players = players.filter(position=position)
    if career_status:
        players = players.filter(career_status=career_status)
    if mlb_league:
        players = players.filter(team__mlb_league=mlb_league)
    if query:
        players = players.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(team__name__icontains=query)
        )

    data = [
        {
            "id": player.id,
            "name": str(player),
            "position": player.position,
            "team": player.team.name if player.team else "",
            "career_status": player.career_status,
            "career_status_label": CAREER_STATUS_LABELS[player.career_status],
            "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
            "mlb_league_label": MLB_LEAGUE_LABELS[
                player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN
            ],
            "contract_count": player.contract_count,
            "stat_count": player.pitching_count if player.position == "P" else player.batting_count,
        }
        for player in players.order_by("last_name", "first_name")[:100]
    ]
    return JsonResponse({"players": data})


def _request_player_ids(request) -> list[int]:
    raw_ids = request.GET.getlist("player_ids")
    if not raw_ids and request.GET.get("player_ids"):
        raw_ids = request.GET.get("player_ids", "").split(",")
    return [int(value) for value in raw_ids if str(value).isdigit()]


def _batting_row(stat: BattingStat) -> dict:
    return {
        "season": stat.season,
        "team": stat.team_name or stat.team_no,
        "mlb_league": stat.mlb_league,
        "mlb_league_label": MLB_LEAGUE_LABELS[stat.mlb_league],
        "games": stat.games,
        "plate_appearances": stat.plate_appearances,
        "avg": float(stat.avg or 0),
        "obp": float(stat.obp or 0),
        "slg": float(stat.slg or 0),
        "ops": float(stat.ops or 0),
        "ops_plus": stat.ops_plus,
        "war": float(stat.war or 0),
        "hrs": stat.hrs,
        "rbi": stat.rbi,
        "stolen_bases": stat.stolen_bases,
    }


def _pitching_row(stat: PitchingStat) -> dict:
    return {
        "season": stat.season,
        "team": stat.team_name or stat.team_no,
        "mlb_league": stat.mlb_league,
        "mlb_league_label": MLB_LEAGUE_LABELS[stat.mlb_league],
        "games": stat.games,
        "starts": stat.starts,
        "innings_pitched": float(stat.innings_pitched or 0),
        "wins": stat.wins,
        "loses": stat.loses,
        "saves": stat.saves,
        "era": float(stat.era or 0),
        "era_plus": stat.era_plus,
        "whip": float(stat.whip or 0),
        "war": float(stat.war or 0),
        "k": stat.k,
    }


def _optional_number(value) -> float | int | None:
    if value is None:
        return None
    return float(value)


def _advanced_batting_row(stat: AdvancedBattingStat) -> dict:
    return {
        "season": stat.season,
        "team": stat.team_name or stat.team_no,
        "mlb_league": stat.mlb_league,
        "mlb_league_label": MLB_LEAGUE_LABELS[stat.mlb_league],
        "babip": _optional_number(stat.babip),
        "isolated_power": _optional_number(stat.isolated_power),
        "pitches_per_plate_appearance": _optional_number(stat.pitches_per_plate_appearance),
        "walks_per_plate_appearance": _optional_number(stat.walks_per_plate_appearance),
        "strikeouts_per_plate_appearance": _optional_number(stat.strikeouts_per_plate_appearance),
        "home_runs_per_plate_appearance": _optional_number(stat.home_runs_per_plate_appearance),
        "walks_per_strikeout": _optional_number(stat.walks_per_strikeout),
        "total_swings": stat.total_swings,
        "swing_and_misses": stat.swing_and_misses,
    }


def _advanced_pitching_row(stat: AdvancedPitchingStat) -> dict:
    return {
        "season": stat.season,
        "team": stat.team_name or stat.team_no,
        "mlb_league": stat.mlb_league,
        "mlb_league_label": MLB_LEAGUE_LABELS[stat.mlb_league],
        "babip": _optional_number(stat.babip),
        "obp_against": _optional_number(stat.obp_against),
        "slg_against": _optional_number(stat.slg_against),
        "ops_against": _optional_number(stat.ops_against),
        "strikeouts_per_nine": _optional_number(stat.strikeouts_per_nine),
        "walks_per_nine": _optional_number(stat.walks_per_nine),
        "home_runs_per_nine": _optional_number(stat.home_runs_per_nine),
        "hits_per_nine": _optional_number(stat.hits_per_nine),
        "strikeout_walk_ratio": _optional_number(stat.strikeout_walk_ratio),
        "strikeout_minus_walk_percentage": _optional_number(stat.strikeout_minus_walk_percentage),
        "whiff_percentage": _optional_number(stat.whiff_percentage),
        "strike_percentage": _optional_number(stat.strike_percentage),
        "pitches_per_inning": _optional_number(stat.pitches_per_inning),
        "quality_starts": stat.quality_starts,
    }


def _fielding_row(stat: FieldingStat) -> dict:
    return {
        "season": stat.season,
        "team": stat.team_name or stat.team_no,
        "mlb_league": stat.mlb_league,
        "mlb_league_label": MLB_LEAGUE_LABELS[stat.mlb_league],
        "position": stat.position,
        "games": stat.games,
        "chances": stat.chances,
        "putouts": stat.putouts,
        "assists": stat.assists,
        "errors": stat.errors,
        "double_plays": stat.double_plays,
        "triple_plays": stat.triple_plays,
        "passed_balls": stat.passed_balls,
        "caught_stealing": stat.caught_stealing,
        "stolen_bases_allowed": stat.stolen_bases_allowed,
        "caught_stealing_pct": _optional_number(stat.caught_stealing_pct),
        "fielding_pct": _optional_number(stat.fielding_pct),
    }


def _money(value) -> float | None:
    return float(value) if value is not None else None


def _contract_row(contract: ContractSalary) -> dict:
    return {
        "season": contract.season,
        "signing_year": contract.signing_year,
        "contract_start_year": contract.contract_start_year,
        "contract_end_year": contract.contract_end_year,
        "team": contract.team.name if contract.team else "",
        "salary": _money(contract.salary),
        "total_value": _money(contract.total_value),
        "contract_years": contract.contract_years,
        "annual_average_value": _money(contract.annual_average_value),
        "currency": contract.currency,
        "contract_type": contract.contract_type,
        "source_url": contract.source_url,
    }


def _stats_queryset(player: Player, role: str, start_year: int | None = None, end_year: int | None = None):
    model = PitchingStat if role == "pitcher" else BattingStat
    queryset = model.objects.filter(player=player)
    if start_year is not None:
        queryset = queryset.filter(season__gte=start_year)
    if end_year is not None:
        queryset = queryset.filter(season__lte=end_year)
    return queryset.order_by("-season", "team_no")


def _stats_rows(player: Player, role: str, start_year: int | None = None, end_year: int | None = None, limit: int | None = None):
    serializer = _pitching_row if role == "pitcher" else _batting_row
    queryset = _stats_queryset(player, role, start_year=start_year, end_year=end_year)
    if limit:
        queryset = queryset[:limit]
    return [serializer(stat) for stat in queryset]


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    index = (len(ordered) - 1) * percentile
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    weight = index - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _comparison_value(value) -> float | None:
    if value is None:
        return None
    return float(value)


def _model_league_comparison_rows(
    records,
    model,
    metric_specs,
    group: str,
    qualification_filters: dict,
    position_specific: bool = False,
) -> list[dict]:
    cache = {}
    comparisons = []

    for record in records:
        league = record.mlb_league
        if league == Team.MLBLeague.UNKNOWN:
            continue
        position = record.position if position_specific else ""
        cache_key = (record.season, league, position)
        if cache_key not in cache:
            queryset = model.objects.filter(
                season=record.season,
                mlb_league=league,
                **qualification_filters,
            )
            if position_specific:
                queryset = queryset.filter(position=position)
            cache[cache_key] = list(queryset.values(*(key for key, _, _ in metric_specs)))

        population = cache[cache_key]
        metrics = []
        for key, label, higher_is_better in metric_specs:
            values = [
                number
                for row in population
                if (number := _comparison_value(row.get(key))) is not None
                and (key not in {"ops_plus", "era_plus"} or number > 0)
            ]
            player_value = _comparison_value(getattr(record, key, None))
            if player_value is None or not values:
                continue
            percentile = 0.80 if higher_is_better else 0.20
            metrics.append(
                {
                    "key": key,
                    "label": label,
                    "player_value": round(player_value, 3),
                    "league_average": round(mean(values), 3),
                    "pr80": round(_percentile(values, percentile), 3),
                    "higher_is_better": higher_is_better,
                }
            )
        if metrics:
            comparisons.append(
                {
                    "season": record.season,
                    "team": record.team_name or record.team_no,
                    "group": group,
                    "mlb_league": league,
                    "mlb_league_label": MLB_LEAGUE_LABELS[league],
                    "position": position,
                    "sample_size": len(population),
                    "metrics": metrics,
                }
            )
    return comparisons


def _league_comparison_rows(stats, role: str) -> list[dict]:
    model = PitchingStat if role == "pitcher" else BattingStat
    metric_specs = PITCHER_COMPARISON_METRICS if role == "pitcher" else HITTER_COMPARISON_METRICS
    qualification_filters = {"innings_pitched__gt": 0} if role == "pitcher" else {"plate_appearances__gt": 0}
    return _model_league_comparison_rows(
        stats,
        model,
        metric_specs,
        "一般投球" if role == "pitcher" else "一般打擊",
        qualification_filters,
    )


def _advanced_league_comparison_rows(stats, role: str) -> list[dict]:
    model = AdvancedPitchingStat if role == "pitcher" else AdvancedBattingStat
    metric_specs = (
        PITCHER_ADVANCED_COMPARISON_METRICS
        if role == "pitcher"
        else HITTER_ADVANCED_COMPARISON_METRICS
    )
    qualification_filters = {"batters_faced__gt": 0} if role == "pitcher" else {"plate_appearances__gt": 0}
    return _model_league_comparison_rows(
        stats,
        model,
        metric_specs,
        "進階投球" if role == "pitcher" else "進階打擊",
        qualification_filters,
    )


def _fielding_league_comparison_rows(stats) -> list[dict]:
    comparisons = []
    for stat in stats:
        metric_specs = (
            CATCHER_FIELDING_COMPARISON_METRICS
            if stat.position == "C"
            else FIELDING_COMPARISON_METRICS
        )
        comparisons.extend(
            _model_league_comparison_rows(
                [stat],
                FieldingStat,
                metric_specs,
                "守備",
                {"chances__gt": 0},
                position_specific=True,
            )
        )
    return comparisons


def _advanced_stats_queryset(
    player: Player,
    role: str,
    start_year: int | None = None,
    end_year: int | None = None,
):
    model = AdvancedPitchingStat if role == "pitcher" else AdvancedBattingStat
    queryset = model.objects.filter(player=player)
    if start_year is not None:
        queryset = queryset.filter(season__gte=start_year)
    if end_year is not None:
        queryset = queryset.filter(season__lte=end_year)
    return queryset.order_by("-season", "team_no")


def _advanced_stats_rows(
    player: Player,
    role: str,
    start_year: int | None = None,
    end_year: int | None = None,
    limit: int | None = None,
):
    serializer = _advanced_pitching_row if role == "pitcher" else _advanced_batting_row
    queryset = _advanced_stats_queryset(player, role, start_year=start_year, end_year=end_year)
    if limit:
        queryset = queryset[:limit]
    return [serializer(stat) for stat in queryset]


def _fielding_positions(position: str) -> tuple[str, ...]:
    if position == "OF":
        return ("OF", "LF", "CF", "RF")
    if position == "IF":
        return ("IF", "1B", "2B", "3B", "SS")
    return (position,)


def _fielding_stats_queryset(
    player: Player,
    start_year: int | None = None,
    end_year: int | None = None,
):
    if not player.position or player.position == "DH":
        return FieldingStat.objects.none()

    queryset = FieldingStat.objects.filter(
        player=player,
        position__in=_fielding_positions(player.position),
    )
    if start_year is not None:
        queryset = queryset.filter(season__gte=start_year)
    if end_year is not None:
        queryset = queryset.filter(season__lte=end_year)
    return queryset.order_by("-season", "position", "team_no")


def _fielding_stats_rows(
    player: Player,
    start_year: int | None = None,
    end_year: int | None = None,
    limit: int | None = None,
):
    queryset = _fielding_stats_queryset(player, start_year=start_year, end_year=end_year)
    if limit:
        queryset = queryset[:limit]
    return [_fielding_row(stat) for stat in queryset]


def _training_stat_windows(player: Player, role: str, start_year: int, end_year: int) -> list[dict]:
    windows = []
    contracts = ContractSalary.objects.filter(
        player=player,
        signing_year__gte=start_year,
        signing_year__lte=end_year,
    ).select_related("team").order_by("-signing_year", "-season")

    for contract in contracts:
        if not contract.signing_year:
            continue
        history_start = contract.signing_year - 5
        history_end = contract.signing_year - 1
        windows.append(
            {
                "contract": _contract_row(contract),
                "history_start": history_start,
                "history_end": history_end,
                "stats": _stats_rows(player, role, start_year=history_start, end_year=history_end),
                "advanced_stats": _advanced_stats_rows(
                    player,
                    role,
                    start_year=history_start,
                    end_year=history_end,
                ),
                "fielding_stats": _fielding_stats_rows(
                    player,
                    start_year=history_start,
                    end_year=history_end,
                ),
            }
        )
    return windows


@require_GET
def player_stats_api(request):
    """
    功能：回傳已選球員的年度成績表。
    目的：前端在訓練前先讓使用者檢視樣本球員的成績資料。
    """
    mode = request.GET.get("mode", "query")
    role = request.GET.get("role", "hitter")
    player_ids = _request_player_ids(request)
    try:
        start_year = int(request.GET.get("start_year") or 2010)
        end_year = int(request.GET.get("end_year") or 2026)
    except (TypeError, ValueError):
        return JsonResponse({"error": "start_year and end_year must be numbers"}, status=400)

    if mode not in {"query", "training"}:
        return JsonResponse({"error": "mode must be query or training"}, status=400)
    if role not in {"hitter", "pitcher"}:
        return JsonResponse({"error": "role must be hitter or pitcher"}, status=400)
    if start_year > end_year:
        return JsonResponse({"error": "start_year must be earlier than or equal to end_year"}, status=400)
    if not player_ids:
        return JsonResponse({"players": []})

    players = Player.objects.filter(id__in=player_ids, league="MLB").select_related("team")
    if role == "pitcher":
        players = players.filter(position="P")
    else:
        players = players.exclude(position="P")

    data = []
    for player in players.order_by("last_name", "first_name"):
        player_data = {
            "id": player.id,
            "name": str(player),
            "position": player.position,
            "team": player.team.name if player.team else "",
            "career_status": player.career_status,
            "career_status_label": CAREER_STATUS_LABELS[player.career_status],
            "mlb_league": player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN,
            "mlb_league_label": MLB_LEAGUE_LABELS[
                player.team.mlb_league if player.team else Team.MLBLeague.UNKNOWN
            ],
        }
        if mode == "training":
            player_data["stat_windows"] = _training_stat_windows(player, role, start_year, end_year)
        else:
            stats = list(_stats_queryset(player, role)[:12])
            advanced_stats = list(_advanced_stats_queryset(player, role)[:12])
            fielding_stats = list(_fielding_stats_queryset(player)[:12])
            serializer = _pitching_row if role == "pitcher" else _batting_row
            advanced_serializer = _advanced_pitching_row if role == "pitcher" else _advanced_batting_row
            player_data["stats"] = [serializer(stat) for stat in stats]
            player_data["league_comparisons"] = (
                _league_comparison_rows(stats, role)
                + _advanced_league_comparison_rows(advanced_stats, role)
                + _fielding_league_comparison_rows(fielding_stats)
            )
            player_data["advanced_stats"] = [advanced_serializer(stat) for stat in advanced_stats]
            player_data["fielding_stats"] = [_fielding_row(stat) for stat in fielding_stats]
            player_data["contracts"] = [
                _contract_row(contract)
                for contract in ContractSalary.objects.filter(player=player)
                .select_related("team")
                .order_by("-signing_year", "-season")[:12]
            ]
        data.append(player_data)
    return JsonResponse({"players": data})


@require_POST
def train_salary_model_api(request):
    """
    功能：執行隨機森林合約薪資模型訓練。
    目的：以前端送出的 role、players、features 建立訓練結果 JSON。
    """
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON payload"}, status=400)

    role = payload.get("role", "hitter")
    position = str(payload.get("position", "")).strip().upper()
    player_ids = [int(value) for value in payload.get("player_ids", []) if str(value).isdigit()]
    features = [str(value) for value in payload.get("features", [])]
    try:
        start_year = int(payload.get("start_year") or 2010)
        end_year = int(payload.get("end_year") or 2026)
    except (TypeError, ValueError):
        return JsonResponse({"error": "start_year and end_year must be numbers"}, status=400)

    if role not in {"hitter", "pitcher"}:
        return JsonResponse({"error": "role must be hitter or pitcher"}, status=400)
    allowed_positions = {option["value"] for option in get_position_options(role)}
    if position and position not in allowed_positions:
        return JsonResponse({"error": "position is not valid for the selected role"}, status=400)
    if not player_ids:
        return JsonResponse({"error": "請至少選擇一位已有合約的球員"}, status=400)
    if start_year > end_year:
        return JsonResponse({"error": "start_year must be earlier than or equal to end_year"}, status=400)

    try:
        result = train_salary_model(
            role=role,
            player_ids=player_ids,
            selected_features=features,
            start_year=start_year,
            end_year=end_year,
            position=position,
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    return JsonResponse(result)
