from __future__ import annotations

import pandas as pd

from shijie.connectors.linked.discovery import (
    AgendaDiscoveryConnector,
    build_central_to_province_panel,
    build_firm_internal_panel,
    build_firm_to_government_panel,
    build_province_to_city_panel,
)


def _firm_panel() -> pd.DataFrame:
    rows: list[dict] = []
    for firm_id, city, province, offset in (
        ("000001", "甲", "甲省", 0.0),
        ("000002", "甲", "甲省", 1.0),
    ):
        for year in (2020, 2021, 2022):
            value = float(year - 2019) + offset
            rows.append(
                {
                    "firm_id": firm_id,
                    "year": year,
                    "city": city,
                    "province": province,
                    "industry": "C",
                    "is_financial": False,
                    "roa": value,
                    "roe": value + 1,
                    "leverage": value + 2,
                    "asset_growth": value + 3,
                    "net_assets_ps": value + 4,
                    "revenue_ps": value + 5,
                    "mda_digital_technology_says": int(year >= 2021),
                    "mda_green_transition_says": int(year >= 2022),
                    "mda_rnd_innovation_says": 1,
                    "mda_digital_technology_count": year - 2019,
                    "mda_green_transition_count": year - 2020,
                    "mda_rnd_innovation_count": year - 2018,
                    "mda_digital_technology_per_10k": value / 10,
                    "mda_green_transition_per_10k": value / 20,
                    "mda_rnd_innovation_per_10k": value / 30,
                }
            )
    return pd.DataFrame(rows)


def test_firm_internal_panel_uses_prior_year_values() -> None:
    result = build_firm_internal_panel(_firm_panel())

    firm = result.loc[result["firm_id"].eq("000001")].set_index("year")
    assert list(firm.index) == [2021, 2022]
    assert firm.loc[2021, "lag1_roa"] == 1.0
    assert firm.loc[2022, "lag1_mda_digital_technology_says"] == 1
    assert firm.loc[2022, "roa"] == 3.0


def test_firm_to_government_uses_financial_t_plus_1_and_mda_t_plus_2() -> None:
    government = pd.DataFrame(
        {
            "city": ["甲", "甲", "甲"],
            "province": ["甲省", "甲省", "甲省"],
            "year": [2021, 2022, 2023],
            "gov_digital_technology_count": [1, 2, 3],
        }
    )

    result = build_firm_to_government_panel(_firm_panel(), government).set_index("year")

    assert result.loc[2021, "lag1_city_mean_roa"] == 1.5
    assert pd.isna(result.loc[2021, "lag2_city_share_digital_technology"])
    assert result.loc[2022, "lag2_city_share_digital_technology"] == 0.0
    assert result.loc[2023, "lag2_city_share_digital_technology"] == 1.0


def test_central_to_province_panel_lags_parent_report_one_year() -> None:
    central = pd.DataFrame(
        {"year": [2020, 2021], "gov_green_transition_count": [2, 5]}
    )
    provinces = pd.DataFrame(
        {
            "province": ["甲省", "甲省"],
            "year": [2021, 2022],
            "gov_green_transition_count": [7, 9],
        }
    )

    result = build_central_to_province_panel(central, provinces)

    assert list(result["lag1_central_green_transition_count"]) == [2, 5]
    assert list(result["province_green_transition_count"]) == [7, 9]


def test_province_to_city_panel_matches_subordinate_city_and_lags_parent() -> None:
    provinces = pd.DataFrame(
        {
            "province": ["甲省"],
            "year": [2020],
            "gov_rnd_innovation_per_10k": [1.2],
        }
    )
    cities = pd.DataFrame(
        {
            "city": ["甲"],
            "province": ["甲省"],
            "year": [2021],
            "gov_rnd_innovation_per_10k": [2.4],
        }
    )

    result = build_province_to_city_panel(provinces, cities)

    assert result.loc[0, "lag1_province_rnd_innovation_per_10k"] == 1.2
    assert result.loc[0, "city_rnd_innovation_per_10k"] == 2.4


def test_relation_connector_exposes_public_coverage_metadata() -> None:
    class FakeBase:
        def _load_table(self, table: str) -> pd.DataFrame:
            assert table == "firm_year_discourse"
            return _firm_panel()

        def fingerprint(self) -> str:
            return "sha256:base"

        def capabilities(self) -> set[str]:
            return {"real_world_data", "documents"}

    connector = AgendaDiscoveryConnector(FakeBase())  # type: ignore[arg-type]
    connector.configure_autonomous_relation(
        relation="firm_internal",
        government_level="not_applicable",
        sample_domain="all",
    )

    coverage = connector.coverage_report()

    assert coverage["research_relation"] == "firm_internal"
    assert coverage["required_cluster"] == "firm_id"
    assert coverage["rows"] == 4
    assert coverage["period_range"] == [2021, 2022]
