from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from statistics import mean

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

from baseball_data.models import (
    AdvancedBattingStat,
    AdvancedPitchingStat,
    BattingStat,
    ContractSalary,
    FieldingStat,
    PitchingStat,
    Player,
)


MIN_YEAR = 2010
MAX_YEAR = 2026
HISTORY_YEARS = 5


@dataclass(frozen=True)
class FeatureSpec:
    field: str
    label: str
    description: str
    higher_is_better: bool | None
    good_value: float
    unit: str = ""
    source: str = "season_stat"
    strategy: str = "summary"
    default_value: float | None = None
    direction_label: str = ""
    group: str = "基本成績"


HITTER_FEATURES = {
    "avg": FeatureSpec("avg", "AVG", "打擊率，越高代表安打能力越好，MLB .280 以上通常很有價值。", True, 0.280),
    "obp": FeatureSpec("obp", "OBP", "上壘率，越高代表製造上壘能力越好，.360 以上通常很好。", True, 0.360),
    "slg": FeatureSpec("slg", "SLG", "長打率，越高代表長打能力越好，.480 以上通常很好。", True, 0.480),
    "ops": FeatureSpec("ops", "OPS", "上壘率加長打率，.800 以上通常是優質打者。", True, 0.800),
    "ops_plus": FeatureSpec("ops_plus", "OPS+", "依聯盟平均校正的 OPS，尚未加入球場因素；100 為聯盟平均，120 以上很好。", True, 120),
    "war": FeatureSpec("war", "WAR", "綜合勝利貢獻，3.0 以上通常是穩定先發等級，5.0 以上是明星級。", True, 3.0),
    "age": FeatureSpec("age", "簽約年年齡", "以球員生日推算簽約年 7 月 1 日的年齡，反映合約風險與年齡曲線。", None, 30, source="age", strategy="scalar", direction_label="年齡曲線"),
    "games": FeatureSpec("games", "年均 G", "簽約年前五年平均出賽數，反映健康度與穩定出賽能力。", True, 140, strategy="average_only"),
    "at_bats": FeatureSpec("at_bats", "年均 AB", "簽約年前五年平均打數，反映主力程度與樣本量。", True, 500, strategy="average_only"),
    "hrs": FeatureSpec("hrs", "HR", "全壘打，五年平均越高代表長打薪資籌碼越強。", True, 25),
    "rbi": FeatureSpec("rbi", "RBI", "打點，會受棒次與隊友影響，但仍可反映產能。", True, 80),
    "stolen_bases": FeatureSpec("stolen_bases", "SB", "盜壘，速度型球員可加分，但通常不如 OPS+/WAR 穩定。", True, 20),
    "babip": FeatureSpec("babip", "BABIP", "場內球形成安打的比率，可輔助觀察擊球結果與運氣，.300 左右常接近聯盟平均。", True, 0.300, source="advanced_batting", group="進階打擊"),
    "isolated_power": FeatureSpec("isolated_power", "ISO", "純長打能力指標，越高代表長打產出越強，.180 以上通常具備不錯長打能力。", True, 0.180, source="advanced_batting", group="進階打擊"),
    "pitches_per_plate_appearance": FeatureSpec("pitches_per_plate_appearance", "P/PA", "每打席平均用球數，較高通常代表選球與消耗投手能力較好。", True, 4.0, source="advanced_batting", group="進階打擊"),
    "walks_per_plate_appearance": FeatureSpec("walks_per_plate_appearance", "BB/PA", "每打席保送率，越高代表選球與上壘能力越好。", True, 0.090, source="advanced_batting", group="進階打擊"),
    "strikeouts_per_plate_appearance": FeatureSpec("strikeouts_per_plate_appearance", "K/PA", "每打席三振率，通常越低越能穩定把球打進場內。", False, 0.200, source="advanced_batting", group="進階打擊"),
    "home_runs_per_plate_appearance": FeatureSpec("home_runs_per_plate_appearance", "HR/PA", "每打席全壘打率，越高代表全壘打產能越強。", True, 0.040, source="advanced_batting", group="進階打擊"),
    "walks_per_strikeout": FeatureSpec("walks_per_strikeout", "BB/K", "保送與三振比，越高通常代表打席控制能力越好。", True, 0.500, source="advanced_batting", group="進階打擊"),
    "fielding_pct": FeatureSpec("fielding_pct", "守備率", "簽約年前五年守備率，缺少守備資料時會以 0 補入，需搭配守位一起解讀。", True, 0.980, source="fielding", default_value=0.0, group="守備"),
    "caught_stealing_pct": FeatureSpec("caught_stealing_pct", "捕手阻殺率", "捕手簽約年前五年的阻殺率；沒有盜壘嘗試資料時會以 0 補入。", True, 0.250, source="catcher_fielding", default_value=0.0, group="捕手守備"),
    "position": FeatureSpec("position", "守位", "以 one-hot 類別欄位表示球員守位，協助模型區分不同守備位置的薪資市場。", None, 1, source="position", strategy="one_hot", direction_label="類別欄位", group="基本資料"),
}

