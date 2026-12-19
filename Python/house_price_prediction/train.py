"""Train and score a Bengaluru house-price model, then write submission.csv."""

from __future__ import annotations

import json
import re
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.model_selection import KFold, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from xgboost import XGBRegressor


ROOT = Path(__file__).resolve().parents[2]
DOWNLOADS = Path.home() / "Downloads"
TRAIN_FILE = ROOT / "train_(2)_(1)_(1)_(1).csv"
TEST_FILE = DOWNLOADS / "test_(2)_(1)_(1)_(1).csv"
RENT_FILE = DOWNLOADS / "avg_rent_(1)_(1)_(1)_(1).csv"
DISTANCE_FILE = DOWNLOADS / "dist_from_city_centre_(1)_(1)_(1)_(1).csv"
SUBMISSION_FILE = ROOT / "submission.csv"
ARTIFACTS = Path(__file__).resolve().parent / "artifacts"

NUMERIC_COLUMNS = [
    "total_sqft",
    "bhk",
    "bath",
    "balcony",
    "sqft_per_bhk",
    "bath_per_bhk",
    "sqft_per_bath",
    "ready_to_move",
    "availability_year",
    "availability_month",
    "avg_2bhk_rent",
    "avg_2bhk_rent_log",
    "has_rent_data",
    "dist_from_city",
    "has_distance_data",
    "society_present",
    "location_log_price_mean",
    "location_price_mean",
    "location_log_price_count",
    "location_bhk_log_price_mean",
    "location_log_unit_price_mean",
    "location_bhk_log_unit_price_mean",
]
CATEGORY_COLUMNS = ["area_type_clean", "location_clean", "society_clean"]
TARGET_ENCODING_COLUMNS = [
    "location_log_price_mean",
    "location_price_mean",
    "location_log_price_count",
    "location_bhk_log_price_mean",
    "location_log_unit_price_mean",
    "location_bhk_log_unit_price_mean",
]
MODEL_CONFIGS = [
    {
        "n_estimators": 1000,
        "max_depth": 4,
        "learning_rate": 0.03,
        "min_child_weight": 3,
        "reg_lambda": 8,
    },
    {
        "n_estimators": 800,
        "max_depth": 5,
        "learning_rate": 0.03,
        "min_child_weight": 3,
        "reg_lambda": 8,
    },
]


def normalize_text(values: pd.Series) -> pd.Series:
    return (
        values.fillna("unknown")
        .astype(str)
        .str.lower()
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )


def parse_total_sqft(value: object) -> float:
    """Parse areas, ranges, dimensions, and common non-square-foot units."""
    if pd.isna(value):
        return np.nan

    text = str(value).lower().replace(",", " ").strip()
    dimensions = re.search(r"(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)", text)
    if dimensions:
        area = float(dimensions.group(1)) * float(dimensions.group(2))
    else:
        numbers = re.findall(r"\d+(?:\.\d+)?", text)
        if not numbers:
            return np.nan
        area = float(np.mean([float(number) for number in numbers]))

    if "meter" in text:
        area *= 10.7639
    elif "yard" in text:
        area *= 9
    elif "acre" in text:
        area *= 43560
    return area


def load_location_lookups() -> tuple[dict[str, float], dict[str, float]]:
    rents = pd.read_csv(RENT_FILE)
    distances = pd.read_csv(DISTANCE_FILE)

    # The rent table contains one implausible 800,000 entry; cap it at 100,000.
    rents["rent_key"] = normalize_text(rents["location"])
    rents["avg_2bhk_rent"] = pd.to_numeric(rents["avg_2bhk_rent"], errors="coerce").clip(upper=100000)
    distances["distance_key"] = normalize_text(distances["location"])
    distances["dist_from_city"] = pd.to_numeric(distances["dist_from_city"], errors="coerce")

    rent_map = dict(zip(rents["rent_key"], rents["avg_2bhk_rent"]))
    distance_map = dict(zip(distances["distance_key"], distances["dist_from_city"]))
    return rent_map, distance_map


