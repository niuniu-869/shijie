#!/bin/bash
# 自动补位派工：始终保持 MAX 张 codex 卡在跑，一空位就派下一张。
#
# 用法：
#   SCRATCH=/path/to/scratchpad MAX=4 bash engine/scripts/orchestration/dispatch.sh
#
# SCRATCH 目录约定：
#   $SCRATCH/_COMMON.md        所有卡共用的硬约束，会拼到每张卡前面
#   $SCRATCH/_SKILLFMT.md      只有 fmt 类卡才拼的 SKILL 格式说明
#   $SCRATCH/card_<名>.md      卡正文
#   $SCRATCH/queue.txt         每行「<卡名> <rw|ro> <fmt|nofmt>」，顺序即优先级
#   $SCRATCH/logs/             卡的最终报告 card_<名>.last.md 落这里
#   $SCRATCH/prompts/          实际喂给 codex 的完整提示词，留证用
#
# 为什么按卡名去重计数：每张卡有 node 壳 + musl 二进制两个进程，直接数进程
# 会永远判定满载。上一轮踩过。
set -u

S=${SCRATCH:?请设置 SCRATCH 指向本次会话的 scratchpad 目录}
REPO=${SHIJIE_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}
LOGS=${CARD_LOGS:-$REPO/runs/cards/v3}
# 上一轮实测：load 1.2、8GB 空闲时 5 张并发无压力。方案里写的 3 是更早的保守值。
MAX=${MAX:-4}

mkdir -p "$LOGS" "$S/logs" "$S/prompts"

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
# 设 SHIJIE_REAL_DATA_DIR 指向你自己的数据根目录。
export SHIJIE_MDA_DB=${SHIJIE_MDA_DB:-${SHIJIE_REAL_DATA_DIR}/mda/mda_fulltext_annual_2010_2025.sqlite3}
export SHIJIE_GOV_REPORT_DIR=${SHIJIE_GOV_REPORT_DIR:-${SHIJIE_REAL_DATA_DIR}/gov_report}
export SHIJIE_RESSET_DIR=${SHIJIE_RESSET_DIR:-${SHIJIE_REAL_DATA_DIR}/resset}
export SHIJIE_FIRM_PANEL_PARQUET=${SHIJIE_FIRM_PANEL_PARQUET:-${SHIJIE_REAL_DATA_DIR}/cache/firm_year_panel_1a1c85385a393935.parquet}

running() {
  pgrep -af 'codex exec --skip-git-repo-check' \
    | grep -o 'card_[A-Za-z0-9_]*\.last\.md' | sort -u | wc -l
}

cd "$REPO" || exit 1

while read -r card mode fmt; do
  [ -z "${card:-}" ] && continue
  case "$card" in \#*) continue ;; esac
  if [ -f "$LOGS/card_$card.log" ]; then
    echo "SKIP card_$card 已派过"
    continue
  fi
  while [ "$(running)" -ge "$MAX" ]; do sleep 20; done

  P="$S/prompts/card_$card.prompt.md"
  {
    cat "$S/_COMMON.md"
    echo
    [ "$fmt" = "fmt" ] && { cat "$S/_SKILLFMT.md"; echo; }
    cat "$S/card_$card.md"
  } > "$P"

  sb=workspace-write
  [ "$mode" = "ro" ] && sb=read-only

  nohup codex exec --skip-git-repo-check -s "$sb" \
    -c 'sandbox_permissions=["disk-full-read-access"]' \
    -o "$S/logs/card_$card.last.md" - < "$P" \
    > "$LOGS/card_$card.log" 2>&1 &
  echo "DISPATCHED card_$card pid=$! sandbox=$sb"
  sleep 8
done < "$S/queue.txt"
echo "QUEUE_DRAINED"
