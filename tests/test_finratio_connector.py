from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

from shijie.actor.skills import default_skills_root, load_catalog
from shijie.connectors.finratio import FinRatioConnector, build_finratio_panel
from shijie.connectors.finratio import panel as finratio_panel
from shijie.connectors.profile import ColumnRole, Measurement, Variation
from shijie.connectors.resset.loader import (
    LoadReport,
    _CINFO_COLUMNS,
    _FINRATIO_COLUMNS,
    load_financial_ratios,
)
from shijie.core.ledger import Ledger
from shijie.core.schemas import EventType, TaskPublic
from shijie.taskgen.finratio import FAMILY_PATH, FinRatioTaskGenerator


PROJECT_ROOT = Path(__file__).parents[1]
FORBIDDEN_TASK_TERMS = (
    "数字经济",
    "绿色转型",
    "专精特新",
    "政府工作报告",
    "年报",
    "MD&A",
)
FORBIDDEN_MODEL_TERMS = ("track", "truth", "dgp", "oracle")


def _write_resset_fixture(
    root: Path,
    *,
    industries: dict[str, int],
    years: range,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    cinfo_header = [f"column_{index}" for index in range(58)]
    cinfo_rows: list[list[str]] = []
    finratio_rows: list[dict[str, str]] = []
    company_number = 1

    for industry_number, (industry, firm_count) in enumerate(industries.items()):
        for firm_number in range(firm_count):
            stock_code = f"{company_number:06d}"
            cinfo = [""] * 58
            cinfo[2] = str(company_number)
            cinfo[7] = stock_code
            cinfo[17] = industry
            cinfo[18] = f"行业{industry}"
            cinfo[21] = "0"
            cinfo[23] = "浙江省"
            cinfo[25] = "杭州市"
            cinfo[27] = "西湖区"
            cinfo_rows.append(cinfo)

            for year in years:
                time_index = year - years.start
                growth = (
                    8.0
                    + industry_number * 3.0
                    + time_index * 0.7
                    + firm_number * 0.4
                )
                finratio_rows.append(
                    {
                        "CompanyCode": str(company_number),
                        "A_Stkcd": stock_code,
                        "Enddt": f"{year}-12-31",
                        "Reporttype": "Q4",
                        "ROACut": "5.0",
                        "ROE": "6.0",
                        "DbAstRt": "40.0",
                        "IntanAssRt": "3.0",
                        "TotAstYTDGrRt": "7.0",
                        "NAPS": "2.5",
                        "MIncmPS": "3.5",
                        "OpeIncmGrRt": f"{growth:.6f}",
                        "InvtrTrRat": f"{2.0 + growth * 0.08 + firm_number * 0.03:.6f}",
                        "NOCFGrRt": f"{-5.0 + growth * 1.4 + time_index * 0.2:.6f}",
                        "OpeIncmCashCvr": f"{75.0 + growth * 0.5 - firm_number * 0.1:.6f}",
                    }
                )
            company_number += 1

    with (root / "RESSET_CINFO_1.csv").open(
        "w", encoding="gb18030", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(cinfo_header)
        writer.writerows(cinfo_rows)

    with (root / "RESSET_FINRATIO_1.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(_FINRATIO_COLUMNS))
        writer.writeheader()
        writer.writerows(finratio_rows)
    return root


def test_finratio_loader_converts_new_percent_fields_without_changing_old_fields(
    tmp_path: Path,
) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 5},
        years=range(2010, 2011),
    )
    report = LoadReport()
    frame = load_financial_ratios(
        data_dir / "RESSET_FINRATIO_1.csv",
        report,
    )
    row = frame.iloc[0]

    assert row["roa"] == pytest.approx(0.05)
    assert row["leverage"] == pytest.approx(0.40)
    assert row["net_assets_ps"] == pytest.approx(2.5)
    assert row["operating_revenue_growth"] == pytest.approx(0.08)
    assert row["operating_cash_flow_growth"] == pytest.approx(0.062)
    assert row["revenue_cash_content"] == pytest.approx(0.79)
    assert row["inventory_turnover"] == pytest.approx(2.64)


def test_cinfo_whitelist_still_stops_at_column_27() -> None:
    assert max(_CINFO_COLUMNS) == 27
    assert not set(_CINFO_COLUMNS) & (set(range(28, 40)) | set(range(53, 57)))


def test_leave_one_out_shock_and_fixed_minimum_are_applied(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 6, "D": 5, "E": 4},
        years=range(2010, 2011),
    )
    frame, report = build_finratio_panel(data_dir, year_range=(2010, 2010))
    output = capsys.readouterr().out

    assert len(frame) == 11
    assert report.small_group_rows_dropped == 4
    assert "finratio_leave_one_out_dropped_rows=4" in output
    first = frame.loc[frame["firm_id"].eq("000001")].iloc[0]
    expected = pd.Series([0.084, 0.088, 0.092, 0.096, 0.100]).mean()
    assert first["industry_demand_shock"] == pytest.approx(expected)
    assert frame["industry_year_valid_firms"].min() == 5


