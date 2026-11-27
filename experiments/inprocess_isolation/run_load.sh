#!/bin/bash
# run_load.sh — Locust A/B: isolation off vs on, 3 repeats each, 120 s, 4 users.
# Order is interleaved (0,1,0,1,0,1) so drift (thermal, background load) hits both settings.
set -u
cd "$(dirname "$0")"
PY=../t4-remanence/.venv/Scripts/python.exe
LOCUST=../t4-remanence/.venv/Scripts/locust.exe
export HF_HOME=D:/hf_cache HF_HUB_OFFLINE=1 PYTHONIOENCODING=utf-8
mkdir -p results/locust
for r in 1 2 3; do
  for iso in 0 1; do
    ISOLATION=$iso $PY -m uvicorn server:app --port 8000 --log-level warning &
    SRV=$!
    for i in $(seq 1 90); do curl -s -o /dev/null http://127.0.0.1:8000/stats && break; sleep 2; done
    # warm-up request
    curl -s -X POST http://127.0.0.1:8000/generate -H 'Content-Type: application/json' \
      -d '{"tenant":"warm","prompt":"hi","max_new_tokens":4}' > /dev/null
    $LOCUST -f locustfile.py --host http://127.0.0.1:8000 --headless -u 4 -r 4 -t 120s \
      --csv results/locust/iso${iso}_r${r} --only-summary > /dev/null 2>&1
    curl -s http://127.0.0.1:8000/stats > results/locust/iso${iso}_r${r}_stats.json
    echo "done iso=$iso r=$r $(cat results/locust/iso${iso}_r${r}_stats.json)"
    # Git Bash cannot signal the native Windows python process; stop it by port.
    WPID=$(netstat -ano | grep ":8000 .*LISTENING" | awk '{print $NF}' | head -1)
    [ -n "$WPID" ] && taskkill //F //PID $WPID > /dev/null 2>&1
    kill $SRV 2>/dev/null; sleep 5
  done
done
