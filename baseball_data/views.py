"""
Player dashboard views.

說明:
提供一個 HTML 頁面，輸入球員姓名後可查詢 Player、BattingStat、PitchingStat、
FieldingStat 與 ContractSalary 資料，也可選擇球員、成績年度與自變數欄位，
以後續年度的平均年薪作為因變數訓練隨機森林模型。

執行方式:
python manage.py runserver
開啟 http://127.0.0.1:8000/
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.db.models import Avg, Q
from django.shortcuts import render

from baseball_data.ml.salary_random_forest import (
    DEFAULT_CUSTOM_FEATURE_KEYS,
    TARGET_COLUMN,
    get_feature_labels,
    get_salary_feature_groups,
    train_custom_salary_random_forest,
)
from baseball_data.models import BattingStat, ContractSalary, FieldingStat, PitchingStat, Player


DEFAULT_FEATURE_START_YEAR = 2018
DEFAULT_FEATURE_END_YEAR = 2022
DEFAULT_TEST_SIZE = 0.2
DEFAULT_N_ESTIMATORS = 300


def player_dashboard(request):
    """
    說明:
    顯示球員查詢與模型訓練頁面。GET 參數 `q` 用來搜尋球員姓名；
    POST action=train_salary_model 會依表單指定的自變數、球員與年度訓練模型。

    執行方式:
    python manage.py runserver
    瀏覽器開啟 http://127.0.0.1:8000/?q=Shohei%20Ohtani
    """
    query = request.GET.get("q", "").strip()
    selected_player = _find_player(query) if query else None
    player_context = _build_player_context(selected_player) if selected_player else None
    post_data = request.POST if request.method == "POST" else None
    model_form = _build_model_form(post_data)
    model_result = None
    model_error = ""

    if request.method == "POST" and request.POST.get("action") == "train_salary_model":
        try:
            selected_features = request.POST.getlist("feature")
            feature_start_year = _parse_int(request.POST, "feature_start_year", "自變數起始年")
            feature_end_year = _parse_int(request.POST, "feature_end_year", "自變數結束年")
            target_start_year = feature_end_year + 1
            target_end_year = _parse_optional_int(request.POST, "target_end_year", "薪資結束年")
            test_size = _parse_float(request.POST, "test_size", "測試集比例")
            n_estimators = _parse_int(request.POST, "n_estimators", "決策樹數量")
            player_ids, matched_players = _resolve_player_filter(request.POST.get("player_filter", ""))

            result = train_custom_salary_random_forest(
                feature_keys=selected_features,
                feature_start_year=feature_start_year,
                feature_end_year=feature_end_year,
                target_start_year=target_start_year,
                target_end_year=target_end_year,
                player_ids=player_ids,
                output_path=Path("artifacts") / "salary_random_forest_custom.joblib",
                test_size=test_size,
                n_estimators=n_estimators,
            )
            model_result = {
                "rows": result.metrics["rows"],
                "features": result.metrics["features"],
                "train_rows": result.metrics["train_rows"],
                "test_rows": result.metrics["test_rows"],
                "mae": _format_money(result.metrics["mae"]),
                "rmse": _format_money(result.metrics["rmse"]),
                "r2": "N/A" if result.metrics["r2"] is None else f"{result.metrics['r2']:.4f}",
                "feature_years": f"{feature_start_year}-{feature_end_year}",
                "target_years": f"{target_start_year}-{target_end_year}" if target_end_year else f"{target_start_year}+",
                "selected_features": get_feature_labels(selected_features),
                "player_scope": f"{len(matched_players)} 位指定球員" if matched_players else "全部符合資料條件的球員",
                "matched_players": matched_players,
                "output_path": result.output_path,
                "preview": _dataset_preview(result.dataset),
            }
        except ValueError as exc:
            model_error = str(exc)

    context = {
        "query": query,
        "player_context": player_context,
        "model_form": model_form,
        "model_result": model_result,
        "model_error": model_error,
    }
    return render(request, "baseball_data/player_dashboard.html", context)


def _find_player(query: str) -> Player | None:
    parts = query.split()
    filters = Q(first_name__icontains=query) | Q(last_name__icontains=query)
    if len(parts) >= 2:
        filters |= Q(first_name__icontains=parts[0], last_name__icontains=parts[-1])

    candidates = Player.objects.filter(filters).select_related("team", "nationality").order_by("last_name", "first_name")
    lowered_query = query.casefold()
    for player in candidates:
        if str(player).casefold() == lowered_query:
            return player
    return candidates.first()


def _build_player_context(player: Player) -> dict[str, Any]:
    salaries = ContractSalary.objects.filter(player=player).select_related("team").order_by("-season")
    average_salary = salaries.aggregate(value=Avg("salary"))["value"]

    return {
        "player": player,
        "profile": [
            ("Name", str(player)),
            ("League", player.league),
            ("Position", player.position),
            ("Team", player.team.name if player.team else "-"),
            ("Nationality", str(player.nationality) if player.nationality else "-"),
            ("Birth date", player.birth_date or "-"),
            ("Average salary", _format_money(average_salary) if average_salary is not None else "-"),
        ],
        "batting_rows": _model_rows(
            BattingStat.objects.filter(player=player).order_by("-season", "team_no")[:10],
            ["season", "team_name", "games", "plate_appearances", "hits", "hrs", "rbi", "walks", "k", "avg", "obp", "slg", "ops"],
        ),
        "pitching_rows": _model_rows(
            PitchingStat.objects.filter(player=player).order_by("-season", "team_no")[:10],
            ["season", "team_name", "games", "starts", "wins", "loses", "saves", "innings_pitched", "k", "walks", "era", "whip"],
        ),
        "fielding_rows": _model_rows(
            FieldingStat.objects.filter(player=player).order_by("-season", "team_no", "position")[:10],
            ["season", "team_name", "position", "games", "chances", "putouts", "assists", "errors", "double_plays", "fielding_pct"],
        ),
        "salary_rows": _model_rows(
            salaries[:10],
            ["season", "team", "salary", "currency", "contract_type"],
        ),
    }


def _build_model_form(data=None) -> dict[str, Any]:
    if data is None:
        selected_features = list(DEFAULT_CUSTOM_FEATURE_KEYS)
        values = {
            "feature_start_year": str(DEFAULT_FEATURE_START_YEAR),
            "feature_end_year": str(DEFAULT_FEATURE_END_YEAR),
            "target_end_year": "",
            "test_size": str(DEFAULT_TEST_SIZE),
            "n_estimators": str(DEFAULT_N_ESTIMATORS),
            "player_filter": "",
        }
    else:
        selected_features = data.getlist("feature")
        values = {
            "feature_start_year": data.get("feature_start_year", ""),
            "feature_end_year": data.get("feature_end_year", ""),
            "target_end_year": data.get("target_end_year", ""),
            "test_size": data.get("test_size", ""),
            "n_estimators": data.get("n_estimators", ""),
            "player_filter": data.get("player_filter", ""),
        }

    return {
        **values,
        "selected_features": selected_features,
        "feature_groups": _feature_groups_with_checked(selected_features),
    }


def _feature_groups_with_checked(selected_features: list[str]) -> list[dict[str, Any]]:
    selected = set(selected_features)
    groups = []
    for group in get_salary_feature_groups():
        fields = []
        for field in group["fields"]:
            fields.append({**field, "checked": field["key"] in selected})
        groups.append({**group, "fields": fields})
    return groups


def _resolve_player_filter(raw_text: str) -> tuple[list[int] | None, list[str]]:
    names = [name.strip() for name in re.split(r"[\n,;，；]+", raw_text) if name.strip()]
    if not names:
        return None, []

    player_ids: list[int] = []
    matched_players: list[str] = []
    missing: list[str] = []
    for name in names:
        player = _find_player(name)
        if not player:
            missing.append(name)
            continue
        if player.id not in player_ids:
            player_ids.append(player.id)
            matched_players.append(str(player))

    if missing:
        raise ValueError(f"找不到指定球員：{', '.join(missing)}")
    return player_ids, matched_players


def _parse_int(data, key: str, label: str) -> int:
    raw_value = data.get(key, "").strip()
    if raw_value == "":
        raise ValueError(f"請填寫{label}。")
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{label}必須是整數。") from exc
    if value <= 0:
        raise ValueError(f"{label}必須大於 0。")
    return value


def _parse_optional_int(data, key: str, label: str) -> int | None:
    raw_value = data.get(key, "").strip()
    if raw_value == "":
        return None
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{label}必須是整數。") from exc
    if value <= 0:
        raise ValueError(f"{label}必須大於 0。")
    return value


def _parse_float(data, key: str, label: str) -> float:
    raw_value = data.get(key, "").strip()
    if raw_value == "":
        raise ValueError(f"請填寫{label}。")
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{label}必須是數字。") from exc
    if not 0 < value < 1:
        raise ValueError(f"{label}必須介於 0 與 1 之間。")
    return value


def _dataset_preview(dataset, limit: int = 8) -> dict[str, Any]:
    if dataset.empty:
        return {"headers": [], "rows": []}

    feature_columns = [column for column in dataset.columns if column not in {"player_id", "player_name", TARGET_COLUMN}]
    columns = ["player_name", TARGET_COLUMN, *feature_columns[:5]]
    preview = dataset.loc[:, columns].head(limit)
    return {
        "headers": [column.replace("_", " ").title() for column in columns],
        "rows": [[_display_value(value) for value in row] for row in preview.itertuples(index=False, name=None)],
    }


def _model_rows(records, fields: list[str]) -> dict[str, Any]:
    return {
        "headers": [field.replace("_", " ").title() for field in fields],
        "rows": [[_display_value(getattr(record, field)) for field in fields] for record in records],
    }


def _display_value(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, Decimal):
        return _format_number(value)
    if isinstance(value, float):
        return _format_number(value)
    return str(value)


def _format_money(value: Any) -> str:
    return f"{float(value):,.2f}"


def _format_number(value: Any) -> str:
    return f"{float(value):,.3f}".rstrip("0").rstrip(".")