PITCHER_FEATURES = {
    "era": FeatureSpec("era", "ERA", "防禦率，越低越好，3.50 以下通常是好表現。", False, 3.50),
    "era_plus": FeatureSpec("era_plus", "ERA+", "依聯盟平均校正的 ERA，尚未加入球場因素；100 為聯盟平均，120 以上很好。", True, 120),
    "whip": FeatureSpec("whip", "WHIP", "每局被上壘人數，越低越好，1.20 以下通常很好。", False, 1.20),
    "war": FeatureSpec("war", "WAR", "投手勝利貢獻，3.0 以上通常是高品質球季。", True, 3.0),
    "age": FeatureSpec("age", "簽約年年齡", "以球員生日推算簽約年 7 月 1 日的年齡，反映合約風險與年齡曲線。", None, 30, source="age", strategy="scalar", direction_label="年齡曲線"),
    "games": FeatureSpec("games", "年均 G", "簽約年前五年平均出賽數，投手需搭配 IP、GS 或 SV 判斷角色。", True, 45, strategy="average_only"),
    "k": FeatureSpec("k", "K", "三振數，先發投手五年平均 150 以上通常具備壓制力。", True, 150),
    "innings_pitched": FeatureSpec("innings_pitched", "IP", "投球局數，越高代表健康與耐用度越好，先發投手 160 局以上很有價值。", True, 160),
    "wins": FeatureSpec("wins", "W", "勝投，受球隊影響很大，適合輔助使用。", True, 12),
    "saves": FeatureSpec("saves", "SV", "救援成功，適合後援投手評估。", True, 25),
    "pitching_babip": FeatureSpec("babip", "被打 BABIP", "投手被打進場內球形成安打的比率，通常越低越好，但也會受守備與運氣影響。", False, 0.290, source="advanced_pitching", group="進階投球"),
    "obp_against": FeatureSpec("obp_against", "被上壘率", "對手面對該投手的上壘率，越低越能限制上壘。", False, 0.310, source="advanced_pitching", group="進階投球"),
    "slg_against": FeatureSpec("slg_against", "被長打率", "對手面對該投手的長打率，越低代表壓制長打能力越好。", False, 0.390, source="advanced_pitching", group="進階投球"),
    "ops_against": FeatureSpec("ops_against", "被 OPS", "對手面對該投手的 OPS，越低代表整體壓制力越好。", False, 0.700, source="advanced_pitching", group="進階投球"),
    "strikeouts_per_nine": FeatureSpec("strikeouts_per_nine", "K/9", "每九局三振數，越高代表製造出局與壓制能力越強。", True, 9.0, source="advanced_pitching", group="進階投球"),
    "walks_per_nine": FeatureSpec("walks_per_nine", "BB/9", "每九局保送數，越低代表控球越穩定。", False, 3.0, source="advanced_pitching", group="進階投球"),
    "home_runs_per_nine": FeatureSpec("home_runs_per_nine", "HR/9", "每九局被全壘打數，越低代表限制長打能力越好。", False, 1.1, source="advanced_pitching", group="進階投球"),
    "hits_per_nine": FeatureSpec("hits_per_nine", "H/9", "每九局被安打數，越低代表不容易被擊出安打。", False, 8.0, source="advanced_pitching", group="進階投球"),
    "strikeout_walk_ratio": FeatureSpec("strikeout_walk_ratio", "K/BB", "三振保送比，越高代表壓制力與控球的組合越好。", True, 3.0, source="advanced_pitching", group="進階投球"),
    "strikeout_minus_walk_percentage": FeatureSpec("strikeout_minus_walk_percentage", "K-BB%", "三振率減保送率，越高通常代表投手可控能力越強。", True, 0.180, source="advanced_pitching", group="進階投球"),
    "whiff_percentage": FeatureSpec("whiff_percentage", "Whiff%", "揮空率，越高代表球威或欺騙性越強。", True, 0.250, source="advanced_pitching", group="進階投球"),
    "strike_percentage": FeatureSpec("strike_percentage", "Strike%", "好球率，過低通常代表控球風險；需搭配揮空率一起判讀。", True, 0.640, source="advanced_pitching", group="進階投球"),
    "pitches_per_inning": FeatureSpec("pitches_per_inning", "P/IP", "每局平均用球數，越低通常代表投球效率較好。", False, 16.0, source="advanced_pitching", group="進階投球"),
    "quality_starts": FeatureSpec("quality_starts", "QS", "優質先發場次，主要適合先發投手評估。", True, 15, source="advanced_pitching", group="先發投手"),
}