def test_threshold_change_updates_rows_and_profile_layers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 6, "D": 5, "E": 4},
        years=range(2010, 2011),
    )
    baseline = FinRatioConnector(data_dir=data_dir, year_range=(2010, 2010))
    baseline_profile = baseline.dataset_profile()

    monkeypatch.setattr(finratio_panel, "MIN_INDUSTRY_YEAR_FIRMS", 6)
    stricter = FinRatioConnector(data_dir=data_dir, year_range=(2010, 2010))
    stricter_profile = stricter.dataset_profile()

    assert baseline_profile.rows == 11
    assert stricter_profile.rows == 6
    assert baseline_profile.layer_counts[-1].rows == 11
    assert stricter_profile.layer_counts[-1].rows == 6


def test_dataset_profile_uses_legal_enums_and_declares_units_and_defects(
    tmp_path: Path,
) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 6, "D": 5},
        years=range(2010, 2013),
    )
    profile = FinRatioConnector(data_dir=data_dir, year_range=(2010, 2012)).dataset_profile()
    columns = {column.name: column for column in profile.columns}

    assert all(isinstance(column.role, ColumnRole) for column in profile.columns)
    assert all(
        isinstance(column.measurement, Measurement) for column in profile.columns
    )
    assert all(isinstance(column.variation, Variation) for column in profile.columns)
    assert columns["industry_demand_shock"].role is ColumnRole.TREATMENT
    assert columns["industry_demand_shock"].measurement is Measurement.INTENSITY
    assert columns["industry_demand_shock"].variation is Variation.CONTINUOUS
    assert columns["inventory_turnover"].measurement is Measurement.COUNT
    assert columns["inventory_turnover"].unit == "次"
    assert columns["operating_cash_flow_growth"].unit.startswith("比例")
    defects = "\n".join(defect.description for defect in profile.known_defects)
    assert "不是外生政策冲击" in defects
    assert "95.69%" in defects and "93.29%" in defects and "88.05%" in defects
    assert "分母接近零" in defects


def test_model_profile_material_contains_no_private_label_terms(tmp_path: Path) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 6},
        years=range(2010, 2012),
    )
    profile = FinRatioConnector(data_dir=data_dir, year_range=(2010, 2011)).dataset_profile()
    material = json.dumps(profile.as_dict(), ensure_ascii=False).casefold()
    assert all(term not in material for term in FORBIDDEN_MODEL_TERMS)


def test_task_family_builds_financial_question_without_discourse_terms(
    tmp_path: Path,
) -> None:
    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 8, "D": 8},
        years=range(1999, 2025),
    )
    connector = FinRatioConnector(data_dir=data_dir)
    generator = FinRatioTaskGenerator(FAMILY_PATH, connector, seed=42)
    bundle = generator.from_params(
        {
            "outcome": "inventory_turnover",
            "window": {"pre_years": 8, "post_years": 8},
        },
        track="real",
    )
    task_material = json.dumps(bundle.public.model_dump(mode="json"), ensure_ascii=False)

    assert bundle.public.family_id == "industry_demand_inventory_cashflow"
    assert bundle.public.data_scope.tables == ["firm_year_finratio"]
    assert "行业需求冲击" in bundle.public.question
    assert "存货周转率" in bundle.public.question
    assert all(term not in task_material for term in FORBIDDEN_TASK_TERMS)
    assert len(generator.data_slices[bundle.public.task_id]) > 0


