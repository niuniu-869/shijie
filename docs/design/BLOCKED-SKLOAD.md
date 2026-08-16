# BLOCKED: SKLOAD

## 阻塞结论

当前卡片的文件写入边界与完成判据互相冲突，无法在不违反硬约束的前提下完成。

## 已取证的冲突

1. `tests/test_scripted_client.py:27` 冻结断言 `len(TOOL_SCHEMAS) == 11`，且
   `EXPECTED_TOOL_NAMES` 不含 `skill`。本卡要求把 `skill` 新增到
   `TOOL_SCHEMAS` 并放在 `list_data` 之前，因此合法实现后工具数必为 12，
   该测试必然新增失败。

2. `tests/test_schemas.py:199-214` 将 `LedgerEntry.model_json_schema()` 与
   `tests/fixtures/schema_snapshots/LedgerEntry.json` 逐字节比较。现有快照的
   `EventType` 枚举不含 `SKILL`。本卡要求在 `EventType` 中新增
   `SKILL = "SKILL"`，因此合法实现后该快照测试必然新增失败。

3. 本卡的“可写”清单只允许新建 `tests/test_actor_skills.py`，不允许修改
   `tests/test_scripted_client.py` 或
   `tests/fixtures/schema_snapshots/LedgerEntry.json`；同时完成判据要求全量
   pytest 除既有 3 条 `tests/test_export_feed.py` 外不得有任何新增失败。

通过伪造 `TOOL_SCHEMAS` 的长度/迭代行为或故意从 JSON Schema 隐藏新枚举
虽然可能绕过旧测试，但会破坏真实工具面或账本契约，不是可接受实现。

## 需要的决定

请在以下两种方式中明确一种：

- 把 `tests/test_scripted_client.py` 与
  `tests/fixtures/schema_snapshots/LedgerEntry.json` 加入本卡可写清单，允许做
  与新契约对应的最小机械更新；或
- 由编排者先更新这两处冻结资产，再重新执行本卡。

在获得上述决定前，未修改任何生产代码、`engine/skills/`、
`shijie/adjudicate/` 或 `<DATA_MOUNT>`。