HITTER_POSITION_FEATURES = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "OF", "IF", "DH")
PITCHER_POSITION_FEATURES = ("P",)
POSITION_LABELS = {
    "P": "投手",
    "C": "捕手",
    "1B": "一壘手",
    "2B": "二壘手",
    "3B": "三壘手",
    "SS": "游擊手",
    "LF": "左外野手",
    "CF": "中外野手",
    "RF": "右外野手",
    "OF": "外野手",
    "IF": "內野手",
    "DH": "指定打擊",
}

TARGETS = {
    "total_value": {
        "label": "合約總值",
        "description": "整份合約保證總金額。模型誤差越低越好，通常會受年限強烈影響。",
    },
    "contract_years": {
        "label": "合約年限",
        "description": "合約長度。年限是離散值，隨機森林會輸出連續估計值，可四捨五入解讀。",
    },
    "annual_average_value": {
        "label": "年均值",
        "description": "AAV，合約總值除以年限。它通常比總值更適合比較不同長度合約。",
    },
}


def get_position_options(role: str) -> list[dict]:
    """回傳訓練頁可用的守位篩選選項。"""
    positions = PITCHER_POSITION_FEATURES if role == "pitcher" else HITTER_POSITION_FEATURES
    return [{"value": position, "label": POSITION_LABELS[position]} for position in positions]


def get_feature_specs(role: str, position: str | None = None) -> dict[str, FeatureSpec]:
    if role == "pitcher":
        return PITCHER_FEATURES
    if position is None:
        return HITTER_FEATURES

    specs = dict(HITTER_FEATURES)
    if position != "C":
        specs.pop("caught_stealing_pct", None)
    if position == "DH":
        specs.pop("fielding_pct", None)
    if position:
        specs.pop("position", None)
    return specs


def get_feature_options(role: str, position: str = "") -> list[dict]:
    """
    功能：回傳前端可選 feature 清單。
    目的：讓投手/野手使用不同的合理欄位。
    """
    return [
        {
            "key": key,
            "label": spec.label,
            "description": spec.description,
            "higher_is_better": spec.higher_is_better,
            "direction_label": spec.direction_label
            or ("越高越好" if spec.higher_is_better else "越低越好"),
            "good_value": spec.good_value,
            "unit": spec.unit,
            "group": spec.group,
        }
        for key, spec in get_feature_specs(role, position).items()
    ]


def _as_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _contract_model_year(contract: ContractSalary) -> int:
    return contract.signing_year or contract.season


def _contract_targets(contract: ContractSalary) -> dict[str, float] | None:
    years = contract.contract_years or 1
    total = contract.total_value
    aav = contract.annual_average_value

    if total is None and contract.salary is not None:
        total = contract.salary * years
    if aav is None and total is not None and years:
        aav = total / years
    if total is None or aav is None or not years:
        return None

    return {
        "total_value": float(total),
        "contract_years": float(years),
        "annual_average_value": float(aav),
    }


def _representative_stats(stats, role: str):
    by_season = {}
    for stat in stats:
        by_season.setdefault(stat.season, []).append(stat)

    selected = []
    for season in sorted(by_season):
        season_rows = by_season[season]
        total_row = next((row for row in season_rows if row.team_no == "TOT"), None)
        if total_row:
            selected.append(total_row)
            continue
        if role == "pitcher":
            selected.append(
                max(
                    season_rows,
                    key=lambda row: _as_float(getattr(row, "innings_pitched", None))
                    or getattr(row, "batters_faced", 0)
                    or 0,
                )
            )
        else:
            selected.append(
                max(
                    season_rows,
                    key=lambda row: getattr(row, "plate_appearances", 0)
                    or getattr(row, "at_bats", 0)
                    or 0,
                )
            )
    return selected


