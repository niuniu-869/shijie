#!/bin/bash
# 编排者专属：一轮长跑的出稿阶段——5 条并发真实运行。
#
# 与 live_batch.sh（串行）的分工：live_batch 用来单条定位问题，round_batch 用来
# 跑一整轮。并发 5 是用户给定的上限；瓶颈在 API 不在本机。
#
# 任务集与种子**每一轮完全相同**——这样三轮之间的差异只能来自 skill 的变化，
# 而不是任务或随机种子的变化。这是「第三轮 A 层严格少于第一轮」这条停机条件
# 能成立的前提。
#
# 用法：bash engine/scripts/round_batch.sh <轮次号>
set -u

ROUND=${1:?用法: round_batch.sh <轮次号>}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO" || exit 1

# 模型端点必须在主 shell 里生效（早先版本只在子 shell 里 source，六条任务全在
# 2 秒内报「缺少模型端点环境变量」，一分钱没花也一条没跑）。
set -a
# shellcheck disable=SC1091
. "$REPO/.env"
set +a

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
# 设 SHIJIE_REAL_DATA_DIR 指向你自己的数据根目录。
export SHIJIE_MDA_DB=${SHIJIE_REAL_DATA_DIR}/mda/mda_fulltext_annual_2010_2025.sqlite3
export SHIJIE_GOV_REPORT_DIR=${SHIJIE_REAL_DATA_DIR}/gov_report
export SHIJIE_FIRM_PANEL_PARQUET=${SHIJIE_REAL_DATA_DIR}/cache/firm_year_panel_1a1c85385a393935.parquet

# 五条任务：三个概念族 × {话语层, 行为层} 里挑五个，覆盖「说」与「做」两层。
TASKS=(
'{"concept":"digital_economy","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"digital_economy","outcome_layer":"behavior","behavior_outcome":"asset_growth","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"green_transition","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"specialized_innovation","outcome_layer":"discourse","behavior_outcome":"none","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"non_financial","size_tercile":"all","ownership":"all"}}'
'{"concept":"specialized_innovation","outcome_layer":"behavior","behavior_outcome":"roa","gov_measure":"intensity_per_10k","window":{"pre_years":4,"post_years":4},"subgroup":{"industry_scope":"manufacturing","size_tercile":"all","ownership":"all"}}'
)
SEEDS=(42 43 44 45 46)

OUT=${CARD_LOGS:-$REPO/runs/cards/v2}/round_$ROUND
mkdir -p "$OUT"

balance() {
  curl -s "https://api.deepseek.com/user/balance" -H "Authorization: Bearer $DEEPSEEK_API_KEY" \
    | grep -o '"total_balance":"[0-9.]*"' | head -1
}

BEFORE=$(ls -1 runs/ 2>/dev/null | sort)
echo "轮次 $ROUND 开跑 $(date '+%H:%M:%S')  余额: $(balance)"

for i in "${!TASKS[@]}"; do
  timeout 2400 .venv/bin/python scripts/run_task.py \
    --params-json "${TASKS[$i]}" \
    --connector linked \
    --seed "${SEEDS[$i]}" \
    --model deepseek \
    > "$OUT/task_$i.log" 2>&1 &
  echo "  起 task_$i seed=${SEEDS[$i]} pid=$!"
done
wait

echo "轮次 $ROUND 跑完 $(date '+%H:%M:%S')  余额: $(balance)"
AFTER=$(ls -1 runs/ 2>/dev/null | sort)
echo "本轮新增运行："
comm -13 <(echo "$BEFORE") <(echo "$AFTER")
for i in "${!TASKS[@]}"; do
  echo "--- task_$i 末 3 行 ---"
  tail -3 "$OUT/task_$i.log"
done
