# 复现说明

## 环境与公开路径

项目要求 Python 3.11 及以上。以下命令从仓库根目录执行；公开 scripted 路径不发起外部模型请求。

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
make mock-data      # 合成面板不入库，按固定 seed 生成；跳过会报「mock 数据目录缺少文件」
make tasks
make run
make scoreboard
```

`make run` 后可验证链式账本并逐位重算估计量：

```bash
RUN_ID="$(basename "$(ls -dt runs/run_* | head -n 1)")"
make replay RUN_ID="$RUN_ID"
```

## Seed 与指纹

- 默认 `SEED=42`。同一代码、配置、数据指纹和 seed 会再生相同的公开任务 ID、任务参数、DGP 数据切片及队列顺序；运行目录名含 UTC 时间，因此不同执行的 `run_id` 不相同。
- `run.yaml` 记录 seed、`config_fingerprint`、`connector_fingerprint`、模型 ID、提示词版本和运行臂。`data/mock_v1/fingerprint.json` 是 mock 数据文件指纹清单。
- scripted 模型输入固定，适合确定性复现。商业模型即使 seed 与任务相同，也可能因供应商模型更新和采样产生不同动作。
- `make replay` 先核验账本哈希链，再按记录规格重算 `beta`、`se` 与 `p`，要求 float64 位级一致；当前重执行入口面向单任务 truth 运行。
- **已知偶发**：哈希链校验每次都过，但重执行这一步在本机连跑十次会有一到两次在 `beta` 最后一位差 1（`se` 相对差约 1e-11），报 `re_execute_mismatch`。固定 BLAS 线程数没能消掉，判断是多线程浮点归约顺序不确定所致；引擎侧尚未追查。**碰到就重跑**——同一条 run 重跑通常即通过。我们不声称每次都到位级，也不用重试掩盖这件事。

可覆盖公开入口参数：

```bash
SEED=7 N=10 make tasks
SEED=7 make run
```

## 模型端点

当前商业模型矩阵为 Actor=`deepseek-chat`、Guard=`kimi-k3`，两者来自不同厂商。配置入口是 `configs/models.yaml`；密钥和 base URL 只从该文件指定的环境变量读取，不写入仓库。

要换成任意 OpenAI 兼容端点，修改 `actor` 或 `guard` 段的 `provider`、`model`、`base_url_env`、`api_key_env`，再在进程环境中设置对应变量。Actor 端点必须支持 Chat Completions 的 `tools`/function calling；Guard 端点必须能返回可解析的 JSON 数组。也可以沿用现有变量名，把 `DEEPSEEK_BASE_URL`、`DEEPSEEK_API_KEY`、`KIMI_BASE_URL`、`KIMI_API_KEY` 指向替代端点。端点、模型或模型版本变化会破坏模型动作的严格复现，应保留新旧 `run.yaml` 并分别报告。

## 真实数据轨

真实上市公司数据受供应商授权限制，不随仓库分发。**没有授权副本时跳过本节**：
全仓测试会自动跳过需要数据的 6 个集成用例，其余用例照常通过，合成轨完全不受影响。

有授权副本时，把 `RESSET_CINFO_1.csv`、`RESSET_FINRATIO_1.csv` 及配套字典
`CINFO.txt`、`FINRATIO.txt` 放进同一目录，指向它并跑：

```bash
export SHIJIE_RESSET_DIR=/path/to/resset
python scripts/run_task.py --connector resset --seed 42 --dry-run --params-json '{
  "concept": "profitability", "policy_batch": "all_batches",
  "window": {"pre_years": 3, "post_years": 3},
  "subgroup": {"industry_scope": "non_financial", "size_tercile": "all", "ownership": "all"},
  "outcome_layer": "level"}'
```

`--dry-run` 只构建任务与数据切片、不调用 LLM。去掉 `--dry-run` 并加
`--model deepseek` 即跑完整 LIVE run。`--connector resset` **不接受 `--task-type`**：
真实数据没有真值标签，出真值任务只会得到假标签。

连接器缓存写在数据目录的同级 `cache/`，不落进仓库工作树。核对数据覆盖与口径限制：

```bash
python -c "
from shijie.connectors.resset import ResSetConnector
import json
c = ResSetConnector(pilot_zones_path='shijie/demo/static/data/pilot_zones.json')
print(json.dumps(c.coverage_report(), ensure_ascii=False, indent=2))"
```

## Gate 复跑

Gate 0，契约与全仓测试：

```bash
. .venv/bin/activate
python -m pytest -q
```

Gate 1，测试与 200 任务 DGP 校准：

```bash
python -m pytest -q
python scripts/calibrate_dgp.py --panel data/mock_v1 --n-tasks 200 --seed 7
```

Gate 2a，scripted 垂直切片：

```bash
python scripts/run_task.py --task-type truth_positive --seed 1 --model scripted --script tests/fixtures/scripts/truth_positive_happy.yaml
python scripts/run_task.py --task-type truth_zero --seed 2 --model scripted --script tests/fixtures/scripts/truth_zero_happy.yaml
```

Gate 2b，商业 Actor 实跑。执行前必须设置 `DEEPSEEK_BASE_URL` 与 `DEEPSEEK_API_KEY`；该步骤会产生 API 费用：

```bash
python scripts/run_task.py --task-type truth_positive --seed 1 --model deepseek
python scripts/run_task.py --task-type truth_zero --seed 2 --model deepseek
```

Gate 3，全仓边界检查、主臂 20 任务与四个对照臂各 10 任务。含 `deepseek` 的三条命令需要商业端点并产生费用：

```bash
python -m pytest -q
lint-imports
python scripts/run_batch.py --arm shijie --n 20 --seed 3 --model deepseek
python scripts/run_batch.py --arm shijie_feedback_off --n 10 --seed 3 --model deepseek
python scripts/run_batch.py --arm baseline_kw_fe --n 10 --seed 3 --model scripted
python scripts/run_batch.py --arm baseline_oneshot_llm --n 10 --seed 3 --model deepseek
python scripts/run_batch.py --arm baseline_pipeline --n 10 --seed 3 --model scripted
make scoreboard
```

Gate 4，离线 demo。**注（2026-08-04）**：前端呈现层已第二次整体移除、待推倒重做，`make demo`（默认端口 30030）当前只提供 `/api/*` 与 `static/{data,fixtures}` 静态服务，**没有页面**；浏览器页面旅程（随机出题、行动流、结论与轨道揭示）待前端重建后重新验证。后端离线可用性（API/SSE/回放 fixtures）不受影响：

```bash
env -u DEEPSEEK_API_KEY -u KIMI_API_KEY make demo
```

Gate 5，公开入口闭环；`make demo` 启动成功后按 `Ctrl-C` 停止：

```bash
make tasks
make run
make scoreboard
RUN_ID="$(basename "$(ls -dt runs/run_* | head -n 1)")"
make replay RUN_ID="$RUN_ID"
make demo
```

Gate 4 的浏览器旅程、Gate 5 的总纲验收清单仍包含人工观察项，命令成功不能替代页面与证据指针核对。