def _history_stats(player: Player, contract_year: int, role: str):
    start = contract_year - HISTORY_YEARS
    end = contract_year - 1
    model = PitchingStat if role == "pitcher" else BattingStat
    stats = model.objects.filter(player=player, season__gte=start, season__lte=end)
    return _representative_stats(stats, role)


def _history_fielding_stats(player: Player, contract_year: int):
    start = contract_year - HISTORY_YEARS
    end = contract_year - 1
    return list(FieldingStat.objects.filter(player=player, season__gte=start, season__lte=end).order_by("season", "position"))


def _history_advanced_stats(player: Player, contract_year: int, role: str):
    start = contract_year - HISTORY_YEARS
    end = contract_year - 1
    model = AdvancedPitchingStat if role == "pitcher" else AdvancedBattingStat
    stats = model.objects.filter(player=player, season__gte=start, season__lte=end)
    return _representative_stats(stats, role)


def _age_at_contract_year(player: Player, contract_year: int) -> float | None:
    if not player.birth_date:
        return None
    target_date = date(contract_year, 7, 1)
    return (target_date - player.birth_date).days / 365.25


def _fielding_pct_for_rows(rows: list[FieldingStat]) -> float | None:
    putouts = sum(row.putouts for row in rows)
    assists = sum(row.assists for row in rows)
    errors = sum(row.errors for row in rows)
    denominator = putouts + assists + errors
    if denominator > 0:
        return (putouts + assists) / denominator

    values = [_as_float(row.fielding_pct) for row in rows if _as_float(row.fielding_pct) is not None]
    values = [value for value in values if value > 0]
    return mean(values) if values else None


def _caught_stealing_pct_for_rows(rows: list[FieldingStat]) -> float | None:
    catcher_rows = [
        row
        for row in rows
        if row.position == "C" or row.caught_stealing or row.stolen_bases_allowed or _as_float(row.caught_stealing_pct)
    ]
    caught_stealing = sum(row.caught_stealing for row in catcher_rows)
    stolen_bases_allowed = sum(row.stolen_bases_allowed for row in catcher_rows)
    attempts = caught_stealing + stolen_bases_allowed
    if attempts > 0:
        return caught_stealing / attempts

    values = [_as_float(row.caught_stealing_pct) for row in catcher_rows if _as_float(row.caught_stealing_pct) is not None]
    values = [value for value in values if value > 0]
    return mean(values) if values else None


def _fielding_feature_values(fielding_stats: list[FieldingStat], source: str, default_value: float | None) -> list[float]:
    by_season = {}
    for stat in fielding_stats:
        by_season.setdefault(stat.season, []).append(stat)

    values = []
    for season in sorted(by_season):
        rows = by_season[season]
        if source == "catcher_fielding":
            value = _caught_stealing_pct_for_rows(rows)
        else:
            value = _fielding_pct_for_rows(rows)
        if value is not None:
            values.append(value)

    if not values and default_value is not None:
        return [default_value]
    return values


def _position_feature_vector(player: Player) -> tuple[list[float], list[str]]:
    position = player.position or ""
    values = [1.0 if position == candidate else 0.0 for candidate in HITTER_POSITION_FEATURES]
    columns = [f"position_{candidate}" for candidate in HITTER_POSITION_FEATURES]
    return values, columns


def _append_numeric_feature(
    values: list[float],
    columns: list[str],
    feature: str,
    spec: FeatureSpec,
    season_values: list[float],
):
    if not season_values:
        raise ValueError(f"缺少 feature: {spec.label}")

    average = mean(season_values)
    if spec.strategy == "average_only":
        values.append(average)
        columns.append(f"{feature}_avg_5yr")
        return

    latest = season_values[-1]
    best = max(season_values) if spec.higher_is_better is not False else min(season_values)
    values.extend([average, latest, best])
    columns.extend([
        f"{feature}_avg_5yr",
        f"{feature}_last_year",
        f"{feature}_best_5yr",
    ])


