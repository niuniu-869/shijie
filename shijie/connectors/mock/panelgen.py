from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from shijie.connectors.mock.texts import CONCEPTS


YEARS = np.arange(2008, 2024, dtype=np.int16)
INDUSTRIES = tuple(chr(ord("A") + offset) for offset in range(19))
TECH_INDUSTRIES = frozenset({"C", "I", "M"})
TABLE_NAMES = (
    "firm_year_panel",
    "policy_events",
    "city_year",
    "firm_city_history",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint_payload(data_dir: str | Path) -> dict[str, Any]:
    """合并四个 parquet 的文件级 SHA-256，生成快照指纹。"""
    data_path = Path(data_dir)
    file_hashes: dict[str, str] = {}
    combined = hashlib.sha256()
    for table in TABLE_NAMES:
        filename = f"{table}.parquet"
        digest = _sha256_file(data_path / filename)
        file_hashes[filename] = f"sha256:{digest}"
        combined.update(filename.encode("utf-8"))
        combined.update(b"\0")
        combined.update(bytes.fromhex(digest))
    return {
        "algorithm": "sha256",
        "files": file_hashes,
        "snapshot_fingerprint": f"sha256:{combined.hexdigest()}",
    }


def _generate_city_year(
    rng: np.random.Generator, n_cities: int
) -> tuple[pd.DataFrame, pd.DataFrame]:
    city_ids = np.array(
        [f"C{number:03d}" for number in range(1, n_cities + 1)], dtype=object
    )
    tiers = np.tile(np.arange(1, 5, dtype=np.int8), int(np.ceil(n_cities / 4)))[
        :n_cities
    ]
    rng.shuffle(tiers)
    cities = pd.DataFrame({"city_id": city_ids, "city_tier": tiers})

    rows: list[dict[str, Any]] = []
    for city_id, tier in cities.itertuples(index=False):
        gdp_state = rng.normal(0.0, 0.012)
        fiscal_base = 0.12 + (4 - tier) * 0.025 + rng.normal(0.0, 0.01)
        for year in YEARS:
            gdp_state = 0.65 * gdp_state + rng.normal(0.0, 0.012)
            gdp_growth = np.clip(0.045 + (4 - tier) * 0.006 + gdp_state, -0.08, 0.18)
            fiscal_ratio = np.clip(
                fiscal_base + 0.002 * (int(year) - 2008) + rng.normal(0.0, 0.012),
                0.05,
                0.45,
            )
            rows.append(
                {
                    "city_id": city_id,
                    "year": int(year),
                    "city_tier": int(tier),
                    "gdp_growth": float(gdp_growth),
                    "fiscal_ratio": float(fiscal_ratio),
                }
            )
    city_year = pd.DataFrame(rows)
    city_year["year"] = city_year["year"].astype("int16")
    city_year["city_tier"] = city_year["city_tier"].astype("int8")
    return cities, city_year


def _generate_policy_events(
    rng: np.random.Generator, cities: pd.DataFrame
) -> pd.DataFrame:
    tier_weights = cities["city_tier"].map({1: 2.2, 2: 1.5, 3: 1.0, 4: 0.65})
    treatment_count = round(len(cities) * 0.60)
    batch_probabilities = {
        1: np.array([0.55, 0.30, 0.15]),
        2: np.array([0.40, 0.35, 0.25]),
        3: np.array([0.22, 0.38, 0.40]),
        4: np.array([0.10, 0.30, 0.60]),
    }
    event_years = np.array([2019, 2020, 2021], dtype=np.int16)

    rows: list[dict[str, Any]] = []
    for concept in CONCEPTS:
        treated_positions = rng.choice(
            len(cities),
            size=treatment_count,
            replace=False,
            p=tier_weights.to_numpy() / tier_weights.sum(),
        )
        treated = cities.iloc[treated_positions]
        for city_id, tier in treated.itertuples(index=False):
            event_year = int(rng.choice(event_years, p=batch_probabilities[int(tier)]))
            rows.append(
                {
                    "city_id": city_id,
                    "event_type": f"pilot_zone_{concept}",
                    "event_year": event_year,
                    "batch": f"batch_{event_year}",
                }
            )
    events = pd.DataFrame(rows).sort_values(
        ["event_type", "city_id"], ignore_index=True
    )
    events["event_year"] = events["event_year"].astype("int16")
    return events


def _generate_firm_history(
    rng: np.random.Generator,
    firm_ids: np.ndarray,
    city_ids: np.ndarray,
) -> tuple[pd.DataFrame, np.ndarray, dict[int, tuple[int, str]]]:
    initial_cities = rng.choice(city_ids, size=len(firm_ids), replace=True)
    migrant_count = round(len(firm_ids) * 0.05)
    migrant_positions = set(
        int(position)
        for position in rng.choice(len(firm_ids), migrant_count, replace=False)
    )
    moves: dict[int, tuple[int, str]] = {}
    rows: list[dict[str, Any]] = []

    for firm_no, (firm_id, initial_city) in enumerate(
        zip(firm_ids, initial_cities, strict=True)
    ):
        if firm_no not in migrant_positions:
            rows.append(
                {
                    "firm_id": firm_id,
                    "city_id": initial_city,
                    "start_year": 2008,
                    "end_year": 2023,
                }
            )
            continue

        move_year = int(rng.integers(2013, 2021))
        new_city = str(rng.choice(city_ids))
        while new_city == initial_city:
            new_city = str(rng.choice(city_ids))
        moves[firm_no] = (move_year, new_city)
        rows.extend(
            [
                {
                    "firm_id": firm_id,
                    "city_id": initial_city,
                    "start_year": 2008,
                    "end_year": move_year - 1,
                },
                {
                    "firm_id": firm_id,
                    "city_id": new_city,
                    "start_year": move_year,
                    "end_year": 2023,
                },
            ]
        )

    history = pd.DataFrame(rows)
    history[["start_year", "end_year"]] = history[["start_year", "end_year"]].astype(
        "int16"
    )
    return history, initial_cities, moves


def _ar1_by_firm(
    firm_numbers: np.ndarray,
    *,
    rho: float,
    innovation_sd: float,
    rng: np.random.Generator,
) -> np.ndarray:
    output = np.empty(len(firm_numbers), dtype=np.float64)
    starts = np.flatnonzero(np.r_[True, firm_numbers[1:] != firm_numbers[:-1]])
    ends = np.r_[starts[1:], len(firm_numbers)]
    for start, end in zip(starts, ends, strict=True):
        state = rng.normal(0.0, innovation_sd / np.sqrt(1.0 - rho**2))
        for position in range(int(start), int(end)):
            state = rho * state + rng.normal(0.0, innovation_sd)
            output[position] = state
    return output


def _standardize(values: pd.Series) -> np.ndarray:
    array = values.to_numpy(dtype=np.float64)
    standard_deviation = array.std()
    if standard_deviation == 0:
        return np.zeros_like(array)
    return (array - array.mean()) / standard_deviation


def _generate_firm_panel(
    rng: np.random.Generator,
    *,
    n_firms: int,
    cities: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    firm_ids = np.array(
        [f"F{number:06d}" for number in range(1, n_firms + 1)], dtype=object
    )
    city_ids = cities["city_id"].to_numpy(dtype=object)
    city_tier = cities.set_index("city_id")["city_tier"].to_dict()
    history, initial_cities, moves = _generate_firm_history(rng, firm_ids, city_ids)

    industries = rng.choice(np.array(INDUSTRIES, dtype=object), size=n_firms)
    industry_number = np.array([INDUSTRIES.index(value) for value in industries])
    industry_asset_effects = np.linspace(-0.30, 0.30, len(INDUSTRIES))
    firm_effect = rng.normal(0.0, 0.55, size=n_firms)
    tier_premium = np.array(
        [0.12 * (4 - int(city_tier[city])) for city in initial_cities]
    )
    size_propensity = (
        firm_effect + industry_asset_effects[industry_number] + tier_premium
    )
    size_z = (size_propensity - size_propensity.mean()) / size_propensity.std()
    soe_probability = 1.0 / (1.0 + np.exp(-(-0.95 + 0.55 * size_z)))
    is_soe = (rng.random(n_firms) < soe_probability).astype(np.int8)

    list_year = np.full(n_firms, 2008, dtype=np.int16)
    later_listed = rng.random(n_firms) < 0.40
    list_year[later_listed] = rng.integers(
        2009, 2017, size=int(later_listed.sum()), dtype=np.int16
    )
    delist_year = np.full(n_firms, 2023, dtype=np.int16)
    delisted = rng.choice(n_firms, size=round(n_firms * 0.08), replace=False)
    for firm_no in delisted:
        earliest = max(2012, int(list_year[firm_no]) + 2)
        delist_year[firm_no] = int(rng.integers(earliest, 2023))

    roa_effect = rng.normal(0.0, 0.025, size=n_firms)
    leverage_base = rng.beta(
        2.0 + 0.12 * (industry_number % 4),
        3.2 - 0.08 * (industry_number % 4),
    )
    tech_firm = np.isin(industries, list(TECH_INDUSTRIES))
    positive_rd_mean = np.where(tech_firm, 0.052, 0.008)
    rd_firm_base = rng.lognormal(
        mean=np.log(positive_rd_mean) - 0.5 * 0.35**2,
        sigma=0.35,
    )

    records: list[dict[str, Any]] = []
    for firm_no in range(n_firms):
        size_state = rng.normal(0.0, 0.16)
        for year in range(int(list_year[firm_no]), int(delist_year[firm_no]) + 1):
            size_state = 0.90 * size_state + rng.normal(0.0, 0.12)
            size = (
                11.25
                + industry_asset_effects[industry_number[firm_no]]
                + firm_effect[firm_no]
                + 0.035 * (year - 2008)
                + 0.18 * is_soe[firm_no]
                + size_state
            )
            city = str(initial_cities[firm_no])
            move = moves.get(firm_no)
            if move is not None and year >= move[0]:
                city = move[1]

            roa = np.clip(
                0.045
                + 0.012 * (size - 11.25)
                + roa_effect[firm_no]
                + 0.004 * np.sin((year - 2008) / 2)
                + rng.normal(0.0, 0.055),
                -0.3,
                0.4,
            )
            leverage = np.clip(
                leverage_base[firm_no]
                + 0.012 * (industry_number[firm_no] - 9) / 9
                + rng.normal(0.0, 0.065),
                0.0,
                1.0,
            )
            rd_intensity = rd_firm_base[firm_no] * np.exp(
                0.018 * (year - 2008) + rng.normal(0.0, 0.32)
            )
            if rng.random() < 0.40:
                rd_intensity = 0.0
            soft_assets = np.clip(
                0.035 + 0.85 * rd_intensity + rng.normal(0.0, 0.035),
                0.0,
                0.45,
            )
            employees = 0.82 * size - 2.9 + rng.normal(0.0, 0.34)
            patent_mean = min(
                35.0,
                float(np.exp(-0.65 + 18.0 * rd_intensity + 0.12 * (size - 11.25))),
            )
            dispersion = 1.8
            patent_cnt = rng.negative_binomial(
                dispersion, dispersion / (dispersion + patent_mean)
            )

            records.append(
                {
                    "_firm_no": firm_no,
                    "firm_id": firm_ids[firm_no],
                    "year": year,
                    "city_id": city,
                    "industry": industries[firm_no],
                    "non_tech": int(not tech_firm[firm_no]),
                    "is_soe": int(is_soe[firm_no]),
                    "size": float(size),
                    "roa": float(roa),
                    "leverage": float(leverage),
                    "rd_intensity": float(rd_intensity),
                    "soft_assets": float(soft_assets),
                    "employees": float(employees),
                    "patent_cnt": int(patent_cnt),
                    "nc_admin_expense": float(
                        0.055 * size + 0.015 * leverage + rng.normal(0.0, 0.035)
                    ),
                    "x_tech_reserve": float(rng.normal(0.0, 1.0)),
                    "x_mediator": float(rng.normal(0.0, 1.0)),
                }
            )

    panel = pd.DataFrame(records)
    panel["year"] = panel["year"].astype("int16")
    panel["non_tech"] = panel["non_tech"].astype("int8")
    panel["is_soe"] = panel["is_soe"].astype("int8")
    panel["_city_tier"] = panel["city_id"].map(city_tier).astype("int8")

    lagged_rd = panel.groupby("_firm_no", sort=False)["rd_intensity"].shift(1)
    lagged_rd = lagged_rd.fillna(panel["rd_intensity"])
    elapsed = panel["year"].to_numpy(dtype=np.float64) - 2008.0
    size_standardized = _standardize(panel["size"])
    rd_standardized = _standardize(panel["rd_intensity"])
    firm_numbers = panel["_firm_no"].to_numpy(dtype=np.int32)
    industry_affinity = rng.normal(0.0, 0.20, size=(len(INDUSTRIES), len(CONCEPTS)))
    firm_propensity = rng.normal(0.0, 0.24, size=(n_firms, len(CONCEPTS)))
    firm_outcome_effect = rng.normal(0.0, 0.15, size=(n_firms, len(CONCEPTS)))

    for concept_no, concept in enumerate(CONCEPTS):
        latent = (
            0.35 * size_standardized
            + 0.50 * rd_standardized
            + industry_affinity[industry_number[firm_numbers], concept_no]
            + firm_propensity[firm_numbers, concept_no]
        )
        tier_trend = (4 - panel["_city_tier"].to_numpy()) * elapsed
        firm_fe = firm_outcome_effect[firm_numbers, concept_no]
        kw_error = _ar1_by_firm(firm_numbers, rho=0.45, innovation_sd=0.48, rng=rng)
        adopt_error = _ar1_by_firm(firm_numbers, rho=0.88, innovation_sd=0.14, rng=rng)
        panel[f"kw_score_{concept}"] = (
            0.20
            + 1.20 * latent
            + 0.022 * elapsed
            + 0.007 * tier_trend
            + firm_fe
            + kw_error
        )
        panel[f"adopt_score_{concept}"] = (
            0.12
            + 0.60 * latent
            + 0.30 * lagged_rd.to_numpy()
            + 0.007 * elapsed
            + 0.0025 * tier_trend
            + 0.65 * firm_fe
            + adopt_error
        )

    float_columns = [
        "size",
        "roa",
        "leverage",
        "rd_intensity",
        "soft_assets",
        "employees",
        "nc_admin_expense",
        "x_tech_reserve",
        "x_mediator",
        *(f"kw_score_{concept}" for concept in CONCEPTS),
        *(f"adopt_score_{concept}" for concept in CONCEPTS),
    ]
    missing = rng.random((len(panel), len(float_columns))) < 0.03
    for column_no, column in enumerate(float_columns):
        panel.loc[missing[:, column_no], column] = np.nan
    patent_missing = rng.random(len(panel)) < 0.03
    panel["patent_cnt"] = pd.array(
        panel["patent_cnt"].mask(patent_missing), dtype="Int64"
    )

    eligible_firms = panel.groupby("firm_id").size().loc[lambda count: count >= 8].index
    duplicate_bases = rng.choice(eligible_firms.to_numpy(), size=2, replace=False)
    duplicate_rows: list[pd.DataFrame] = []
    duplicate_history: list[pd.DataFrame] = []
    for base_id in duplicate_bases:
        variant_id = f"{base_id}-A"
        variant_rows = panel.loc[panel["firm_id"].eq(base_id)].copy()
        variant_rows["firm_id"] = variant_id
        duplicate_rows.append(variant_rows)
        variant_history = history.loc[history["firm_id"].eq(base_id)].copy()
        variant_history["firm_id"] = variant_id
        duplicate_history.append(variant_history)
    panel = pd.concat([panel, *duplicate_rows], ignore_index=True)
    history = pd.concat([history, *duplicate_history], ignore_index=True)

    panel = panel.drop(columns=["_firm_no", "_city_tier"])
    panel_columns = [
        "firm_id",
        "year",
        "city_id",
        "industry",
        "non_tech",
        "is_soe",
        "size",
        "roa",
        "leverage",
        "rd_intensity",
        "soft_assets",
        "employees",
        "patent_cnt",
        *(f"kw_score_{concept}" for concept in CONCEPTS),
        *(f"adopt_score_{concept}" for concept in CONCEPTS),
        "nc_admin_expense",
        "x_tech_reserve",
        "x_mediator",
    ]
    panel = panel[panel_columns].sort_values(["firm_id", "year"], ignore_index=True)
    history = history.sort_values(["firm_id", "start_year"], ignore_index=True)
    return panel, history


def generate_mock_data(
    *, seed: int, out: str | Path, n_firms: int = 2_000, n_cities: int = 300
) -> dict[str, Any]:
    """生成固定种子的四表 mock 数据快照并写入指纹文件。"""
    if n_firms < 10:
        raise ValueError("n_firms 必须至少为 10")
    if n_cities < 4:
        raise ValueError("n_cities 必须至少为 4")

    output_dir = Path(out)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    cities, city_year = _generate_city_year(rng, n_cities)
    policy_events = _generate_policy_events(rng, cities)
    firm_panel, firm_history = _generate_firm_panel(rng, n_firms=n_firms, cities=cities)
    tables = {
        "firm_year_panel": firm_panel,
        "policy_events": policy_events,
        "city_year": city_year,
        "firm_city_history": firm_history,
    }
    for table_name in TABLE_NAMES:
        tables[table_name].to_parquet(
            output_dir / f"{table_name}.parquet",
            index=False,
            engine="pyarrow",
            compression="snappy",
        )

    payload = fingerprint_payload(output_dir)
    (output_dir / "fingerprint.json").write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成实界 mock 企业面板快照")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=Path("data/mock_v1"))
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    payload = generate_mock_data(seed=args.seed, out=args.out)
    for table_name in TABLE_NAMES:
        table = pd.read_parquet(args.out / f"{table_name}.parquet")
        print(f"{table_name}: rows={len(table)}")
    print(f"fingerprint: {payload['snapshot_fingerprint']}")


if __name__ == "__main__":
    main()
