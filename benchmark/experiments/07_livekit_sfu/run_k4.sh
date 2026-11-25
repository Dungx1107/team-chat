#!/bin/bash
# K4: luồng điều khiển cuộc gọi nhóm (backend + reconciler), môi trường đo docker-compose.bench.yml.
#
#   bash benchmark/experiments/07_livekit_sfu/run_k4.sh
#   STEPS="10 40" LATENCY_MS=0 bash .../run_k4.sh
#
# Mỗi mức X cuộc gọi x 4 người: xóa cuộc gọi cũ -> dựng lại backend và LiveKit -> chạy
# call_storm.py trong container dùng chung mạng với container LiveKit (để địa chỉ ICE
# 127.0.0.1 mà LiveKit quảng bá dùng được), gọi backend qua host.docker.internal.
set -u
cd "$(dirname "$0")/../../.."
export MSYS_NO_PATHCONV=1
COMPOSE="docker compose -f docker-compose.bench.yml --profile livekit"
R="$PWD/benchmark/experiments/07_livekit_sfu/results"
STEPS="${STEPS:-10 20 40 80}"
LATENCY_MS="${LATENCY_MS:-90}"
WORKERS="${WORKERS:-4}"
SUFFIX="${NAME_SUFFIX:-}"
mkdir -p "$R"

# Khóa LiveKit riêng cho môi trường đo (không lấy từ .env)
export LIVEKIT_API_KEY=bench-key
export LIVEKIT_API_SECRET=bench-secret-bench-secret-bench-secret-0001
export BENCH_LIVEKIT_URL=ws://127.0.0.1:7880
export BENCH_WORKERS=$WORKERS

docker build -q -t teamchat-k4-bot - >/dev/null <<'EOF'
FROM python:3.12-slim
RUN pip install --no-cache-dir livekit==1.3.0 aiohttp==3.14.5 "psycopg[binary]==3.3.9"
EOF

$COMPOSE up -d --build db redis livekit backend >/dev/null 2>&1
for i in $(seq 1 60); do curl -sf localhost:8001/health >/dev/null && break; sleep 2; done
# Token của seed chỉ sống 7 ngày: seed lại nếu cũ hơn 6 ngày (hoặc RESEED=1)
if [ "${RESEED:-0}" = "1" ] || [ -z "$(find benchmark/shared/data/tokens.csv -mtime -6 2>/dev/null)" ]; then
  sh benchmark/shared/db_latency.sh 0 >/dev/null
  $COMPOSE run --rm backend python /benchmark/shared/seed_data.py 2>&1 | grep XONG
fi
LK=$($COMPOSE ps -q livekit)

for X in $STEPS; do
  name="K4_calls${X}x4_w${WORKERS}_lat${LATENCY_MS}${SUFFIX}"
  echo "===== $name ($(date +%H:%M:%S)) ====="
  sh benchmark/shared/db_latency.sh 0 >/dev/null
  $COMPOSE stop -t 5 backend >/dev/null 2>&1
  docker exec teamchat_bench_db psql -U postgres -d teamchat_bench -qtAc \
    "TRUNCATE call_participants, calls RESTART IDENTITY CASCADE" >/dev/null
  $COMPOSE restart livekit >/dev/null 2>&1
  $COMPOSE up -d --force-recreate backend >/dev/null 2>&1
  for i in $(seq 1 60); do curl -sf localhost:8001/health >/dev/null && break; sleep 2; done
  curl -sf localhost:8001/api/calls/config >/dev/null 2>&1   # chỉ để làm nóng
  sh benchmark/shared/db_latency.sh "$LATENCY_MS" >/dev/null
  start=$(date -u +%Y-%m-%dT%H:%M:%SZ)

  ( while true; do
      docker stats --no-stream --format "{{.Name}},{{.CPUPerc}},{{.MemUsage}}" \
        teamchat_bench_backend teamchat_bench_db "$LK" | sed "s/^/$(date +%H:%M:%S),/"
      sleep 5
    done ) > "$R/${name}_resources.csv" 2>&1 &
  sp=$!

  docker run --rm --network "container:$LK" -v "$PWD/benchmark:/benchmark" teamchat-k4-bot \
    python /benchmark/experiments/07_livekit_sfu/call_storm.py --calls "$X" \
      --note "K4, $WORKERS worker, DB tre ${LATENCY_MS} ms, LiveKit tu host, khong webhook" \
      --out "/benchmark/experiments/07_livekit_sfu/results/${name}.json" 2>&1 | tee "$R/${name}_console.txt"

  kill "$sp" 2>/dev/null; wait "$sp" 2>/dev/null
  $COMPOSE logs backend --since "$start" --timestamps 2>&1 | gzip -9 > "$R/${name}_backend.log.gz"
done

sh benchmark/shared/db_latency.sh 0 >/dev/null
echo "XONG TOAN BO ($(date +%H:%M:%S))"