def _feature_vector(
    player: Player,
    stats,
    advanced_stats,
    fielding_stats: list[FieldingStat],
    contract_year: int,
    selected_features: list[str],
    role: str,
) -> tuple[list[float], list[str]]:
    specs = get_feature_specs(role)
    values = []
    columns = []

    for feature in selected_features:
        spec = specs[feature]
        if spec.source == "age":
            age = _age_at_contract_year(player, contract_year)
            if age is None:
                raise ValueError(f"缺少 feature: {spec.label}")
            values.append(age)
            columns.append("age_at_signing")
            continue

        if spec.source == "position":
            position_values, position_columns = _position_feature_vector(player)
            values.extend(position_values)
            columns.extend(position_columns)
            continue

        if spec.source in {"fielding", "catcher_fielding"}:
            season_values = _fielding_feature_values(fielding_stats, spec.source, spec.default_value)
            _append_numeric_feature(values, columns, feature, spec, season_values)
            continue

        if spec.source in {"advanced_batting", "advanced_pitching"}:
            season_values = []
            for stat in advanced_stats:
                value = _as_float(getattr(stat, spec.field, None))
                if value is not None:
                    season_values.append(value)
            _append_numeric_feature(values, columns, feature, spec, season_values)
            continue

        season_values = []
        for stat in stats:
            value = _as_float(getattr(stat, spec.field, None))
            if value is not None:
                season_values.append(value)
        _append_numeric_feature(values, columns, feature, spec, season_values)

    return values, columns


def _contract_queryset(
    role: str,
    player_ids: list[int],
    start_year: int,
    end_year: int,
    position: str = "",
):
    queryset = ContractSalary.objects.select_related("player", "team").filter(
        signing_year__gte=start_year,
        signing_year__lte=end_year,
        player__league="MLB",
    )
    if player_ids:
        queryset = queryset.filter(player_id__in=player_ids)

    if role == "pitcher":
        queryset = queryset.filter(player__position="P")
    else:
        queryset = queryset.exclude(player__position="P")
        if position:
            queryset = queryset.filter(player__position=position)
    return queryset.order_by("signing_year", "season", "player__last_name", "player__first_name")


def build_training_dataset(
    role: str,
    player_ids: list[int],
    selected_features: list[str],
    start_year: int = MIN_YEAR,
    end_year: int = MAX_YEAR,
    position: str = "",
) -> dict:
    """
    功能：建立合約薪資模型訓練資料。
    目的：每份合約用簽約年前五年成績作為 feature，合約總值/年限/AAV 作為 target。
    """
    specs = get_feature_specs(role, position)
    unknown = [feature for feature in selected_features if feature not in specs]
    if unknown:
        raise ValueError(f"不支援的 feature: {', '.join(unknown)}")
    if not selected_features:
        raise ValueError("請至少選擇一個 feature")

    x_rows = []
    y_rows = []
    samples = []
    skipped = []
    feature_columns = None

    for contract in _contract_queryset(role, player_ids, start_year, end_year, position=position):
        contract_year = _contract_model_year(contract)
        targets = _contract_targets(contract)
        if not targets:
            skipped.append({"player": str(contract.player), "reason": "合約 target 不完整"})
            continue

        stats = _history_stats(contract.player, contract_year, role)
        if not stats:
            skipped.append({"player": str(contract.player), "reason": "找不到合約年前五年成績"})
            continue

        fielding_stats = _history_fielding_stats(contract.player, contract_year)
        needs_advanced = any(specs[feature].source.startswith("advanced_") for feature in selected_features)
        advanced_stats = _history_advanced_stats(contract.player, contract_year, role) if needs_advanced else []
        try:
            features, columns = _feature_vector(
                contract.player,
                stats,
                advanced_stats,
                fielding_stats,
                contract_year,
                selected_features,
                role,
            )
        except ValueError as exc:
            skipped.append({"player": str(contract.player), "reason": str(exc)})
            continue

        if feature_columns is None:
            feature_columns = columns

        x_rows.append(features)
        y_rows.append([targets["total_value"], targets["contract_years"], targets["annual_average_value"]])
        samples.append(
            {
                "player": str(contract.player),
                "contract_year": contract_year,
                "history_years": [stat.season for stat in stats],
                "targets": targets,
            }
        )

    return {
        "X": x_rows,
        "y": y_rows,
        "feature_columns": feature_columns or [],
        "samples": samples,
        "skipped": skipped,
    }


def _metric_quality(metric_key: str, value: float | None, target_average: float | None = None) -> str:
    if value is None:
        return "資料量不足，無法判讀"
    if metric_key == "r2":
        if value >= 0.70:
            return "好"
        if value >= 0.40:
            return "可用但仍需改善"
        return "偏弱"
    if target_average and target_average > 0:
        error_pct = value / target_average
        if error_pct <= 0.15:
            return "好"
        if error_pct <= 0.30:
            return "可用但誤差偏高"
    return "偏弱"


