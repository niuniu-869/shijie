"""RESSET 连接器测试。

纯逻辑部分（城市归一化、事件表构造、行自校验）不依赖授权数据，始终运行；
需要真实数据的集成用例在 `SHIJIE_RESSET_DIR` 未配置时跳过——数据受供应商
授权限制，不随仓库分发，干净环境下这些用例本就不该失败。
"""

from __future__ import annotations

import os
from pathlib import Path

import pandas as pd
import pytest

from shijie.connectors.profile import ColumnRole, Variation
from shijie.connectors.resset.connector import (
    PILOT_FIRST_YEAR_COLUMN,
    ResSetConnector,
    resolve_data_dir,
)
from shijie.connectors.resset.loader import LoadReport, _cinfo_reject_reason
from shijie.connectors.resset.zones import (
    batch_of,
    build_policy_events,
    excluded_zones,
    normalize_city,
)


PILOT_ZONES = (
    Path(__file__).resolve().parents[1]
    / "shijie"
    / "demo"
    / "static"
    / "data"
    / "pilot_zones.json"
)

requires_data = pytest.mark.skipif(
    not os.environ.get("SHIJIE_RESSET_DIR"),
    reason="需要授权的 RESSET 数据目录（SHIJIE_RESSET_DIR）",
)


class TestNormalizeCity:
    @pytest.mark.parametrize(
        ("city", "region", "expected"),
        [
            ("北京市辖区", "海淀区", "北京"),
            ("上海市辖区", "浦东新区", "上海"),
            ("天津市辖区", "滨海新区", "天津"),
            ("重庆市辖区", "渝北区", "重庆"),
            ("重庆市辖县", "巫山县", "重庆"),
            ("深圳市", "南山区", "深圳"),
            ("杭州市", "西湖区", "杭州"),
            ("哈尔滨市", "南岗区", "哈尔滨"),
        ],
    )
    def test_直辖市与普通市归一到同一套城市键(self, city, region, expected):
        assert normalize_city(city, region) == expected

    def test_德清作为唯一县域试验区按区县名识别(self):
        # RESSET 把德清的城市名记作「湖州市」，只能靠区县名认出来。
        assert normalize_city("湖州市", "德清县") == "德清"

    def test_非试验区的湖州不会被误判为德清(self):
        assert normalize_city("湖州市", "吴兴区") == "湖州"

    def test_空值返回空字符串而非报错(self):
        assert normalize_city("", None) == ""
        assert normalize_city(None, None) == ""


class TestPolicyEvents:
    def test_只保留批复年份可核实的城市(self):
        events = build_policy_events(PILOT_ZONES)
        assert len(events) == 14
        assert events["event_year"].between(2019, 2021).all()

    def test_年份不可核实的城市被排除且可列举(self):
        excluded = excluded_zones(PILOT_ZONES)
        assert set(excluded) == {"广州", "武汉", "苏州", "长沙"}
        events = build_policy_events(PILOT_ZONES)
        assert not set(excluded) & set(events["entity_id"])

    def test_事件表列与合成连接器输出一致(self):
        events = build_policy_events(PILOT_ZONES)
        assert list(events.columns) == [
            "entity_id",
            "event_type",
            "event_year",
            "batch",
            "meta",
        ]

    def test_批次标签按批复年份生成(self):
        assert batch_of(2019) == "batch_2019"
        events = build_policy_events(PILOT_ZONES)
        assert set(events["batch"]) == {"batch_2019", "batch_2020", "batch_2021"}

    def test_每条事件都带来源与可信度(self):
        events = build_policy_events(PILOT_ZONES)
        for meta in events["meta"]:
            assert meta["authority"] == "中华人民共和国科学技术部"
            assert meta["confidence"] in {"high", "medium", "unknown"}


class TestPilotFirstYear:
    def _connector_with_panel(self, tmp_path: Path) -> ResSetConnector:
        connector = ResSetConnector(
            data_dir=tmp_path,
            pilot_zones_path=PILOT_ZONES,
            cache_dir=tmp_path / "cache",
        )
        events = build_policy_events(PILOT_ZONES)
        cities = [*events["entity_id"].tolist(), *excluded_zones(PILOT_ZONES), "无锡"]
        panel = pd.DataFrame(
            {
                "firm_id": [f"{index:06d}" for index in range(len(cities))],
                "year": [2020] * len(cities),
                "city_id": cities,
            }
        )
        attached = connector._attach_pilot_first_year(panel)
        connector._tables["firm_year_panel"] = attached
        connector._tables["policy_events"] = events
        connector._load_report = LoadReport(
            panel_rows=len(attached), panel_firms=attached["firm_id"].nunique()
        )
        return connector

    def test_首次处理年逐城来自政策事件且未处理城市为零(self, tmp_path):
        connector = self._connector_with_panel(tmp_path)
        panel = connector._tables["firm_year_panel"]
        events = connector._tables["policy_events"]
        expected = events.set_index("entity_id")["event_year"].astype(int).to_dict()
        actual = panel.set_index("city_id")[PILOT_FIRST_YEAR_COLUMN].to_dict()

        assert {city: actual[city] for city in expected} == expected
        assert actual["无锡"] == 0
        assert all(actual[city] == 0 for city in excluded_zones(PILOT_ZONES))
        assert set(panel[PILOT_FIRST_YEAR_COLUMN].unique()) == {0, 2019, 2020, 2021}

    def test_profile_只标一列为交错事件且角色为处理(self, tmp_path):
        profile = self._connector_with_panel(tmp_path).dataset_profile()
        staggered = [
            column
            for column in profile.columns
            if column.variation is Variation.STAGGERED_EVENT
        ]

        assert len(staggered) == 1
        assert staggered[0].name == PILOT_FIRST_YEAR_COLUMN
        assert staggered[0].role is ColumnRole.TREATMENT

    def test_profile_在押注前披露队列边界(self, tmp_path):
        profile = self._connector_with_panel(tmp_path).dataset_profile()
        defects = "\n".join(defect.description for defect in profile.known_defects)

        assert "只有 14 个城市有可核实批复年份" in defects
        assert "另 4 个城市" in defects
        assert all(city in defects for city in excluded_zones(PILOT_ZONES))
        assert "交错 DiD 的统计功效很低" in defects
        assert "2019 / 2020 / 2021 三年" in defects
        assert "处理后期数很短" in defects
        assert "科技部公开批复" in defects
        assert "不是全国所有试验区的完备名单" in defects


