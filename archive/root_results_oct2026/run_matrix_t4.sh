#!/usr/bin/env bash
set -e
cd /home/ubuntu/t4-remanence
source .venv/bin/activate
export PYTHONIOENCODING=utf-8
export PYTORCH_NO_CUDA_MEMORY_CACHING=1
echo "=== Matrix start: $(date -u) ===" | tee results/raw/matrix_run.log
python3 run_matrix.py --n-trials 30 --backend auto --device 0 2>&1 | tee -a results/raw/matrix_run.log
echo "=== Matrix exit: $? at $(date -u) ===" | tee -a results/raw/matrix_run.log