def test_family_yaml_has_no_discourse_terms() -> None:
    family_text = FAMILY_PATH.read_text(encoding="utf-8")
    assert all(term not in family_text for term in FORBIDDEN_TASK_TERMS)


def test_scripted_runtime_archives_with_skill_before_proposal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scripts_path = PROJECT_ROOT / "scripts"
    monkeypatch.syspath_prepend(str(scripts_path))
    sys.modules.pop("run_task", None)
    import run_task

    data_dir = _write_resset_fixture(
        tmp_path / "data",
        industries={"C": 8, "D": 8, "E": 8},
        years=range(1999, 2025),
    )
    script_path = tmp_path / "finratio_scripted.yaml"
    script_path.write_text(
        """main:
  - {name: skill, arguments: {name: design-panel-fe-ols}}
  - {name: list_data, arguments: {}}
  - {name: query_panel, arguments: {variables: [industry_demand_shock, inventory_turnover, industry_year_valid_firms], year_range: [2003, 2019], filters: {}}}
  - {name: propose_claim, arguments: {hypothesis: "行业需求暴露与存货周转率同向变化", x: industry_demand_shock, y: inventory_turnover, expected_direction: positive, planned_design: panel_fe_ols, planned_diagnostics: [multiple_testing]}}
  - {name: register_spec, arguments: {estimator: feols, y: inventory_turnover, x: industry_demand_shock, controls: [], fe: [firm_id, year], cluster: industry_year, sample_filter: "year >= 2003 and year <= 2019"}}
  - {name: estimate, arguments: {spec_id: "$LAST_SPEC_ID"}}
  - {name: finalize_claim, arguments: {verdict_value: "null", level: NA, caveats: [{type: design_limit, note: "该暴露来自同行企业均值，不是外部冲击"}]}}
""",
        encoding="utf-8",
    )
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    private_root = tmp_path / "private"
    monkeypatch.setenv("SHIJIE_RESSET_DIR", str(data_dir))
    args = argparse.Namespace(
        task_type=None,
        flagship=False,
        params_json=json.dumps(
            {
                "outcome": "inventory_turnover",
                "window": {"pre_years": 8, "post_years": 8},
            }
        ),
        dry_run=False,
        seed=42,
        model="scripted",
        script=script_path,
        connector="finratio",
    )

    monkeypatch.setattr(run_task, "_arguments", lambda: args)
    monkeypatch.setattr(run_task, "private_store_root", lambda: private_root)
    monkeypatch.chdir(workdir)

    run_task.main()
    output = capsys.readouterr().out
    run_id = next(
        line.removeprefix("run_id=")
        for line in output.splitlines()
        if line.startswith("run_id=")
    )
    run_dir = workdir / "runs" / run_id
    run_meta = yaml.safe_load((run_dir / "run.yaml").read_text(encoding="utf-8"))
    ledger = Ledger(run_dir / "ledger.jsonl", run_meta)
    entries = list(ledger.tail(0))
    run_start = next(entry for entry in entries if entry.event is EventType.RUN_START)
    task_issued = next(entry for entry in entries if entry.event is EventType.TASK_ISSUED)
    skill_entry = next(entry for entry in entries if entry.event is EventType.SKILL)
    proposal = next(entry for entry in entries if entry.event is EventType.PROPOSE)
    skill = next(
        item
        for item in load_catalog(default_skills_root())[0]
        if item.name == "design-panel-fe-ols"
    )

    assert "ledger_chain_ok=true" in output
    assert ledger.verify_chain().ok
    assert TaskPublic.model_validate(task_issued.payload["task"]).issued_at <= run_start.ts
    assert skill_entry.seq < proposal.seq
    assert skill_entry.payload["sha256"] == skill.body_sha256
    assert any(entry.event is EventType.SPEC for entry in entries)
    assert any(entry.event is EventType.ESTIMATE for entry in entries)
    assert any(entry.event is EventType.FINALIZE for entry in entries)
    assert (run_dir / "data_manifest.json").is_file()
