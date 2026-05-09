"""
Player dashboard views.

說明:
提供一個 HTML 頁面，輸入球員姓名後可查詢 Player、BattingStat、PitchingStat、
FieldingStat 與 ContractSalary 資料，並可透過按鈕訓練平均年薪隨機森林模型。

執行方式:
python manage.py runserver
開啟 http://127.0.0.1:8000/
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from django.db.models import Avg, Q
from django.shortcuts import render

from baseball_data.ml.salary_random_forest import train_salary_random_forest
from baseball_data.models import BattingStat, ContractSalary, FieldingStat, PitchingStat, Player


def player_dashboard(request):
    """
    說明:
    顯示球員查詢與模型訓練頁面。GET 參數 `q` 用來搜尋球員姓名；
    POST action=train_salary_model 會訓練隨機森林模型並回傳 MAE、RMSE、R2。

    執行方式:
    python manage.py runserver
    瀏覽器開啟 http://127.0.0.1:8000/?q=Shohei%20Ohtani
    """
    query = request.GET.get("q", "").strip()
    selected_player = _find_player(query) if query else None
    player_context = _build_player_context(selected_player) if selected_player else None
    model_result = None
    model_error = ""

    if request.method == "POST" and request.POST.get("action") == "train_salary_model":
        try:
            result = train_salary_random_forest(
                output_path=Path("artifacts") / "salary_random_forest.joblib",
            )
            model_result = {
                "rows": result.metrics["rows"],
                "features": result.metrics["features"],
                "train_rows": result.metrics["train_rows"],
                "test_rows": result.metrics["test_rows"],
                "mae": _format_number(result.metrics["mae"]),
                "rmse": _format_number(result.metrics["rmse"]),
                "r2": "N/A" if result.metrics["r2"] is None else f"{result.metrics['r2']:.4f}",
                "output_path": result.output_path,
            }
        except ValueError as exc:
            model_error = str(exc)

    context = {
        "query": query,
        "player_context": player_context,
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
    return str(value)


def _format_money(value: Any) -> str:
    return f"{float(value):,.2f}"


def _format_number(value: Any) -> str:
    return f"{float(value):,.3f}".rstrip("0").rstrip(".")