def _feature_quality(spec: FeatureSpec, value: float | None) -> str:
    if value is None:
        return "資料不足"
    if spec.higher_is_better is None:
        return "參考"
    if spec.higher_is_better:
        return "好" if value >= spec.good_value else "偏低"
    return "好" if value <= spec.good_value else "偏高"


def _round(value: float | None, digits: int = 3):
    if value is None:
        return None
    return round(float(value), digits)


def _build_feature_summaries(dataset: dict, selected_features: list[str], role: str) -> list[dict]:
    specs = get_feature_specs(role)
    x_rows = dataset["X"]
    columns = dataset["feature_columns"]
    summaries = []

    for feature in selected_features:
        spec = specs[feature]
        column_name = f"{feature}_avg_5yr"
        try:
            index = columns.index(column_name)
        except ValueError:
            dataset_mean = None
        else:
            dataset_mean = mean(row[index] for row in x_rows) if x_rows else None
        summaries.append(
            {
                "key": feature,
                "label": spec.label,
                "description": spec.description,
                "dataset_mean": _round(dataset_mean),
                "good_value": spec.good_value,
                "higher_is_better": spec.higher_is_better,
                "quality": _feature_quality(spec, dataset_mean),
            }
        )
    return summaries


def _feature_column_label(column: str, role: str) -> str:
    specs = get_feature_specs(role)
    if column == "age_at_signing":
        return specs.get("age", FeatureSpec("age", "簽約年年齡", "", None, 0)).label
    if column.startswith("position_"):
        return f"守位 {column.removeprefix('position_')}"
    suffix_labels = {
        "_avg_5yr": "五年平均",
        "_last_year": "最近一年",
        "_best_5yr": "五年最佳",
    }
    for suffix, suffix_label in suffix_labels.items():
        if column.endswith(suffix):
            feature_key = column[: -len(suffix)]
            spec = specs.get(feature_key)
            if spec:
                return f"{spec.label} {suffix_label}"
    return column


def _constant_feature_labels(dataset: dict, role: str, zero_only: bool = False) -> list[str]:
    x_rows = dataset["X"]
    columns = dataset["feature_columns"]
    labels = []
    if len(x_rows) < 2:
        return labels

    for index, column in enumerate(columns):
        if zero_only and column.startswith("position_"):
            continue
        values = [row[index] for row in x_rows]
        if zero_only:
            is_match = all(abs(value) < 1e-9 for value in values)
        else:
            is_match = max(values) - min(values) < 1e-9
        if is_match:
            labels.append(_feature_column_label(column, role))
    return labels


def _metric_names(metrics: list[dict], predicate) -> list[str]:
    return [metric["label"] for metric in metrics if predicate(metric)]


def _top_importance_label(importances: list[dict], role: str) -> str:
    if not importances:
        return ""
    top = importances[0]
    return f"{_feature_column_label(top['feature'], role)}（重要度 {top['importance']}）"


