"""
Random forest salary model utilities.

說明:
這個模組會把 Player、BattingStat、PitchingStat、FieldingStat 與 ContractSalary
彙整成機器學習資料。預設訓練會使用所有可數值化資料；自訂訓練則可指定球員、
成績年度區間、自變數欄位，並自動使用後續年度的平均 salary 作為因變數。

執行方式:
建議透過 Django management command 或 HTML dashboard 執行:
python manage.py train_salary_random_forest
python manage.py train_salary_random_forest --output artifacts/salary_random_forest.joblib
python manage.py runserver
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

import joblib
import numpy as np
import pandas as pd
from django.db.models import Avg, QuerySet
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

from baseball_data.models import BattingStat, ContractSalary, FieldingStat, PitchingStat, Player


PLAYER_CATEGORICAL_FIELDS = ("position", "league", "team_name", "nationality_code")
TARGET_COLUMN = "average_salary"

FEATURE_GROUPS: dict[str, dict[str, Any]] = {
    "batting": {
        "label": "打擊成績",
        "model": BattingStat,
        "fields": [
            ("games", "比賽場數", "sum"),
            ("plate_appearances", "打席", "sum"),
            ("at_bats", "打數", "sum"),
            ("runs", "得分", "sum"),
            ("hits", "安打", "sum"),
            ("single", "一壘安打", "sum"),
            ("double", "二壘安打", "sum"),
            ("triple", "三壘安打", "sum"),
            ("hrs", "全壘打", "sum"),
            ("total_bases", "壘打數", "sum"),
            ("rbi", "打點", "sum"),
            ("walks", "保送", "sum"),
            ("k", "三振", "sum"),
            ("hit_by_pitch", "觸身球", "sum"),
            ("sacrifice_hit", "犧牲短打", "sum"),
            ("sacrifice_fly", "犧牲飛球", "sum"),
            ("stolen_bases", "盜壘", "sum"),
            ("caught_stealing", "盜壘刺", "sum"),
            ("ground_into_double_play", "雙殺打", "sum"),
            ("goao", "滾飛比", "avg"),
            ("avg", "打擊率", "avg"),
            ("obp", "上壘率", "avg"),
            ("slg", "長打率", "avg"),
            ("ops", "攻擊指數 OPS", "avg"),
        ],
    },
    "pitching": {
        "label": "投球成績",
        "model": PitchingStat,
        "fields": [
            ("games", "出賽", "sum"),
            ("starts", "先發", "sum"),
            ("relief_appearances", "後援", "sum"),
            ("complete_games", "完投", "sum"),
            ("shutouts", "完封", "sum"),
            ("wins", "勝投", "sum"),
            ("loses", "敗投", "sum"),
            ("saves", "救援成功", "sum"),
            ("blown_saves", "救援失敗", "sum"),
            ("holds", "中繼成功", "sum"),
            ("innings_pitched", "投球局數", "sum"),
            ("batters_faced", "面對打席", "sum"),
            ("pitch_count", "投球數", "sum"),
            ("hits_allowed", "被安打", "sum"),
            ("homeruns_allowed", "被全壘打", "sum"),
            ("k", "三振", "sum"),
            ("walks", "保送", "sum"),
            ("intentional_walks", "故意四壞", "sum"),
            ("hit_by_pitch", "觸身球", "sum"),
            ("wild_pitches", "暴投", "sum"),
            ("balks", "投手犯規", "sum"),
            ("runs", "失分", "sum"),
            ("earned_runs", "自責分", "sum"),
            ("era", "防禦率", "avg"),
            ("whip", "WHIP", "avg"),
            ("avg_allowed", "被打擊率", "avg"),
        ],
    },
    "fielding": {
        "label": "守備成績",
        "model": FieldingStat,
        "fields": [
            ("games", "守備出賽", "sum"),
            ("total_year_games", "年度總出賽", "sum"),
            ("chances", "守備機會", "sum"),
            ("putouts", "刺殺", "sum"),
            ("assists", "助殺", "sum"),
            ("errors", "失誤", "sum"),
            ("double_plays", "雙殺", "sum"),
            ("triple_plays", "三殺", "sum"),
            ("passed_balls", "捕逸", "sum"),
            ("caught_stealing", "阻殺", "sum"),
            ("stolen_bases_allowed", "被盜壘", "sum"),
            ("caught_stealing_pct", "阻殺率", "avg"),
            ("fielding_pct", "守備率", "avg"),
        ],
    },
}

DEFAULT_CUSTOM_FEATURE_KEYS = (
    "batting.avg",
    "batting.ops",
    "batting.games",
    "batting.slg",
    "batting.walks",
)


@dataclass(frozen=True)
class SalaryModelResult:
    model: RandomForestRegressor
    feature_columns: list[str]
    metrics: dict[str, Any]
    dataset: pd.DataFrame
    output_path: Path | None = None


def train_salary_random_forest(
    output_path: str | Path | None = None,
    *,
    test_size: float = 0.2,
    random_state: int = 42,
    n_estimators: int = 300,
    max_depth: int | None = None,
    min_samples_leaf: int = 1,
) -> SalaryModelResult:
    dataset = build_salary_dataset()
    if dataset.empty:
        raise ValueError("No training rows found. Import player stats and salary data first.")

    feature_frame = dataset.drop(columns=[TARGET_COLUMN, "player_id", "player_name"])
    feature_frame = pd.get_dummies(feature_frame, columns=list(PLAYER_CATEGORICAL_FIELDS), dummy_na=True)
    feature_frame = feature_frame.fillna(0)
    target = dataset[TARGET_COLUMN].astype(float)

    model, predictions, y_test, x_train, x_test = _fit_random_forest(
        feature_frame=feature_frame,
        target=target,
        test_size=test_size,
        random_state=random_state,
        n_estimators=n_estimators,
        max_depth=max_depth,
        min_samples_leaf=min_samples_leaf,
    )

    metrics = _build_metrics(dataset, feature_frame, x_train, x_test, y_test, predictions)
    saved_path = _save_model(
        output_path,
        model=model,
        feature_columns=list(feature_frame.columns),
        metrics=metrics,
        config={"target_column": TARGET_COLUMN, "mode": "all_features"},
    )

    return SalaryModelResult(
        model=model,
        feature_columns=list(feature_frame.columns),
        metrics=metrics,
        dataset=dataset,
        output_path=saved_path,
    )


def train_custom_salary_random_forest(
    *,
    feature_keys: Sequence[str],
    feature_start_year: int,
    feature_end_year: int,
    target_start_year: int | None = None,
    target_end_year: int | None = None,
    player_ids: Sequence[int] | None = None,
    output_path: str | Path | None = None,
    test_size: float = 0.2,
    random_state: int = 42,
    n_estimators: int = 300,
    max_depth: int | None = None,
    min_samples_leaf: int = 1,
) -> SalaryModelResult:
    """
    說明:
    使用指定年度區間與勾選自變數訓練薪資模型。每位球員會形成一筆樣本，
    自變數取自 feature_start_year~feature_end_year，因變數則為 target_start_year
    之後的平均年薪。

    執行方式:
    透過首頁 HTML 表單送出訓練設定，或在 Django shell 呼叫此函式。
    """
    normalized_feature_keys = normalize_feature_keys(feature_keys)
    target_start_year = target_start_year or feature_end_year + 1
    dataset = build_custom_salary_dataset(
        feature_keys=normalized_feature_keys,
        feature_start_year=feature_start_year,
        feature_end_year=feature_end_year,
        target_start_year=target_start_year,
        target_end_year=target_end_year,
        player_ids=player_ids,
    )
    if dataset.empty:
        raise ValueError("找不到可訓練資料：請確認球員、成績年度、薪資年度與自變數選項。")

    feature_frame = dataset.drop(columns=[TARGET_COLUMN, "player_id", "player_name"])
    feature_frame = feature_frame.fillna(0)
    target = dataset[TARGET_COLUMN].astype(float)

    model, predictions, y_test, x_train, x_test = _fit_random_forest(
        feature_frame=feature_frame,
        target=target,
        test_size=test_size,
        random_state=random_state,
        n_estimators=n_estimators,
        max_depth=max_depth,
        min_samples_leaf=min_samples_leaf,
    )

    metrics = _build_metrics(dataset, feature_frame, x_train, x_test, y_test, predictions)
    metrics.update(
        {
            "feature_start_year": feature_start_year,
            "feature_end_year": feature_end_year,
            "target_start_year": target_start_year,
            "target_end_year": target_end_year,
            "selected_features": len(normalized_feature_keys),
        }
    )
    saved_path = _save_model(
        output_path,
        model=model,
        feature_columns=list(feature_frame.columns),
        metrics=metrics,
        config={
            "target_column": TARGET_COLUMN,
            "mode": "custom_features",
            "feature_keys": list(normalized_feature_keys),
            "feature_start_year": feature_start_year,
            "feature_end_year": feature_end_year,
            "target_start_year": target_start_year,
            "target_end_year": target_end_year,
        },
    )

    return SalaryModelResult(
        model=model,
        feature_columns=list(feature_frame.columns),
        metrics=metrics,
        dataset=dataset,
        output_path=saved_path,
    )


def build_salary_dataset() -> pd.DataFrame:
    salary_rows = (
        ContractSalary.objects.values("player_id")
        .annotate(average_salary=Avg("salary"))
        .order_by("player_id")
    )
    player_ids = [row["player_id"] for row in salary_rows]
    if not player_ids:
        return pd.DataFrame()

    players = {
        player.id: player
        for player in Player.objects.filter(id__in=player_ids).select_related("team", "nationality")
    }
    batting_features = _aggregate_stat_features(BattingStat.objects.filter(player_id__in=player_ids), "batting")
    pitching_features = _aggregate_stat_features(PitchingStat.objects.filter(player_id__in=player_ids), "pitching")
    fielding_features = _aggregate_stat_features(FieldingStat.objects.filter(player_id__in=player_ids), "fielding")

    rows: list[dict[str, Any]] = []
    for salary_row in salary_rows:
        player = players.get(salary_row["player_id"])
        if not player:
            continue

        row = {
            "player_id": player.id,
            "player_name": str(player),
            "position": player.position,
            "league": player.league,
            "team_name": player.team.name if player.team else "",
            "nationality_code": player.nationality.code if player.nationality else "",
            "birth_year": player.birth_date.year if player.birth_date else 0,
            TARGET_COLUMN: _decimal_to_float(salary_row["average_salary"]),
        }
        row.update(batting_features.get(player.id, {}))
        row.update(pitching_features.get(player.id, {}))
        row.update(fielding_features.get(player.id, {}))
        rows.append(row)

    return pd.DataFrame(rows).fillna(0)


def build_custom_salary_dataset(
    *,
    feature_keys: Sequence[str],
    feature_start_year: int,
    feature_end_year: int,
    target_start_year: int,
    target_end_year: int | None = None,
    player_ids: Sequence[int] | None = None,
) -> pd.DataFrame:
    _validate_year_range(feature_start_year, feature_end_year, "自變數年度")
    if target_end_year is not None:
        _validate_year_range(target_start_year, target_end_year, "因變數年度")

    normalized_feature_keys = normalize_feature_keys(feature_keys)
    selected_options = get_feature_options(normalized_feature_keys)
    feature_columns = [option["column"] for option in selected_options]

    salary_queryset = ContractSalary.objects.filter(season__gte=target_start_year)
    if target_end_year is not None:
        salary_queryset = salary_queryset.filter(season__lte=target_end_year)
    if player_ids is not None:
        salary_queryset = salary_queryset.filter(player_id__in=list(player_ids))

    salary_rows = salary_queryset.values("player_id").annotate(average_salary=Avg("salary")).order_by("player_id")
    salary_player_ids = [row["player_id"] for row in salary_rows]
    if not salary_player_ids:
        return pd.DataFrame()

    players = {
        player.id: player
        for player in Player.objects.filter(id__in=salary_player_ids).select_related("team", "nationality")
    }
    features_by_player = _build_selected_features_by_player(
        player_ids=salary_player_ids,
        feature_keys=normalized_feature_keys,
        feature_start_year=feature_start_year,
        feature_end_year=feature_end_year,
    )

    rows: list[dict[str, Any]] = []
    for salary_row in salary_rows:
        player = players.get(salary_row["player_id"])
        player_features = features_by_player.get(salary_row["player_id"])
        if not player or not player_features:
            continue

        row = {
            "player_id": player.id,
            "player_name": str(player),
            TARGET_COLUMN: _decimal_to_float(salary_row["average_salary"]),
        }
        for column in feature_columns:
            row[column] = player_features.get(column, 0)
        rows.append(row)

    return pd.DataFrame(rows).fillna(0)


def get_salary_feature_groups() -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for group_key, config in FEATURE_GROUPS.items():
        fields = []
        for field_name, label, aggregation in config["fields"]:
            fields.append(
                {
                    "key": f"{group_key}.{field_name}",
                    "name": field_name,
                    "label": label,
                    "aggregation": aggregation,
                    "aggregation_label": "平均" if aggregation == "avg" else "加總",
                    "column": _feature_column_name(group_key, field_name, aggregation),
                }
            )
        groups.append({"key": group_key, "label": config["label"], "fields": fields})
    return groups


def get_feature_options(feature_keys: Sequence[str]) -> list[dict[str, Any]]:
    lookup = _feature_option_lookup()
    return [lookup[key] for key in normalize_feature_keys(feature_keys)]


def get_feature_labels(feature_keys: Sequence[str]) -> list[str]:
    labels: list[str] = []
    group_labels = {group["key"]: group["label"] for group in get_salary_feature_groups()}
    for option in get_feature_options(feature_keys):
        group_key = option["key"].split(".", 1)[0]
        labels.append(f"{group_labels[group_key]} - {option['label']}（{option['aggregation_label']}）")
    return labels


def normalize_feature_keys(feature_keys: Sequence[str]) -> list[str]:
    lookup = _feature_option_lookup()
    normalized: list[str] = []
    unknown: list[str] = []
    for key in feature_keys:
        if not key:
            continue
        if key not in lookup:
            unknown.append(key)
            continue
        if key not in normalized:
            normalized.append(key)

    if unknown:
        raise ValueError(f"未知的自變數欄位: {', '.join(unknown)}")
    if not normalized:
        raise ValueError("請至少選擇一個自變數欄位。")
    return normalized


def _build_selected_features_by_player(
    *,
    player_ids: Sequence[int],
    feature_keys: Sequence[str],
    feature_start_year: int,
    feature_end_year: int,
) -> dict[int, dict[str, float]]:
    grouped_fields: dict[str, list[str]] = {}
    for key in feature_keys:
        group_key, field_name = key.split(".", 1)
        grouped_fields.setdefault(group_key, []).append(field_name)

    features_by_player: dict[int, dict[str, float]] = {}
    for group_key, field_names in grouped_fields.items():
        config = FEATURE_GROUPS[group_key]
        queryset = config["model"].objects.filter(
            player_id__in=list(player_ids),
            season__gte=feature_start_year,
            season__lte=feature_end_year,
        )
        group_features = _aggregate_custom_stat_features(queryset, group_key, field_names)
        for player_id, values in group_features.items():
            features_by_player.setdefault(player_id, {}).update(values)
    return features_by_player


def _aggregate_custom_stat_features(
    queryset: QuerySet,
    group_key: str,
    field_names: Sequence[str],
) -> dict[int, dict[str, float]]:
    group_options = {
        option["name"]: option
        for group in get_salary_feature_groups()
        if group["key"] == group_key
        for option in group["fields"]
    }
    features: dict[int, dict[str, float]] = {}

    for stat in queryset.iterator():
        player_features = features.setdefault(stat.player_id, {})
        for field_name in field_names:
            option = group_options[field_name]
            value = _decimal_to_float(getattr(stat, field_name))
            column = option["column"]
            if option["aggregation"] == "avg":
                sum_key = f"__{column}_sum"
                count_key = f"__{column}_count"
                player_features[sum_key] = player_features.get(sum_key, 0) + value
                player_features[count_key] = player_features.get(count_key, 0) + 1
            else:
                player_features[column] = player_features.get(column, 0) + value

    for player_features in features.values():
        for option in group_options.values():
            if option["name"] not in field_names or option["aggregation"] != "avg":
                continue
            column = option["column"]
            sum_key = f"__{column}_sum"
            count_key = f"__{column}_count"
            count = player_features.pop(count_key, 0)
            total = player_features.pop(sum_key, 0)
            player_features[column] = total / count if count else 0

    return features


def _aggregate_stat_features(queryset: QuerySet, prefix: str) -> dict[int, dict[str, float | int]]:
    features: dict[int, dict[str, float | int]] = {}
    numeric_fields = [
        field.name
        for field in queryset.model._meta.fields
        if field.name not in {"id", "player", "raw_data"}
        and field.get_internal_type()
        in {
            "IntegerField",
            "PositiveIntegerField",
            "PositiveSmallIntegerField",
            "SmallIntegerField",
            "BigIntegerField",
            "FloatField",
            "DecimalField",
        }
    ]

    for stat in queryset.iterator():
        player_features = features.setdefault(stat.player_id, {})
        player_features[f"{prefix}_record_count"] = player_features.get(f"{prefix}_record_count", 0) + 1
        for field_name in numeric_fields:
            value = _decimal_to_float(getattr(stat, field_name))
            sum_key = f"{prefix}_{field_name}_sum"
            max_key = f"{prefix}_{field_name}_max"
            player_features[sum_key] = player_features.get(sum_key, 0) + value
            player_features[max_key] = max(player_features.get(max_key, value), value)

    for player_features in features.values():
        count = int(player_features.get(f"{prefix}_record_count", 0))
        if not count:
            continue
        for key, value in list(player_features.items()):
            if key.endswith("_sum"):
                avg_key = key.removesuffix("_sum") + "_avg"
                player_features[avg_key] = value / count

    return features


def _fit_random_forest(
    *,
    feature_frame: pd.DataFrame,
    target: pd.Series,
    test_size: float,
    random_state: int,
    n_estimators: int,
    max_depth: int | None,
    min_samples_leaf: int,
):
    if len(feature_frame) < 2:
        raise ValueError("At least 2 players with salary data are required to train/test the model.")
    if not 0 < test_size < 1:
        raise ValueError("test_size must be between 0 and 1.")

    can_split = len(feature_frame) >= 5
    if can_split:
        x_train, x_test, y_train, y_test = train_test_split(
            feature_frame,
            target,
            test_size=test_size,
            random_state=random_state,
        )
    else:
        x_train = x_test = feature_frame
        y_train = y_test = target

    model = RandomForestRegressor(
        n_estimators=n_estimators,
        random_state=random_state,
        max_depth=max_depth,
        min_samples_leaf=min_samples_leaf,
        n_jobs=-1,
    )
    model.fit(x_train, y_train)
    predictions = model.predict(x_test)
    return model, predictions, y_test, x_train, x_test


def _build_metrics(
    dataset: pd.DataFrame,
    feature_frame: pd.DataFrame,
    x_train: pd.DataFrame,
    x_test: pd.DataFrame,
    y_test: pd.Series,
    predictions: np.ndarray,
) -> dict[str, Any]:
    return {
        "rows": int(len(dataset)),
        "features": int(len(feature_frame.columns)),
        "train_rows": int(len(x_train)),
        "test_rows": int(len(x_test)),
        "mae": float(mean_absolute_error(y_test, predictions)),
        "rmse": float(np.sqrt(mean_squared_error(y_test, predictions))),
        "r2": _safe_r2(y_test, predictions),
    }


def _save_model(
    output_path: str | Path | None,
    *,
    model: RandomForestRegressor,
    feature_columns: list[str],
    metrics: dict[str, Any],
    config: dict[str, Any],
) -> Path | None:
    if not output_path:
        return None

    saved_path = Path(output_path)
    saved_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model": model,
            "feature_columns": feature_columns,
            "metrics": metrics,
            **config,
        },
        saved_path,
    )
    return saved_path


def _feature_option_lookup() -> dict[str, dict[str, Any]]:
    return {
        option["key"]: option
        for group in get_salary_feature_groups()
        for option in group["fields"]
    }


def _feature_column_name(group_key: str, field_name: str, aggregation: str) -> str:
    return f"{group_key}_{field_name}_{aggregation}"


def _validate_year_range(start_year: int, end_year: int, label: str) -> None:
    if start_year > end_year:
        raise ValueError(f"{label}起始年不能大於結束年。")


def _decimal_to_float(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _safe_r2(y_true: pd.Series, predictions: np.ndarray) -> float | None:
    if len(y_true) < 2:
        return None
    score = r2_score(y_true, predictions)
    if np.isnan(score):
        return None
    return float(score)