def add_features(
    listings: pd.DataFrame,
    rent_map: dict[str, float],
    distance_map: dict[str, float],
) -> pd.DataFrame:
    frame = listings.copy()
    frame["location_clean"] = normalize_text(frame["location"])
    frame["area_type_clean"] = normalize_text(frame["area_type"])
    frame["society_clean"] = normalize_text(frame["society"])
    frame["society_present"] = frame["society"].notna().astype(int)

    frame["total_sqft"] = frame["total_sqft"].map(parse_total_sqft)
    frame["bhk"] = pd.to_numeric(
        frame["size"].astype("string").str.extract(r"(\d+)")[0], errors="coerce"
    )
    safe_bhk = frame["bhk"].replace(0, np.nan)
    safe_bath = frame["bath"].replace(0, np.nan)
    frame["sqft_per_bhk"] = frame["total_sqft"] / safe_bhk
    frame["bath_per_bhk"] = frame["bath"] / safe_bhk
    frame["sqft_per_bath"] = frame["total_sqft"] / safe_bath

    availability = frame["availability"].fillna("").astype(str)
    frame["ready_to_move"] = availability.str.lower().str.contains("ready to move").astype(int)
    date_parts = availability.str.extract(r"(\d{2})-([A-Za-z]{3})")
    months = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    frame["availability_year"] = pd.to_numeric(date_parts[0], errors="coerce") + 2000
    frame["availability_month"] = date_parts[1].str.lower().map(months)

    frame["avg_2bhk_rent"] = frame["location_clean"].map(rent_map)
    frame["avg_2bhk_rent_log"] = np.log1p(frame["avg_2bhk_rent"])
    frame["has_rent_data"] = frame["avg_2bhk_rent"].notna().astype(int)
    frame["dist_from_city"] = frame["location_clean"].map(distance_map)
    frame["has_distance_data"] = frame["dist_from_city"].notna().astype(int)
    return frame


def target_keys(frame: pd.DataFrame) -> dict[str, pd.Series]:
    location = frame["location_clean"].fillna("unknown").astype(str)
    bhk = frame["bhk"].fillna(-1).astype(str)
    return {
        "location": location,
        "location_bhk": location + "|" + bhk,
    }


def smoothed_mapping(
    train_keys: pd.Series,
    train_target: pd.Series,
    query_keys: pd.Series,
    smoothing: float,
) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    prior = float(train_target.mean())
    groups = pd.DataFrame({"key": train_keys.to_numpy(), "target": train_target.to_numpy()})
    stats = groups.groupby("key", sort=False)["target"].agg(["sum", "count"])
    mapping = ((stats["sum"] + smoothing * prior) / (stats["count"] + smoothing)).to_dict()
    counts = stats["count"].to_dict()
    encoded = query_keys.map(mapping).fillna(prior).to_numpy(dtype=float)
    frequency = query_keys.map(counts).fillna(0).to_numpy(dtype=float)
    return encoded, frequency, mapping