def _build_advice(
    dataset: dict,
    selected_features: list[str],
    role: str,
    metrics: list[dict],
    skipped_count: int,
    importances: list[dict],
    evaluation_mode: str,
    start_year: int,
    end_year: int,
) -> list[str]:
    """
    功能：依目前專案資料流產生訓練改善建議。
    目的：把合約資料、前五年成績、feature 展開方式與資料來源限制轉成可執行建議。
    """
    advice = []
    sample_count = len(dataset["X"])
    feature_column_count = len(dataset["feature_columns"])
    total_candidates = sample_count + skipped_count

    if sample_count < 30:
        if sample_count < 6:
            advice.append(
                f"資料量：目前只有 {sample_count} 筆可訓練樣本，系統會用 Train 模式評估，分數容易偏樂觀；先把簽約年 {start_year}-{end_year} 內的合約資料與前五年成績補到至少 6 筆，30 筆以上會比較適合比較 feature。"
            )
        else:
            advice.append(
                f"資料量：目前有 {sample_count} 筆可訓練樣本，已可做基本 holdout 評估，但隨機森林仍容易受單一大合約影響；建議持續擴充簽約年 {start_year}-{end_year} 的合約總值、年限與 AAV，至少 30 筆以上會比較穩。"
            )
    elif sample_count < 80:
        advice.append(
            f"資料量：目前 {sample_count} 筆樣本可用，適合原型分析；若要讓合約總值與年限更穩，下一步是擴充更多年份或更多球員合約，並保留簽約年作為訓練切點。"
        )

    if evaluation_mode == "training":
        advice.append("評估模式：目前樣本太少，R2、MAE、RMSE 是在訓練資料上回看，不能視為真正預測能力；請優先增加樣本後再看 holdout 結果。")

    if skipped_count:
        skipped_ratio = skipped_count / total_candidates if total_candidates else 0
        advice.append(
            f"資料完整度：這次略過 {skipped_count} / {total_candidates} 筆候選資料。優先檢查 `ContractSalary` 的 signing_year、total_value、contract_years、annual_average_value，以及該球員簽約年前五年的成績是否存在；略過比例越高，模型越容易只學到少數特殊球員。"
        )
        if skipped_ratio >= 0.30:
            advice.append("資料完整度：略過比例已偏高，建議先不要急著調 feature，先補資料；對這個專案來說，合約 target 與前五年年度成績的完整性比模型參數更關鍵。")

    if feature_column_count:
        advice.append(
            f"Feature 數量：目前選了 {len(selected_features)} 個 feature，實際會展開成 {feature_column_count} 個欄位；年度數值型 feature 會產生五年平均、最近一年、五年最佳，年齡是單一欄位，守位會展開成多個 one-hot 欄位。若樣本數沒有明顯大於欄位數，建議先用少量核心 feature 訓練，再逐步加入其他欄位比較 MAE/RMSE。"
        )
        if sample_count and sample_count / feature_column_count < 3:
            advice.append("Feature 數量：目前樣本數相對欄位數偏少，容易過度貼合；建議先縮小 feature 組合，野手可先用 OPS/OPS+/HR/年齡，投手可先用 ERA/ERA+/WHIP/IP/K/年齡。")

    zero_features = _constant_feature_labels(dataset, role, zero_only=True)
    if zero_features:
        preview = "、".join(zero_features[:4])
        advice.append(
            f"欄位品質：{preview} 目前全部是 0，這類欄位不會提供模型訊號。若是 WAR，原因通常是 StatsAPI 不提供 WAR；在補到穩定來源前，建議不要把 WAR 當成主要判斷依據。"
        )
    else:
        constant_features = _constant_feature_labels(dataset, role)
        if constant_features:
            preview = "、".join(constant_features[:4])
            advice.append(f"欄位品質：{preview} 在目前樣本中沒有差異，重要度通常會偏低；可以先移除這些欄位，或補更多不同類型的球員樣本。")

    if role == "hitter":
        if "ops_plus" in selected_features:
            advice.append("野手資料：OPS+ 目前是依聯盟平均重算，尚未加入球場因素；它適合先做跨年份比較，但若要更接近正式 OPS+，後續需要補 park factor。")
        else:
            advice.append("野手 feature：建議至少比較一組包含 OPS 或 OPS+ 的模型，因為目前資料庫已有 OBP/SLG/OPS，這些比 RBI 更少受隊友與棒次影響。")
        if "war" in selected_features and zero_features:
            advice.append("野手資料：WAR 若仍是 0，Feature 重要度不會可靠；可以暫時改用 OPS、OPS+、HR、年均 AB/G、年齡、守位與守備率，未來補 WAR 後再比較。")
    else:
        if "era_plus" in selected_features:
            advice.append("投手資料：ERA+ 目前是依聯盟平均重算，尚未加入球場因素；可搭配 ERA、WHIP、IP、K 一起看，避免單一比率數據受樣本量影響太大。")
        else:
            advice.append("投手 feature：建議至少比較一組包含 ERA+ 或 WHIP/IP/K 的模型；勝投與救援成功受球隊角色影響較大，適合當輔助欄位。")
        advice.append("投手樣本：目前投手角色只用 position=P 篩選，先發與後援會混在一起；如果樣本數夠，後續可分成先發/後援兩個模型，或加入 starts、saves、innings_pitched 來區分角色。")

    weak_r2_targets = _metric_names(metrics, lambda metric: metric.get("r2") is not None and metric["r2"] < 0.4)
    high_error_targets = _metric_names(
        metrics,
        lambda metric: metric.get("mae_quality") in {"偏弱", "可用但誤差偏高"}
        or metric.get("rmse_quality") in {"偏弱", "可用但誤差偏高"},
    )
    if weak_r2_targets:
        advice.append(
            f"模型指標：{', '.join(weak_r2_targets)} 的 R2 偏弱，代表目前 feature 還不能穩定解釋這些 target；通常先看 AAV 會比合約總值容易，因為合約總值同時受到年限影響。"
        )
    if high_error_targets:
        advice.append(
            f"誤差解讀：{', '.join(high_error_targets)} 的 MAE/RMSE 仍偏高；請用 RMSE 判斷是否存在少數預測落差很大的合約，再回頭檢查那些球員是否缺少年齡、守位、傷病或角色資訊。"
        )

    top_importance = _top_importance_label(importances, role)
    if top_importance:
        advice.append(
            f"Feature 重要度：目前模型最依賴 {top_importance}。這代表它在這批資料中最能降低預測誤差，但不等於有因果關係；建議下一輪移除或替換這個欄位再訓練，比較 MAE/RMSE 是否明顯變差。"
        )

    if not advice:
        advice.append("目前資料與 feature 組合可用；下一步建議固定同一批球員，分別比較精簡版 feature 與完整 feature 的 MAE、RMSE、R2。")
    return advice


