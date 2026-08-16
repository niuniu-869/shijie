#!/bin/bash
# 一轮的评审阶段：把三张评审卡从模板实例化并并发派出（只读沙箱）。
#
# 用法：
#   SCRATCH=/path/to/scratchpad bash engine/scripts/orchestration/revnow.sh <轮次号> <run目录...> [--dry-run]
#   SCRATCH=/path/to/scratchpad bash engine/scripts/orchestration/revnow.sh \
#     --batch docs/rounds/<batch_id> --sample 3 --seed 20260812 [--dry-run]
#
# 模板默认从 engine/review/ 读取；SCRATCH 里有同名文件时优先使用，便于临时改写。
set -u

usage() {
  cat <<'EOF'
用法：
  revnow.sh <轮次号> <run目录...> [--dry-run]
  revnow.sh --batch <批次目录> --sample <数量> --seed <整数> [--dry-run]
EOF
}

S=${SCRATCH:?请设置 SCRATCH}
REPO=${SHIJIE_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)}
LOGS=${CARD_LOGS:-$REPO/runs/cards/v3}
DRY_RUN=0
BATCH=""
SAMPLE=""
SEED=""
ROUND=""
RUNS=()
POSITIONAL=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --batch)
      [ "$#" -ge 2 ] || { usage >&2; exit 2; }
      BATCH=$2
      shift 2
      ;;
    --sample)
      [ "$#" -ge 2 ] || { usage >&2; exit 2; }
      SAMPLE=$2
      shift 2
      ;;
    --seed)
      [ "$#" -ge 2 ] || { usage >&2; exit 2; }
      SEED=$2
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    --*)
      echo "未知参数: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      POSITIONAL+=("$1")
      shift
      ;;
  esac
done

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
# 设 SHIJIE_REAL_DATA_DIR 指向你自己的数据根目录。
export SHIJIE_MDA_DB=${SHIJIE_MDA_DB:-${SHIJIE_REAL_DATA_DIR}/mda/mda_fulltext_annual_2010_2025.sqlite3}
export SHIJIE_GOV_REPORT_DIR=${SHIJIE_GOV_REPORT_DIR:-${SHIJIE_REAL_DATA_DIR}/gov_report}
export SHIJIE_RESSET_DIR=${SHIJIE_RESSET_DIR:-${SHIJIE_REAL_DATA_DIR}/resset}
export SHIJIE_FIRM_PANEL_PARQUET=${SHIJIE_FIRM_PANEL_PARQUET:-${SHIJIE_REAL_DATA_DIR}/cache/firm_year_panel_1a1c85385a393935.parquet}

mkdir -p "$S/logs" "$S/prompts"
if [ "$DRY_RUN" -eq 0 ]; then
  mkdir -p "$LOGS"
fi
cd "$REPO" || exit 1