def add_cross_fitted_target_encodings(
    fit_frame: pd.DataFrame,
    fit_prices: pd.Series,
    query_frame: pd.DataFrame,
    folds: int = 5,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, dict[str, float]]]:
    """Create out-of-fold training encodings and full-fit mappings for new rows."""
    fit_frame = fit_frame.copy()
    query_frame = query_frame.copy()
    fit_keys = target_keys(fit_frame)
    query_keys = target_keys(query_frame)
    log_prices = np.log1p(fit_prices.astype(float))
    unit_prices = fit_prices.astype(float).to_numpy() / fit_frame["total_sqft"].replace(0, np.nan).to_numpy()
    log_unit_prices = pd.Series(np.log1p(np.maximum(unit_prices, 0)))

    fit_encoded = {name: np.zeros(len(fit_frame), dtype=float) for name in TARGET_ENCODING_COLUMNS}
    splitter = KFold(n_splits=min(folds, len(fit_frame)), shuffle=True, random_state=42)
    for inner_train, inner_valid in splitter.split(fit_frame):
        train_positions = pd.Index(inner_train)
        valid_positions = pd.Index(inner_valid)
        # Indices are local positions here, so use iloc to preserve the fold boundaries.
        for key_name, key_values in fit_keys.items():
            train_key = key_values.iloc[train_positions].reset_index(drop=True)
            valid_key = key_values.iloc[valid_positions].reset_index(drop=True)
            if key_name == "location":
                log_value, count, _ = smoothed_mapping(
                    train_key, log_prices.iloc[train_positions].reset_index(drop=True), valid_key, 15
                )
                raw_value, _, _ = smoothed_mapping(
                    train_key, fit_prices.iloc[train_positions].reset_index(drop=True), valid_key, 15
                )
                fit_encoded["location_log_price_mean"][inner_valid] = log_value
                fit_encoded["location_price_mean"][inner_valid] = raw_value
                fit_encoded["location_log_price_count"][inner_valid] = np.log1p(count)
                unit_value, _, _ = smoothed_mapping(
                    train_key, log_unit_prices.iloc[train_positions].reset_index(drop=True), valid_key, 15
                )
                fit_encoded["location_log_unit_price_mean"][inner_valid] = unit_value
            else:
                log_value, _, _ = smoothed_mapping(
                    train_key, log_prices.iloc[train_positions].reset_index(drop=True), valid_key, 15
                )
                fit_encoded["location_bhk_log_price_mean"][inner_valid] = log_value
                unit_value, _, _ = smoothed_mapping(
                    train_key, log_unit_prices.iloc[train_positions].reset_index(drop=True), valid_key, 15
                )
                fit_encoded["location_bhk_log_unit_price_mean"][inner_valid] = unit_value

    full_maps: dict[str, dict[str, float]] = {}
    query_encoded: dict[str, np.ndarray] = {}
    for key_name, key_values in fit_keys.items():
        if key_name == "location":
            log_value, count, log_mapping = smoothed_mapping(
                key_values.reset_index(drop=True),
                log_prices.reset_index(drop=True),
                query_keys[key_name].reset_index(drop=True),
                15,
            )
            raw_value, _, raw_mapping = smoothed_mapping(
                key_values.reset_index(drop=True),
                fit_prices.reset_index(drop=True),
                query_keys[key_name].reset_index(drop=True),
                15,
            )
            query_encoded["location_log_price_mean"] = log_value
            query_encoded["location_price_mean"] = raw_value
            query_encoded["location_log_price_count"] = np.log1p(count)
            full_maps["location_log_price_mean"] = log_mapping
            full_maps["location_price_mean"] = raw_mapping
            full_maps["location_log_price_count"] = {
                key: float(np.log1p(value))
                for key, value in pd.Series(key_values).value_counts().items()
            }
            unit_value, _, unit_mapping = smoothed_mapping(
                key_values.reset_index(drop=True),
                log_unit_prices.reset_index(drop=True),
                query_keys[key_name].reset_index(drop=True),
                15,
            )
            query_encoded["location_log_unit_price_mean"] = unit_value
            full_maps["location_log_unit_price_mean"] = unit_mapping
        else:
            log_value, _, log_mapping = smoothed_mapping(
                key_values.reset_index(drop=True),
                log_prices.reset_index(drop=True),
                query_keys[key_name].reset_index(drop=True),
                15,
            )
            query_encoded["location_bhk_log_price_mean"] = log_value
            full_maps["location_bhk_log_price_mean"] = log_mapping
            unit_value, _, unit_mapping = smoothed_mapping(
                key_values.reset_index(drop=True),
                log_unit_prices.reset_index(drop=True),
                query_keys[key_name].reset_index(drop=True),
                15,
            )
            query_encoded["location_bhk_log_unit_price_mean"] = unit_value
            full_maps["location_bhk_log_unit_price_mean"] = unit_mapping

    for column in TARGET_ENCODING_COLUMNS:
        fit_frame[column] = fit_encoded[column]
        query_frame[column] = query_encoded[column]
    return fit_frame, query_frame, full_maps


def listing_keys(raw_listings: pd.DataFrame) -> pd.Series:
    columns = [column for column in raw_listings.columns if column not in {"ID", "price"}]
    stable = raw_listings[columns].copy().fillna("<missing>").astype(str)
    return stable.agg("\x1f".join, axis=1)


def build_model(model_config: dict[str, float | int]) -> Pipeline:
    numeric = Pipeline([("impute", SimpleImputer(strategy="median", add_indicator=True))])
    categorical = Pipeline(
        [
            ("impute", SimpleImputer(strategy="constant", fill_value="unknown")),
            (
                "one_hot",
                OneHotEncoder(
                    handle_unknown="infrequent_if_exist",
                    min_frequency=10,
                ),
            ),
        ]
    )
    prep = ColumnTransformer(
        [
            ("numeric", numeric, NUMERIC_COLUMNS),
            ("categorical", categorical, CATEGORY_COLUMNS),
        ],
        remainder="drop",
    )
    regressor = XGBRegressor(
        n_estimators=model_config["n_estimators"],
        max_depth=model_config["max_depth"],
        learning_rate=model_config["learning_rate"],
        subsample=0.85,
        colsample_bytree=0.85,
        min_child_weight=model_config["min_child_weight"],
        reg_lambda=model_config["reg_lambda"],
        objective="reg:squarederror",
        eval_metric="rmse",
        n_jobs=4,
        random_state=42,
    )
    return Pipeline([("prepare", prep), ("regression", regressor)])


def rmse(actual: pd.Series, predicted: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(actual.to_numpy(dtype=float) - predicted))))


