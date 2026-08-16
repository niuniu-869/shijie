from __future__ import annotations

import argparse
import os
import json
import sys
from pathlib import Path

import pytest
import yaml

import shijie.actor.loop as actor_loop
import shijie.taskgen.auto_enum as auto_enum
from shijie.connectors.finratio.connector import FinRatioConnector
from shijie.connectors.profile import registered_profile_column_names
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType
from shijie.taskgen.auto_enum import build_auto_enum_environment


PROJECT_ROOT = Path(__file__).parents[1]

# 本文件跑的是真实 RESSET 面板上的 finratio 连接器（profile 由真实 CSV 现算），
# 没有真实数据时跳过而不是失败——与仓库里其余数据依赖测试同口径。
pytestmark = pytest.mark.skipif(
    not os.environ.get("SHIJIE_RESSET_DIR"),
    reason="需要真实 RESSET 数据目录：未设置 SHIJIE_RESSET_DIR",
)


REQUIRED_FINRATIO_COLUMNS = {
    "industry_demand_shock",
    "inventory_turnover",
    "operating_cash_flow_growth",
    "revenue_cash_content",
}


def test_finratio_wiring_is_real_not_monkeypatched() -> None:
    """卡 ENUM2 当时用 monkeypatch 模拟了两处接线，测试因此与真实接线无关。

    接线已由编排者落地（profile 注册 FinRatioConnector、core/diagnostics 收编族 id），
    这条判据直接查真实对象，模拟版本一旦被删就必须仍然成立。
    """

    assert FinRatioConnector.profile_column_names() <= registered_profile_column_names()
    assert "auto_enum_finratio_v1" in actor_loop._REAL_CORPUS_FAMILY_IDS


def test_finratio_auto_enum_uses_registered_roles_and_real_assignment_layer() -> None:
    connector, generator = build_auto_enum_environment(
        seed=42,
        connector_name="finratio",
    )
    rows, stats = generator.enumerate_queue_rows()
    profile = connector.dataset_profile()
    role_by_name = {column.name: column.role.value for column in profile.columns}

    assert rows
    assert stats["accepted_before_limit"] == len(rows)
    assert {row["generator_params"]["x"] for row in rows} == {"industry_demand_shock"}
    assert {row["generator_params"]["y"] for row in rows} == {
        "inventory_turnover",
        "operating_cash_flow_growth",
        "revenue_cash_content",
    }
    assert all(row["connector"] == "auto_enum_finratio" for row in rows)
    assert all(row["prescreen"]["cluster_count"] >= 30 for row in rows)
    assert all(row["prescreen"]["max_dominant_share"] is None for row in rows)
    assert all(
        role_by_name[row["generator_params"]["x"]] == "treatment" for row in rows
    )
    assert all(role_by_name[row["generator_params"]["y"]] == "outcome" for row in rows)


def test_finratio_sample_domains_are_only_kept_when_they_change_real_rows() -> None:
    connector, generator = build_auto_enum_environment(
        seed=42,
        connector_name="finratio",
    )
    rows, stats = generator.enumerate_queue_rows()
    profile = connector.dataset_profile()
    panel = connector.fetch_panel(
        unit="firm_year",
        variables=["is_financial", "industry_demand_shock"],
        year_range=profile.period_range,
    ).df
    expected_domains = {"all"}
    masks = {
        "manufacturing": panel["industry"].isin(("C",)),
        "tech_services": panel["industry"].isin(("I", "M")),
        "non_financial": ~panel["industry"].isin(("J",)) & ~panel["is_financial"],
    }
    expected_domains.update(
        domain for domain, mask in masks.items() if int(mask.sum()) != len(panel)
    )

    assert {
        row["generator_params"]["sample_domain"] for row in rows
    } == expected_domains
    assert stats["rejected"]["sample_domain"] == 0


def test_unsupported_sample_domains_are_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, generator = build_auto_enum_environment(
        seed=42,
        connector_name="finratio",
    )
    original_fetch_panel = connector.fetch_panel

    def fetch_without_domain_variation(**kwargs: object) -> object:
        result = original_fetch_panel(**kwargs)
        result.df = result.df.copy()
        result.df["industry"] = "C"
        result.df["is_financial"] = False
        return result

    monkeypatch.setattr(connector, "fetch_panel", fetch_without_domain_variation)
    rows, stats = generator.enumerate_queue_rows()

    assert {row["generator_params"]["sample_domain"] for row in rows} == {"all"}
    assert stats["rejected"]["sample_domain"] == 9
    assert stats["rejected"]["layer_n"] == 0


def test_finratio_queue_is_byte_deterministic(tmp_path: Path) -> None:
    _, generator = build_auto_enum_environment(seed=42, connector_name="finratio")
    first, _, _ = generator.write_queue("first", queue_dir=tmp_path)
    second, _, _ = generator.write_queue("second", queue_dir=tmp_path)

    assert first.read_bytes() == second.read_bytes()


def test_finratio_scripted_run_records_spec_and_completed_estimate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scripts_path = PROJECT_ROOT / "scripts"
    monkeypatch.syspath_prepend(str(scripts_path))
    sys.modules.pop("run_task", None)
    import run_task

    _, generator = build_auto_enum_environment(seed=42, connector_name="finratio")
    rows, _ = generator.enumerate_queue_rows(limit=1)
    params = rows[0]["generator_params"]
    script_path = tmp_path / "auto_enum_finratio.yaml"
    script_path.write_text(
        f"""main:
  - {{name: list_data, arguments: {{}}}}
  - {{name: query_panel, arguments: {{variables: [industry_demand_shock, {params["y"]}], year_range: [1991, 2024], filters: {{}}}}}}
  - {{name: propose_claim, arguments: {{hypothesis: "行业需求暴露与企业财务结果系统性相关", x: industry_demand_shock, y: {params["y"]}, expected_direction: positive, planned_design: panel_fe_ols, planned_diagnostics: []}}}}
  - {{name: register_spec, arguments: {{estimator: feols, y: {params["y"]}, x: industry_demand_shock, controls: [], fe: [firm_id, year], cluster: industry_year}}}}
  - {{name: estimate, arguments: {{spec_id: "$LAST_SPEC_ID"}}}}
  - {{name: finalize_claim, arguments: {{verdict_value: "null", level: NA, caveats: [{{type: design_limit, note: "该暴露来自同行企业均值，不是外部冲击"}}]}}}}
""",
        encoding="utf-8",
    )
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    private_root = tmp_path / "private"
    args = argparse.Namespace(
        task_type=None,
        flagship=False,
        params_json=json.dumps(params, ensure_ascii=False),
        dry_run=False,
        seed=42,
        model="scripted",
        script=script_path,
        connector="auto_enum_finratio",
    )
    monkeypatch.setattr(run_task, "private_store_root", lambda: private_root)
    monkeypatch.chdir(workdir)

    run_dir, claim, _, _ = run_task.run_task(args)
    run_meta = yaml.safe_load((run_dir / "run.yaml").read_text(encoding="utf-8"))
    entries = list(Ledger(run_dir / "ledger.jsonl", run_meta).tail(0))

    assert any(
        entry.event is EventType.SPEC and isinstance(entry.payload.get("spec"), dict)
        for entry in entries
    )
    assert any(
        entry.event is EventType.ESTIMATE and entry.payload.get("status") == "completed"
        for entry in entries
    )
    assert all(caveat.type != "forced_archive" for caveat in claim.result.caveats)
    assert REQUIRED_FINRATIO_COLUMNS <= auto_enum.registered_profile_column_names()
