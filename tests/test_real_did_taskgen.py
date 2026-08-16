"""真实数据任务族的生成逻辑测试。

用 stub 连接器而不是授权数据：这些断言检查的是任务构造逻辑，不该依赖
1 GB 的供应商数据才能跑。真实数据上的端到端验证在
`test_resset_connector.py` 的集成用例里。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from scripts import run_task as run_task_module
from shijie.connectors.base import DataConnector, PanelResult, TableSchema
from shijie.connectors.resset.connector import PILOT_FIRST_YEAR_COLUMN
from shijie.core.schemas import DataManifest
from shijie.taskgen.real_did import RealDidTaskGenerator


FAMILY = {
    "family_id": "real_pilot_did",
    "title": "国家人工智能试验区设立后，辖区上市公司的 X 是否发生变化",
    "params": {
        "concept": {
            "type": "enum",
            "values": ["profitability", "leverage", "intangible", "growth"],
        },
        "policy_batch": {
            "type": "enum",
            "values": ["batch_2019", "batch_2020", "batch_2021", "all_batches"],
        },
        "window": {
            "type": "struct",
            "fields": {"pre_years": "int(2..5)", "post_years": "int(1..4)"},
        },
        "subgroup": {
            "type": "struct",
            "fields": {
                "industry_scope": "enum[manufacturing, tech_services, non_financial, all]",
                "size_tercile": "enum[small, mid, large, all]",
                "ownership": "enum[all]",
            },
        },
        "outcome_layer": {"type": "enum", "values": ["level", "change"]},
    },
}

# 两座试验区城市（2019/2021 批）+ 一座对照城市，年份刻意止于 2022，
# 用来撞出「请求窗口越出数据覆盖」的情形。
_CITIES = {"北京": 2019, "郑州": 2021, "无锡": None}
_YEARS = range(2015, 2023)


class StubConnector(DataConnector):
    name = "stub"
    version = "0.0.1"

    def __init__(self) -> None:
        rows = []
        for city_index, city in enumerate(_CITIES):
            for firm_index in range(6):
                firm_id = f"{city_index}{firm_index:05d}"
                for year in _YEARS:
                    rows.append(
                        {
                            "firm_id": firm_id,
                            "year": year,
                            "city_id": city,
                            "province": "测试省",
                            "industry": ["C", "I", "J"][firm_index % 3],
                            "industry_name": "测试行业",
                            "is_financial": firm_index % 3 == 2,
                            PILOT_FIRST_YEAR_COLUMN: _CITIES[city] or 0,
                            "roa": 0.05 + firm_index * 0.01 + year * 1e-4,
                            "roe": 0.08 + firm_index * 0.01,
                            "leverage": 0.4 + firm_index * 0.02,
                            "intangible_ratio": 0.03 + firm_index * 0.005,
                            "asset_growth": 0.1 + firm_index * 0.01,
                            "net_assets_ps": 3.0 + firm_index,
                            "revenue_ps": 1.0 + firm_index * 2.0,
                        }
                    )
        self.panel = pd.DataFrame.from_records(rows)
        self._tables = {"firm_year_panel": self.panel}

    def manifest(self) -> DataManifest:
        return DataManifest(
            connector=self.name,
            connector_version=self.version,
            snapshot_fingerprint=self.fingerprint(),
            queries=[],
        )

    def list_tables(self) -> list[str]:
        return ["firm_year_panel", "policy_events"]

    def table_schema(self, table: str) -> TableSchema:
        return TableSchema(
            table=table,
            columns=[
                {
                    "name": str(name),
                    "dtype": str(dtype),
                    "unit": None,
                    "missing_codes": [],
                    "description_zh": str(name),
                }
                for name, dtype in self._tables[table].dtypes.items()
            ],
        )

    def fetch_panel(
        self,
        *,
        unit: str,
        variables: list[str],
        year_range: tuple[int, int],
        filters: dict[str, Any] | None = None,
    ) -> PanelResult:
        source = self._tables["firm_year_panel"]
        selected = source.loc[source["year"].between(*year_range)]
        columns = list(dict.fromkeys(["firm_id", "year", "city_id", *variables]))
        return PanelResult(
            df=selected.loc[:, columns].reset_index(drop=True),
            manifest_entry={"method": "fetch_panel"},
        )

    def fetch_events(
        self, *, event_type: str, year_range: tuple[int, int] | None = None
    ) -> pd.DataFrame:
        records = [
            {
                "entity_id": city,
                "event_type": event_type,
                "event_year": year,
                "batch": f"batch_{year}",
                "meta": {},
            }
            for city, year in _CITIES.items()
            if year is not None
        ]
        return pd.DataFrame.from_records(records)

    def fetch_documents(self, **kwargs: Any) -> Iterator[Any]:
        raise NotImplementedError

    def link_table(self, *, kind: str) -> pd.DataFrame:
        return self.panel[["firm_id", "city_id"]].drop_duplicates()

    def fingerprint(self) -> str:
        return f"sha256:{hashlib.sha256(b'stub').hexdigest()}"


@pytest.fixture
def generator():
    return RealDidTaskGenerator(FAMILY, StubConnector(), seed=7)


def _params(**overrides):
    params = {
        "concept": "profitability",
        "policy_batch": "all_batches",
        "window": {"pre_years": 3, "post_years": 3},
        "subgroup": {
            "industry_scope": "all",
            "size_tercile": "all",
            "ownership": "all",
        },
        "outcome_layer": "level",
    }
    params.update(overrides)
    return params


class TestYearRangeHonesty:
    def test_声明年份等于面板实际覆盖年份(self, generator):
        # 这是不可规避的判据：只要 data_scope 声称了面板里没有的年份，
        # 任务就在描述不存在的数据。
        for batch in ("batch_2019", "batch_2021", "all_batches"):
            for layer in ("level", "change"):
                bundle = generator.from_params(
                    _params(policy_batch=batch, outcome_layer=layer), track="real"
                )
                panel = generator.data_slices[bundle.public.task_id]
                assert tuple(bundle.public.data_scope.year_range) == (
                    int(panel["year"].min()),
                    int(panel["year"].max()),
                ), f"{batch}/{layer} 声明年份与面板不符"

    def test_窗口越出数据覆盖时收敛到实际年份(self, generator):
        # 2021 批 + 4 年后窗 = 2025，而 stub 面板止于 2022。
        bundle = generator.from_params(
            _params(policy_batch="batch_2021", window={"pre_years": 2, "post_years": 4}),
            track="real",
        )
        assert bundle.public.data_scope.year_range[1] == 2022

    def test_差分口径吃掉首年后年份随之收窄(self, generator):
        level = generator.from_params(_params(outcome_layer="level"), track="real")
        change = generator.from_params(_params(outcome_layer="change"), track="real")
        assert change.public.data_scope.year_range[0] > level.public.data_scope.year_range[0]


class TestTreatedAssignment:
    def test_只有试验区城市在批复年之后才是处理后观测(self, generator):
        bundle = generator.from_params(_params(), track="real")
        panel = generator.data_slices[bundle.public.task_id]
        treated = panel.loc[panel["treated_post"].eq(1.0)]
        assert set(treated["city_id"]) <= {"北京", "郑州"}
        for city, event_year in (("北京", 2019), ("郑州", 2021)):
            city_rows = treated.loc[treated["city_id"].eq(city)]
            assert city_rows["year"].ge(event_year).all()

    def test_对照城市永不进入处理组(self, generator):
        bundle = generator.from_params(_params(), track="real")
        panel = generator.data_slices[bundle.public.task_id]
        control = panel.loc[panel["city_id"].eq("无锡")]
        assert control["treated_post"].eq(0.0).all()
        assert control[PILOT_FIRST_YEAR_COLUMN].eq(0).all()

    def test_首次处理年在任务面板中逐城恒定(self, generator):
        bundle = generator.from_params(_params(), track="real")
        panel = generator.data_slices[bundle.public.task_id]

        assert panel.loc[panel["city_id"].eq("北京"), PILOT_FIRST_YEAR_COLUMN].eq(
            2019
        ).all()
        assert panel.loc[panel["city_id"].eq("郑州"), PILOT_FIRST_YEAR_COLUMN].eq(
            2021
        ).all()
        assert panel.loc[panel["city_id"].eq("无锡"), PILOT_FIRST_YEAR_COLUMN].eq(
            0
        ).all()

    def test_限定批次只激活该批次城市(self, generator):
        bundle = generator.from_params(
            _params(policy_batch="batch_2019"), track="real"
        )
        panel = generator.data_slices[bundle.public.task_id]
        treated = panel.loc[panel["treated_post"].eq(1.0)]
        assert set(treated["city_id"]) == {"北京"}
        assert panel.loc[panel["city_id"].eq("北京"), PILOT_FIRST_YEAR_COLUMN].eq(
            2019
        ).all()
        assert panel.loc[panel["city_id"].eq("郑州"), PILOT_FIRST_YEAR_COLUMN].eq(
            0
        ).all()


def test_scripted_run_用任务队列列执行交错估计(monkeypatch, tmp_path):
    script_path = tmp_path / "real_staggered.json"
    script_path.write_text(
        json.dumps(
            {
                "main": [
                    {
                        "name": "propose_claim",
                        "arguments": {
                            "hypothesis": "试验区分批设立后企业盈利能力发生变化",
                            "x": "treated_post",
                            "y": "roa",
                            "expected_direction": "no_change",
                            "planned_design": "staggered_did",
                        },
                    },
                    {
                        "name": "register_spec",
                        "arguments": {
                            "estimator": "callaway_santanna",
                            "y": "roa",
                            "x": "treated_post",
                            "controls": [],
                            "fe": ["firm_id", "year"],
                            "cluster": "firm_id",
                            "cohort": PILOT_FIRST_YEAR_COLUMN,
                        },
                    },
                    {"name": "estimate", "arguments": {"spec_id": "$LAST_SPEC_ID"}},
                    {
                        "name": "finalize_claim",
                        "arguments": {
                            "verdict_value": "null",
                            "level": "NA",
                            "caveats": [],
                        },
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    def build_environment(connector_name: str, seed: int):
        assert connector_name == "resset"
        connector = StubConnector()
        return connector, RealDidTaskGenerator(FAMILY, connector, seed=seed)

    monkeypatch.setattr(run_task_module, "_build_environment", build_environment)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("SHIJIE_PRIVATE_STORE_ROOT", str(tmp_path / "private_store"))
    args = SimpleNamespace(
        task_type=None,
        flagship=False,
        params_json=json.dumps(_params()),
        seed=303,
        model="scripted",
        script=script_path,
        connector="resset",
    )

    run_dir, _, _, _ = run_task_module.run_task(args)
    entries = [
        json.loads(line)
        for line in (run_dir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    spec_entry = next(entry for entry in entries if entry["event"] == "SPEC")
    estimate_entry = next(
        entry
        for entry in entries
        if entry["event"] == "ESTIMATE"
        and entry["payload"].get("status") == "completed"
    )

    assert spec_entry["payload"]["spec"]["cohort"] == PILOT_FIRST_YEAR_COLUMN
    assert spec_entry["payload"]["spec"]["estimator"] == "callaway_santanna"
    assert estimate_entry["payload"]["result"]["method"].startswith(
        "callaway_santanna_"
    )


class TestSubgroupSlicing:
    def test_制造业口径只留门类C(self, generator):
        bundle = generator.from_params(
            _params(subgroup={"industry_scope": "manufacturing",
                              "size_tercile": "all", "ownership": "all"}),
            track="real",
        )
        panel = generator.data_slices[bundle.public.task_id]
        assert set(panel["industry"]) == {"C"}

    def test_非金融口径同时排除门类J与金融标记(self, generator):
        bundle = generator.from_params(
            _params(subgroup={"industry_scope": "non_financial",
                              "size_tercile": "all", "ownership": "all"}),
            track="real",
        )
        panel = generator.data_slices[bundle.public.task_id]
        assert "J" not in set(panel["industry"])

    def test_规模三分位互不重叠且并集为全样本(self, generator):
        sizes = {}
        for tercile in ("small", "mid", "large"):
            bundle = generator.from_params(
                _params(subgroup={"industry_scope": "all",
                                  "size_tercile": tercile, "ownership": "all"}),
                track="real",
            )
            panel = generator.data_slices[bundle.public.task_id]
            sizes[tercile] = set(zip(panel["firm_id"], panel["year"], strict=True))
        assert not sizes["small"] & sizes["mid"]
        assert not sizes["mid"] & sizes["large"]

        full = generator.from_params(_params(), track="real")
        full_keys = set(
            zip(
                generator.data_slices[full.public.task_id]["firm_id"],
                generator.data_slices[full.public.task_id]["year"],
                strict=True,
            )
        )
        assert sizes["small"] | sizes["mid"] | sizes["large"] == full_keys


class TestRealTrackOnly:
    def test_真实任务不带真值标签(self, generator):
        bundle = generator.from_params(_params(), track="real")
        assert bundle.private.truth is None
        assert bundle.private.track.value == "real"

    def test_所有制维度只接受all(self, generator):
        with pytest.raises(ValueError, match="ownership"):
            generator.from_params(
                _params(subgroup={"industry_scope": "all",
                                  "size_tercile": "all", "ownership": "soe"}),
                track="real",
            )

    def test_问题措辞点明试验区与结果变量(self, generator):
        bundle = generator.from_params(
            _params(concept="intangible", outcome_layer="change"), track="real"
        )
        question = bundle.public.question
        assert "国家人工智能试验区" in question
        assert "无形资产比率" in question
        assert "较上年变化" in question
