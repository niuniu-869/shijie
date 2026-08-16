# X1 泛化任务：行业需求冲击与企业营运结果

## 题目与口径

任务族 `industry_demand_inventory_cashflow` 研究：以同行业同年其他企业的
营业收入增长率均值构造行业需求冲击，并考察存货周转率、经营活动现金流量
净额增长率和营业收入现金含量。

对企业 `i`、行业 `s`、年份 `t`：

```text
industry_demand_shock[i,s,t]
  = mean(operating_revenue_growth[j,s,t] for j != i)
```

行业年度内营业收入增长率非空企业数少于 5 时，该行业年度的所有企业行均被
丢弃。门槛是 `shijie.connectors.finratio.panel.MIN_INDUSTRY_YEAR_FIRMS` 的固定
常数，不进入连接器或任务参数。面板构建时打印
`finratio_leave_one_out_dropped_rows=<行数>`。

## 数据输出

连接器 `FinRatioConnector` 公开 `firm_year_finratio`：

- `industry_demand_shock`：处理变量，连续强度；原始百分数已除以 100。
- `inventory_turnover`：结果变量，单位为次。
- `operating_cash_flow_growth`：结果变量，原始百分数已除以 100。
- `revenue_cash_content`：结果变量，原始百分数已除以 100。
- `industry_year`：处理赋值层对应的聚类标识。
- `industry_year_valid_firms`：行业年度有效企业数，供门槛审计。

Profile 的规模、时期、实体数和逐层行数均从当前连接器面板与构建报告现算。
其中明确披露：留一法暴露并非外生政策冲击；三个结果的非空率和起始年份不一；
增长率在上期分母接近零时可能出现极端值；行业代码不是逐年时点口径。

## 主规格

```yaml
estimator: feols
y: <三个结果变量之一>
x: industry_demand_shock
controls: []
fe: [firm_id, year]
cluster: industry_year
```

任务问题不预写因果结论。连接器只把暴露的构造、量纲和已知缺陷交给运行时
profile，任务生成器负责选择结果与样本年份范围。

## 已完成验证

`tests/test_finratio_connector.py` 覆盖：新字段量纲、原 11 列的既有换算、CINFO
隐私白名单边界、留一法公式、固定五家门槛、门槛变化后的 profile 行数、枚举
合法性、任务文本禁词，以及加载 `design-panel-fe-ols` 后的 scripted 正常归档。

scripted 集成测试通过运行时 hook 接入 `scripts/run_task.py`，验证了 `SKILL` 早于
`PROPOSE`、skill 正文哈希一致、`SPEC` / `ESTIMATE` / `FINALIZE` 齐全和账本链
有效。生产 CLI 的静态分派仍需编排者在本卡可写范围之外接线，见下节。

## 需要编排者接线

当前 `scripts/run_task.py` 仍把连接器枚举、真实连接器校验、环境构建、结果列
解析、问题上下文和大面板行限额写死为既有三条路径。接线时应：

1. 将 `finratio` 加入 `--connector` 和真实数据连接器校验。
2. 在 `_build_environment` 调用
   `shijie.taskgen.finratio.build_finratio_task_environment`。
3. 在 `_task_outcome` 对本族返回 `task.params["outcome"]`。
4. 为本族提供财务研究问题上下文，避免沿用现有政策语言问题。
5. 允许 `--params-json --model scripted --connector finratio`。
6. 将 DataAPI 的 `max_rows` 提升到本任务实际切片行数。
7. 若需 dry-run，按本族的 `outcome` / `window` 参数回显，不读取不存在的字段。

这些修改涉及本卡明确禁止写入的 `scripts/run_task.py`，本实现没有越界修改。
