#!/bin/bash
# 编排者专属：用真实 DeepSeek 在话语传导轨上串行跑一批任务。
#
# 为什么串行：LIVE 有成本、要看余额、失败要能定位到具体那一条。
# 并发只会让「哪条烧了钱哪条没跑完」变得说不清。
#
# 用法：bash engine/scripts/live_batch.sh [起始序号]
set -u

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO" || exit 1

# 模型端点必须在**主 shell**里生效。早先版本只在 balance() 里 source .env，
# 而 balance 是在命令替换的子 shell 里被调用的，变量传不出来——
# 六条任务全在 2 秒内报「缺少模型端点环境变量」，一分钱没花也一条没跑。
set -a
# shellcheck disable=SC1091
. "$REPO/.env"
set +a

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
# 设 SHIJIE_REAL_DATA_DIR 指向你自己的数据根目录。
export SHIJIE_MDA_DB=${SHIJIE_REAL_DATA_DIR}/mda/mda_fulltext_annual_2010_2025.sqlite3
export SHIJIE_GOV_REPORT_DIR=${SHIJIE_REAL_DATA_DIR}/gov_report
export SHIJIE_FIRM_PANEL_PARQUET=${SHIJIE_REAL_DATA_DIR}/cache/firm_year_panel_1a1c85385a393935.parquet

# 六条任务：三个概念族 × {话语层, 行为层}。
# 同一个自变量、同一套固定效应，只切换结果层——「说做落差」就落在这组对照里。
# Agent 必须在看到结果之前，为每一层各自预注册一个方向。
TASKS=(
'{"concept":"digital_economy","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"digital_economy","outcome_layer":"behavior","behavior_outcome":"asset_growth","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"green_transition","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"green_transition","outcome_layer":"behavior","behavior_outcome":"asset_growth","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"specialized_innovation","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"specialized_innovation","outcome_layer":"behavior","behavior_outcome":"roa","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"manufacturing","size_tercile":"all","ownership":"all"}}'
)

START=${1:-0}
OUT=${CARD_LOGS:-$REPO/runs/cards}/live
mkdir -p "$OUT"

balance() {
  curl -s "https://api.deepseek.com/user/balance" -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
    | grep -o '"total_balance":"[0-9.]*"' | head -1
}

echo "开跑前余额: $(balance)"
for i in "${!TASKS[@]}"; do
  [ "$i" -lt "$START" ] && continue
  echo "=== 任务 $i 开始 $(date '+%H:%M:%S') ==="
  timeout 3600 .venv/bin/python scripts/run_task.py \
    --params-json "${TASKS[$i]}" \
    --connector linked \
    --seed $((42 + i)) \
    --model deepseek \
    > "$OUT/task_$i.log" 2>&1
  code=$?
  echo "=== 任务 $i 退出码 $code $(date '+%H:%M:%S') ==="
  tail -5 "$OUT/task_$i.log"
  echo "余额: $(balance)"
done
echo "全部完成。产出在 runs/ 下，逐条看 $OUT/task_*.log"