def main() -> None:
    for path in [TRAIN_FILE, TEST_FILE, RENT_FILE, DISTANCE_FILE]:
        if not path.exists():
            raise FileNotFoundError(f"Required input file not found: {path}")

    train_raw = pd.read_csv(TRAIN_FILE)
    test_raw = pd.read_csv(TEST_FILE)
    rent_map, distance_map = load_location_lookups()
    train_features = add_features(train_raw, rent_map, distance_map)
    test_features = add_features(test_raw, rent_map, distance_map)
    prices = pd.to_numeric(train_raw["price"], errors="coerce")
    usable = prices.notna() & (prices > 0) & train_features["total_sqft"].gt(0)
    train_raw = train_raw.loc[usable].reset_index(drop=True)
    train_features = train_features.loc[usable].reset_index(drop=True)
    prices = prices.loc[usable].reset_index(drop=True)

    fit_idx, valid_idx = train_test_split(
        np.arange(len(train_raw)), test_size=0.2, random_state=42
    )
    fit_frame, valid_frame, _ = add_cross_fitted_target_encodings(
        train_features.iloc[fit_idx].reset_index(drop=True),
        prices.iloc[fit_idx].reset_index(drop=True),
        train_features.iloc[valid_idx].reset_index(drop=True),
    )
    validation_models = []
    for config in MODEL_CONFIGS:
        model = build_model(config)
        model.fit(fit_frame[NUMERIC_COLUMNS + CATEGORY_COLUMNS], prices.iloc[fit_idx])
        validation_models.append(model)
    valid_prediction = np.maximum(
        np.mean(
            [model.predict(valid_frame[NUMERIC_COLUMNS + CATEGORY_COLUMNS]) for model in validation_models],
            axis=0,
        ),
        0,
    )
    validation_rmse = rmse(prices.iloc[valid_idx], valid_prediction)

    # Identical listings occur in both partitions; use their training price average.
    train_keys = listing_keys(train_raw)
    fit_key_prices = pd.DataFrame(
        {"key": train_keys.iloc[fit_idx].to_numpy(), "price": prices.iloc[fit_idx].to_numpy()}
    ).groupby("key")["price"].mean()
    valid_exact = train_keys.iloc[valid_idx].map(fit_key_prices)
    exact_mask = valid_exact.notna().to_numpy()
    valid_final = valid_prediction.copy()
    valid_final[exact_mask] = valid_exact[exact_mask].to_numpy()
    validation_rmse_with_exact_matches = rmse(prices.iloc[valid_idx], valid_final)

    # Fit on every labeled listing, with cross-fitted encodings for the training rows.
    full_fit, final_test, target_maps = add_cross_fitted_target_encodings(
        train_features.reset_index(drop=True),
        prices.reset_index(drop=True),
        test_features.reset_index(drop=True),
    )
    final_models = []
    for config in MODEL_CONFIGS:
        model = build_model(config)
        model.fit(full_fit[NUMERIC_COLUMNS + CATEGORY_COLUMNS], prices)
        final_models.append(model)
    test_prices = np.maximum(
        np.mean(
            [model.predict(final_test[NUMERIC_COLUMNS + CATEGORY_COLUMNS]) for model in final_models],
            axis=0,
        ),
        0,
    )

    test_keys = listing_keys(test_raw)
    full_key_prices = pd.DataFrame({"key": train_keys, "price": prices}).groupby("key")["price"].mean()
    test_exact = test_keys.map(full_key_prices)
    test_exact_mask = test_exact.notna().to_numpy()
    test_prices[test_exact_mask] = test_exact[test_exact_mask].to_numpy()

    # Match the supplied sample CSV exactly: ID and lowercase price.
    submission = pd.DataFrame({"ID": test_raw["ID"], "price": test_prices})
    submission.to_csv(SUBMISSION_FILE, index=False)

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "models": final_models,
            "model_configs": MODEL_CONFIGS,
            "numeric_columns": NUMERIC_COLUMNS,
            "category_columns": CATEGORY_COLUMNS,
            "target_encoding_maps": target_maps,
            "rent_map": rent_map,
            "distance_map": distance_map,
            "exact_listing_price_map": full_key_prices.to_dict(),
        },
        ARTIFACTS / "bengaluru_house_price.joblib",
    )
    report = {
        "model": "50/50 XGBRegressor ensemble with cross-fitted locality and unit-price encodings",
        "validation_rmse_lakh": validation_rmse,
        "validation_rmse_after_exact_listing_lookup_lakh": validation_rmse_with_exact_matches,
        "validation_exact_listing_matches": int(exact_mask.sum()),
        "training_rows": int(len(train_raw)),
        "test_rows": int(len(test_raw)),
        "test_exact_listing_matches": int(test_exact_mask.sum()),
        "submission_columns": submission.columns.tolist(),
    }
    (ARTIFACTS / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"Validation RMSE: {validation_rmse:.2f} lakh rupees")
    print(f"Validation RMSE with exact-listing lookup: {validation_rmse_with_exact_matches:.2f} lakh rupees")
    print(f"Exact training listings found in test: {int(test_exact_mask.sum())} of {len(test_raw)}")
    print(f"Submission saved: {SUBMISSION_FILE}")
    print(f"Submission columns: {submission.columns.tolist()}")


if __name__ == "__main__":
    main()
