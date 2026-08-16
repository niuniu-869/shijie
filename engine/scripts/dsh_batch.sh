#!/bin/bash
# dsh 研究批次：逐条从队列取题，交给 dsh 自己跑完整条研究运行。
#
# 与 scripts/run_queue.py 的分工：run_queue.py 驱动 Python actor 轨
# （run_task.py）；本脚本驱动 dsh 轨（run_dsh_research.py），两条轨共用同一份
# 队列格式与同一套预注册状态机、账本、强制弃权。
#
# 并发既受 CPU 也受内存限制，而内存是紧的那一头：单条运行稳态约 780MB
# （服务 415 + node 266 + runner 98），本机 15.6GB 里长期有 5GB 被别的进程占着。
# 所以除了 MAX 这个上限，每次启动前还要等到可用内存过线，否则批次跑到一半
# 被 OOM killer 打断，留下的是撕裂的账本而不是失败记录。
#
# 用法：bash engine/scripts/dsh_batch.sh <队列文件> [起始行] [条数]
#   MAX=4 MIN_FREE_MB=1500 bash engine/scripts/dsh_batch.sh queue/dsh-batch-1.jsonl
set -u

QUEUE=${1:?用法: dsh_batch.sh <队列文件> [起始行] [条数]}
START=${2:-1}
N=${3:-0}
MAX=${MAX:-3}
MIN_FREE_MB=${MIN_FREE_MB:-1500}
RUN_TIMEOUT=${RUN_TIMEOUT:-2400}
SEED=${SEED:-42}

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$REPO" || exit 1

# 模型端点必须在主 shell 里生效：早先版本只在子 shell 里 source，
# 六条任务全在 2 秒内报「缺少模型端点环境变量」，一条也没跑。
set -a
# shellcheck disable=SC1091
. "$REPO/.env"
set +a

# 真实数据由使用者自备并只读挂载，不随本仓库分发（见 README「数据不开源」）。
# 设 SHIJIE_REAL_DATA_DIR 指向你自己的数据根目录。
export SHIJIE_FIRM_PANEL_PARQUET=${SHIJIE_FIRM_PANEL_PARQUET:-${SHIJIE_REAL_DATA_DIR}/cache/firm_year_panel_1a1c85385a393935.parquet}
export SHIJIE_MDA_DB=${SHIJIE_MDA_DB:-${SHIJIE_REAL_DATA_DIR}/mda/mda_fulltext_annual_2010_2025.sqlite3}
export SHIJIE_GOV_REPORT_DIR=${SHIJIE_GOV_REPORT_DIR:-${SHIJIE_REAL_DATA_DIR}/gov_report}
export SHIJIE_RESSET_DIR=${SHIJIE_RESSET_DIR:-${SHIJIE_REAL_DATA_DIR}/resset}

BATCH_ID=$(basename "$QUEUE" .jsonl)
OUT=docs/rounds/$BATCH_ID
mkdir -p "$OUT" "$OUT/logs"
LEDGER=$OUT/batch.jsonl

TOTAL=$(grep -vc '^[[:space:]]*$' "$QUEUE")
[ "$N" -eq 0 ] && N=$((TOTAL - START + 1))
echo "队列 $QUEUE 共 $TOTAL 条；本次跑第 $START 起 $N 条；并发上限 $MAX；内存下限 ${MIN_FREE_MB}MB"

available_mb() {
  awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo
}

running() {
  # 必须锚定 args 开头：每条运行有两个进程匹配 run_dsh_research.py
  # （`timeout 2400 .venv/bin/python ...` 和 `.venv/bin/python ...`），
  # pgrep -fc 会把并发数报成两倍，MAX=4 实际只跑 2 条。
  # grep -c 没命中时已经打印 0 但退出码是 1，再 `|| echo 0` 会打出两行 "0\n0"，
  # 外面的 [ ] 直接报 integer expression expected。用 || true 只吞退出码。
  ps -eo args | grep -c '^[^ ]*python engine/scripts/run_dsh_research\.py' || true
}

for i in $(seq "$START" $((START + N - 1))); do
  ROW=$(sed -n "${i}p" "$QUEUE")
  [ -z "$ROW" ] && continue

  while [ "$(running)" -ge "$MAX" ] || [ "$(available_mb)" -lt "$MIN_FREE_MB" ]; do
    sleep 20
  done

  TASK_KEY=$(printf '%s' "$ROW" | .venv/bin/python -c "import json,sys; print(json.loads(sys.stdin.read())['task_key'])")
  CONN=$(printf '%s' "$ROW" | .venv/bin/python -c "import json,sys; print(json.loads(sys.stdin.read())['connector'])")
  PARAMS=$(printf '%s' "$ROW" | .venv/bin/python -c "import json,sys; print(json.dumps(json.loads(sys.stdin.read())['generator_params'],ensure_ascii=False))")

  echo "[$i/$TOTAL] $TASK_KEY  $CONN  可用内存 $(available_mb)MB"
  (
    STARTED=$(date -u +%Y-%m-%dT%H:%M:%S.%6NZ)
    LOG=$OUT/logs/$TASK_KEY.log
    # --keep-session 是必须的，不是调试选项：DoD 8「工具面恰为 16 个」这条判据
    # 只能从会话日志的 request/header 取证，会话一删就没法逐条核验，
    # 只剩「批次启动前探过一次」这种一层之外的证据。
    timeout "$RUN_TIMEOUT" .venv/bin/python engine/scripts/run_dsh_research.py \
      --connector "$CONN" --params-json "$PARAMS" --seed "$SEED" --keep-session > "$LOG" 2>&1
    RC=$?
    FINISHED=$(date -u +%Y-%m-%dT%H:%M:%S.%6NZ)
    RUN_ID=$(awk '/^run_id/ {print $2; exit}' "$LOG")
    SESSION_DIR=$(awk '/^session_dir/ {print $2; exit}' "$LOG")
    # 批次账每行一条，追加写；并发下用 flock 保证整行不交错。
    printf '%s\n' "$(TASK_KEY=$TASK_KEY RC=$RC RUN_ID=${RUN_ID:-} SESSION_DIR=${SESSION_DIR:-} \
      STARTED=$STARTED FINISHED=$FINISHED LINE=$i \
      .venv/bin/python -c '
import json, os
run_id = os.environ["RUN_ID"] or None
rc = int(os.environ["RC"])
print(json.dumps({
    "task_key": os.environ["TASK_KEY"],
    "queue_line": int(os.environ["LINE"]),
    "run_id": run_id,
    "run_dir": f"runs/{run_id}" if run_id else None,
    "session_dir": os.environ["SESSION_DIR"] or None,
    "returncode": rc,
    "status": "success" if rc == 0 and run_id else "error",
    "started_at": os.environ["STARTED"],
    "finished_at": os.environ["FINISHED"],
    "track": "dsh",
}, ensure_ascii=False, sort_keys=True))
')" | flock "$LEDGER.lock" tee -a "$LEDGER" > /dev/null
  ) &
  sleep 8
done

wait
echo "DSH_BATCH_DONE $(grep -c . "$LEDGER" 2>/dev/null || echo 0) 条已记账"
