SHELL := /bin/bash
.ONESHELL:
.SHELLFLAGS := -eu -o pipefail -c

PYTHON ?= .venv/bin/python
SEED ?= 42
N ?= 20
HOST ?= 127.0.0.1
PORT ?= 30030

define SCOREBOARD_SCRIPT
from pathlib import Path
import yaml

paths = sorted(Path("runs").glob("*/scorecard.yaml"))
if not paths:
    raise SystemExit("runs/ 下没有 scorecard.yaml")

print("| run_id | arm | tasks (real/truth) | score | pass | FDR | abstain P/R | trap | compliance |")
print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
for path in paths:
    card = yaml.safe_load(path.read_text(encoding="utf-8"))
    counts = card["n_tasks"]
    truth = card["truth_track"]
    abstention = truth["abstention"]
    real = card["real_track"]
    print(
        f"| {card['run_id']} | {card['arm']} | "
        f"{counts['real'] + counts['truth']} ({counts['real']}/{counts['truth']}) | "
        f"{card['score_total']:.2f} | {truth['pass_rate']:.2f} | "
        f"{truth['false_discovery_rate']:.2f} | "
        f"{abstention['precision']:.2f}/{abstention['recall']:.2f} | "
        f"{truth['trap_detection_rate']:.2f} | {real['mean_compliance']:.2f} |"
    )
endef
export SCOREBOARD_SCRIPT

.PHONY: test tasks run scoreboard replay demo site site-data site-qa

test:
	@baseline_file="tests/BASELINE_COUNT"
	if [[ ! -r "$$baseline_file" ]]; then
	    echo "测试失败：缺少收集数基线文件 $$baseline_file。" >&2
	    exit 2
	fi
	baseline="$$(< "$$baseline_file")"
	if [[ ! "$$baseline" =~ ^[0-9]+$$ ]]; then
	    echo "测试失败：$$baseline_file 必须只包含非负整数。" >&2
	    exit 2
	fi
	collect_output="$$(mktemp)"
	trap 'rm -f "$$collect_output"' EXIT
	if $(PYTHON) -m pytest -q --collect-only >"$$collect_output" 2>&1; then
	    collect_status=0
	else
	    collect_status=$$?
	fi
	if [[ "$$collect_status" -eq 5 ]]; then
	    cat "$$collect_output"
	    echo "测试失败：pytest 未收集到任何测试（退出码 5）。" >&2
	    exit 5
	fi
	if [[ "$$collect_status" -ne 0 ]]; then
	    cat "$$collect_output"
	    echo "测试收集失败：pytest 退出码 $$collect_status。" >&2
	    exit "$$collect_status"
	fi
	collected="$$(sed -nE 's/^([0-9]+) tests? collected.*$$/\1/p' "$$collect_output" | tail -n 1)"
	if [[ -z "$$collected" ]]; then
	    cat "$$collect_output"
	    echo "测试失败：无法从 pytest 收集输出中读取测试数。" >&2
	    exit 2
	fi
	if (( collected < baseline )); then
	    echo "收集数 $$collected < 基线 $$baseline，是否误删测试？" >&2
	    exit 1
	fi
	if $(PYTHON) -m pytest -q; then
	    exit 0
	else
	    test_status=$$?
	fi
	if [[ "$$test_status" -eq 5 ]]; then
	    echo "测试失败：pytest 未收集到任何测试（退出码 5）。" >&2
	fi
	exit "$$test_status"

# 合成面板由固定 seed 生成，不入库（仓库只存 data/mock_v1/fingerprint.json 作基线）。
# clone 后先跑这一条，否则 tasks/run 会以「mock 数据目录缺少文件」退出。
mock-data:
	@$(PYTHON) -m shijie.connectors.mock.panelgen --seed "$(SEED)" --out data/mock_v1

tasks:
	@$(PYTHON) scripts/run_batch.py --tasks-only --n "$(N)" --seed "$(SEED)"

run:
	@$(PYTHON) scripts/run_task.py \
		--task-type truth_positive \
		--seed "$(SEED)" \
		--model scripted \
		--script tests/fixtures/scripts/truth_positive_happy.yaml

scoreboard:
	@$(PYTHON) -c "$$SCOREBOARD_SCRIPT"

replay:
	@if [[ -z "$(RUN_ID)" ]]; then
	    echo "用法: make replay RUN_ID=<runs/ 下的 run id>" >&2
	    exit 2
	fi
	@$(PYTHON) scripts/replay.py \
		--run "$(RUN_ID)" \
		--verify-chain \
		--re-execute

demo:
	@exec $(PYTHON) -m uvicorn shijie.demo.server:app --host "$(HOST)" --port "$(PORT)"

# 站点页面全量构建（build 层，顺序不可换：build_home.py:419 断言 build_runs 的主展 dist 页面已存在）；
# 前提是 analysis 层产物已生成（先跑 make site-data），build_holdings 需 $SHIJIE_REAL_DATA_DIR 挂载，
# build_repro 构建期会 subprocess 真跑 replay，约一分钟。
site:
	@$(PYTHON) site/build_runs.py
	@$(PYTHON) site/build_home.py
	@$(PYTHON) site/build_bench.py
	@$(PYTHON) site/build_holdings.py
	@$(PYTHON) site/build_repro.py

# 站点数据全量生成（analysis 层）：registry → ledger → ledger --all → bench → words → map，
# 其中 make_map 依赖 make_words 先跑，make_words / make_map 需 $SHIJIE_REAL_DATA_DIR 挂载。
# make_ledger 要跑**两次**：不带参数那次出主展单份 data/ledger_data.json，
# build_home / build_repro / qa.py 三个消费者读的是它；--all 那次出全库 106 份
# data/ledger/<登记号>.json，运行页面读的是那一批。少跑前一次不会报错，
# 只会让主展那份悄悄留在上一轮的状态。
# make_data 不进本目标：其 robustness / palette / action_panel 三键无生成脚本，重跑会毁掉落库版；
# timing_lags 也不进：产物无消费者。
site-data:
	@$(PYTHON) site/analysis/make_registry.py
	@$(PYTHON) site/analysis/make_ledger.py
	@$(PYTHON) site/analysis/make_ledger.py --all
	@$(PYTHON) site/analysis/make_bench.py
	@$(PYTHON) site/analysis/make_words.py
	@$(PYTHON) site/analysis/make_map.py

# 站点 QA：必须用系统 python3 跑（playwright 装在系统 python 上，.venv 里没有），不走 $(PYTHON)。
site-qa:
	@python3 site/qa.py