class TestCinfoRowValidation:
    def _row(self, **overrides):
        row = [""] * 58
        row[2] = "3"
        row[7] = "000001"
        row[17] = "J"
        for index, value in overrides.items():
            row[int(index)] = value
        return row

    def test_合规行通过(self):
        assert _cinfo_reject_reason(self._row()) is None

    def test_列数不足被拒(self):
        assert _cinfo_reject_reason([""] * 40) == "row_too_short"

    def test_无A股代码被拒(self):
        assert _cinfo_reject_reason(self._row(**{"7": ""})) == "no_a_share_code"

    def test_股票代码格式错误被拒(self):
        assert _cinfo_reject_reason(self._row(**{"7": "60519"})) == "malformed_stock_code"

    def test_行业门类位置出现长文本判为列位移(self):
        # 这是 129 行宽度漂移里真正不可信的那一类，不能静默拼回。
        shifted = self._row(**{"17": "浙江省湖州市德清县武康街道..."})
        assert _cinfo_reject_reason(shifted) == "shifted_columns"


class TestDataDirResolution:
    def test_未配置目录时报错并说明原因(self, monkeypatch):
        monkeypatch.delenv("SHIJIE_RESSET_DIR", raising=False)
        with pytest.raises(FileNotFoundError, match="SHIJIE_RESSET_DIR"):
            resolve_data_dir(None)

    def test_目录不存在时报错(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="不存在"):
            resolve_data_dir(tmp_path / "nope")


@pytest.fixture(scope="module")
def connector():
    return ResSetConnector(pilot_zones_path=PILOT_ZONES)


@requires_data
class TestConnectorIntegration:
    def test_不声明文本能力(self, connector):
        assert "documents" not in connector.capabilities()

    def test_取文档时明确拒绝而非返回空(self, connector):
        # 静默返回空迭代器会让上层以为「这家公司没有年报」，必须显式报错。
        with pytest.raises(NotImplementedError, match="不提供文本证据"):
            next(
                connector.fetch_documents(
                    doc_type="annual_report", entity_ids=None, year_range=(2019, 2020)
                )
            )

    def test_企业年度面板可取且带查询指纹(self, connector):
        result = connector.fetch_panel(
            unit="firm_year",
            variables=["roa", "leverage"],
            year_range=(2015, 2022),
        )
        assert len(result.df) > 0
        assert list(result.df.columns)[:3] == ["firm_id", "year", "city_id"]
        assert result.manifest_entry.result_hash.startswith("sha256:")

    def test_首次处理年在真实面板与政策事件逐城一致(self, connector):
        panel = connector.fetch_panel(
            unit="firm_year",
            variables=[PILOT_FIRST_YEAR_COLUMN],
            year_range=connector.year_range,
        ).df
        events = connector.fetch_events(event_type="pilot_zone_ai")
        actual = (
            panel[["city_id", PILOT_FIRST_YEAR_COLUMN]]
            .drop_duplicates()
            .set_index("city_id")[PILOT_FIRST_YEAR_COLUMN]
        )
        expected = events.set_index("entity_id")["event_year"].astype(int)

        assert set(actual.loc[actual.gt(0)].unique()) == {2019, 2020, 2021}
        assert actual.loc[expected.index].to_dict() == expected.to_dict()
        assert int(actual.gt(0).sum()) == len(expected)
        assert actual.loc[~actual.index.isin(expected.index)].eq(0).all()

    def test_未知字段报错并列出可用字段(self, connector):
        with pytest.raises(KeyError, match="本连接器可用字段"):
            connector.fetch_panel(
                unit="firm_year", variables=["patent_cnt"], year_range=(2019, 2020)
            )

    def test_历史映射显式标记为非时点口径(self, connector):
        mapping = connector.link_table(kind="firm_city_history")
        assert not mapping["is_point_in_time"].any()

    def test_覆盖报告包含口径限制(self, connector):
        report = connector.coverage_report()
        assert report["treated_cities"] == 14
        assert report["panel_rows"] > 0
        assert any("无真值" in caveat for caveat in report["caveats"])
