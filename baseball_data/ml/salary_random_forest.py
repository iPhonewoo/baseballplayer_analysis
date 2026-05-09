"""
Random forest salary model utilities.

說明:
這個模組會把 Player、BattingStat、PitchingStat、FieldingStat 與 ContractSalary
彙整成每位球員一筆機器學習資料。所有可數值化的球員資料與成績資料會作為自變數，
ContractSalary 的平均 salary 會作為因變數 average_salary。

執行方式:
建議透過 Django management command 執行:
python manage.py train_salary_random_forest
python manage.py train_salary_random_forest --output artifacts\\salary_random_forest.joblib
python manage.py train_salary_random_forest --test-size 0.25 --n-estimators 300
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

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


@dataclass(frozen=True)
class SalaryModelResult:
    model: RandomForestRegressor
    feature_columns: list[str]
    metrics: dict[str, float | int | None]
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

    if len(dataset) < 2:
        raise ValueError("At least 2 players with salary data are required to train/test the model.")

    can_split = len(dataset) >= 5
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

    metrics = {
        "rows": int(len(dataset)),
        "features": int(len(feature_frame.columns)),
        "train_rows": int(len(x_train)),
        "test_rows": int(len(x_test)),
        "mae": float(mean_absolute_error(y_test, predictions)),
        "rmse": float(np.sqrt(mean_squared_error(y_test, predictions))),
        "r2": _safe_r2(y_test, predictions),
    }

    saved_path = None
    if output_path:
        saved_path = Path(output_path)
        saved_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {
                "model": model,
                "feature_columns": list(feature_frame.columns),
                "metrics": metrics,
                "target_column": TARGET_COLUMN,
            },
            saved_path,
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