def train_salary_model(
    role: str,
    player_ids: list[int],
    selected_features: list[str],
    start_year: int = MIN_YEAR,
    end_year: int = MAX_YEAR,
    random_state: int = 42,
    position: str = "",
) -> dict:
    """
    功能：訓練隨機森林合約薪資模型。
    目的：回傳模型評估、欄位說明、樣本資訊與改善建議給前端。
    """
    dataset = build_training_dataset(
        role,
        player_ids,
        selected_features,
        start_year,
        end_year,
        position=position,
    )
    sample_count = len(dataset["X"])
    if sample_count < 2:
        raise ValueError("可訓練樣本少於 2 筆，請先補更多合約與前五年成績資料")

    X = np.array(dataset["X"], dtype=float)
    y = np.array(dataset["y"], dtype=float)
    test_size = max(2, int(round(sample_count * 0.25)))
    use_holdout = sample_count >= 6 and test_size < sample_count

    if use_holdout:
        X_train, X_eval, y_train, y_eval = train_test_split(
            X,
            y,
            test_size=test_size,
            random_state=random_state,
        )
        evaluation_mode = "holdout"
    else:
        X_train, X_eval, y_train, y_eval = X, X, y, y
        evaluation_mode = "training"

    model = RandomForestRegressor(
        n_estimators=200,
        random_state=random_state,
        min_samples_leaf=1,
    )
    model.fit(X_train, y_train)
    predictions = model.predict(X_eval)

    metrics = []
    for index, key in enumerate(TARGETS):
        actual = y_eval[:, index]
        predicted = predictions[:, index]
        average_actual = float(np.mean(actual)) if len(actual) else None
        mae = float(mean_absolute_error(actual, predicted))
        rmse = float(np.sqrt(mean_squared_error(actual, predicted)))
        r2 = float(r2_score(actual, predicted)) if len(actual) >= 2 else None
        metrics.append(
            {
                "key": key,
                "label": TARGETS[key]["label"],
                "description": TARGETS[key]["description"],
                "mae": _round(mae, 2),
                "rmse": _round(rmse, 2),
                "r2": _round(r2, 3),
                "average_actual": _round(average_actual, 2),
                "mae_quality": _metric_quality("mae", mae, average_actual),
                "rmse_quality": _metric_quality("rmse", rmse, average_actual),
                "r2_quality": _metric_quality("r2", r2),
            }
        )

    importances = []
    for column, importance in zip(dataset["feature_columns"], model.feature_importances_):
        importances.append({"feature": column, "importance": _round(float(importance), 4)})
    importances.sort(key=lambda item: item["importance"], reverse=True)

    return {
        "role": role,
        "position": position,
        "sample_count": sample_count,
        "evaluation_mode": evaluation_mode,
        "history_years": HISTORY_YEARS,
        "feature_columns": dataset["feature_columns"],
        "selected_features": selected_features,
        "feature_summaries": _build_feature_summaries(dataset, selected_features, role),
        "feature_importances": importances,
        "metrics": metrics,
        "samples": dataset["samples"][:25],
        "skipped": dataset["skipped"][:25],
        "skipped_count": len(dataset["skipped"]),
        "advice": _build_advice(
            dataset,
            selected_features,
            role,
            metrics,
            len(dataset["skipped"]),
            importances,
            evaluation_mode,
            start_year,
            end_year,
        ),
    }