if [ -n "$BATCH" ]; then
  [ "${#POSITIONAL[@]}" -eq 0 ] || {
    echo "--batch 用法不能再传轮次号或 run 目录" >&2
    exit 2
  }
  [[ "$SAMPLE" =~ ^[1-9][0-9]*$ ]] || {
    echo "--sample 必须是正整数" >&2
    exit 2
  }
  [[ "$SEED" =~ ^-?[0-9]+$ ]] || {
    echo "--seed 必须是整数" >&2
    exit 2
  }

  BATCH=${BATCH%/}
  BATCH_ID=${BATCH##*/}
  ROUND=$BATCH_ID
  BATCH_JSONL="$BATCH/batch.jsonl"
  SAMPLE_FILE="$S/sample_$BATCH_ID.txt"
  [ -f "$BATCH_JSONL" ] || {
    echo "找不到批次账本: $BATCH_JSONL" >&2
    exit 1
  }

  "$REPO/.venv/bin/python" - "$BATCH_JSONL" "$SAMPLE" "$SEED" "$SAMPLE_FILE" <<'PY'
import json
import random
import sys
from pathlib import Path

batch_jsonl = Path(sys.argv[1])
sample_size = int(sys.argv[2])
seed = int(sys.argv[3])
sample_file = Path(sys.argv[4])

candidates = set()
for line_number, line in enumerate(batch_jsonl.read_text(encoding="utf-8").splitlines(), 1):
    if not line.strip():
        continue
    try:
        row = json.loads(line)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{batch_jsonl}:{line_number}: JSON 无效: {exc}") from exc
    if row.get("status") != "success" or not row.get("run_dir"):
        continue
    run_dir = Path(row["run_dir"])
    ledger = run_dir / "ledger.jsonl"
    if not ledger.is_file():
        continue
    archived = False
    for ledger_line in ledger.read_text(encoding="utf-8").splitlines():
        if not ledger_line.strip():
            continue
        try:
            entry = json.loads(ledger_line)
        except json.JSONDecodeError:
            continue
        if entry.get("event") == "ARCHIVE":
            # 强制弃权的 run 不进抽检池：它没有完成的估计，claim 里只有
            # forced_archive 这一条 caveat，识别维度的评审员无从判起。
            # 若允许它们入池，「抽检 3 条无 A 层」就能靠抽到三条没有任何主张的
            # run 来满足——判据会被绕过。
            claim = entry.get("payload", {}).get("claim", {})
            caveats = claim.get("result", {}).get("caveats", [])
            if any(c.get("type") == "forced_archive" for c in caveats):
                break
            archived = True
            break
    if archived:
        candidates.add(str(run_dir))

ordered = sorted(candidates)
if sample_size > len(ordered):
    raise SystemExit(
        f"可抽候选只有 {len(ordered)} 条，少于请求的 {sample_size} 条"
    )
selected = sorted(random.Random(seed).sample(ordered, sample_size))
lines = [
    f"seed={seed}",
    f"candidates={len(ordered)}",
    f"selected={len(selected)}",
    *[f"- {run_dir}" for run_dir in selected],
]
sample_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
  # 抽样失败（候选不足）必须炸掉，不许继续。零候选时若照常拼三张评审卡、
  # run 列表却是空的，评审员会如实报「没发现 A 层」，于是批次「抽检通过」——
  # 第三道闸被完整绕过。
  [ -s "$SAMPLE_FILE" ] || { echo "抽样失败：$SAMPLE_FILE 未生成或为空" >&2; exit 3; }
  mapfile -t RUNS < <(sed -n 's/^- //p' "$SAMPLE_FILE")
  [ "${#RUNS[@]}" -gt 0 ] || { echo "抽样得到 0 条可评审 run，拒绝派发评审" >&2; exit 3; }
  echo "SAMPLED batch=$BATCH_ID seed=$SEED candidates=$(sed -n 's/^candidates=//p' "$SAMPLE_FILE") selected=${#RUNS[@]}"
  printf 'SAMPLED_RUN %s\n' "${RUNS[@]}"
  echo "SAMPLE_EVIDENCE $SAMPLE_FILE"
else
  [ -z "$SAMPLE" ] && [ -z "$SEED" ] || {
    echo "--sample 与 --seed 只能和 --batch 一起使用" >&2
    exit 2
  }
  [ "${#POSITIONAL[@]}" -ge 1 ] || { usage >&2; exit 2; }
  ROUND=${POSITIONAL[0]}
  if [ "${#POSITIONAL[@]}" -gt 1 ]; then
    RUNS=("${POSITIONAL[@]:1}")
  fi
fi

template_path() {
  local name=$1
  if [ -f "$S/$name" ]; then
    printf '%s\n' "$S/$name"
  else
    printf '%s\n' "$REPO/engine/review/$name"
  fi
}

COMMON=$(template_path "_REVCOMMON.md")
[ -f "$COMMON" ] || { echo "找不到评审公共模板: $COMMON" >&2; exit 1; }

RUNLIST=""
for run_dir in "${RUNS[@]}"; do
  RUNLIST="$RUNLIST- \`$run_dir\`"$'\n'
done

for n in 1 2 3; do
  card="R${ROUND}REV$n"
  template=$(template_path "card_REV$n.tmpl.md")
  [ -f "$template" ] || { echo "找不到评审模板: $template" >&2; exit 1; }
  P="$S/prompts/card_$card.prompt.md"
  {
    cat "$COMMON"
    echo
    sed -e "s/__ROUND__/$ROUND/g" -e "/__RUNS__/{r /dev/stdin
d}" "$template" <<< "$RUNLIST"
  } > "$P"

  if [ "$DRY_RUN" -eq 1 ]; then
    echo "DRY_RUN $card prompt=$P"
    continue
  fi
  [ -f "$LOGS/card_$card.log" ] && { echo "SKIP card_$card"; continue; }
  nohup codex exec --skip-git-repo-check -s read-only \
    -c 'sandbox_permissions=["disk-full-read-access"]' \
    -o "$S/logs/card_$card.last.md" - < "$P" \
    > "$LOGS/card_$card.log" 2>&1 &
  echo "DISPATCHED $card pid=$!"
  sleep 5
done

if [ "$DRY_RUN" -eq 1 ]; then
  echo "REVIEW_DRY_RUN round=$ROUND prompts=3"
else
  echo "REVIEW_DISPATCHED round=$ROUND"
fi
