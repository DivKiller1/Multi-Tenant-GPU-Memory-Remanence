#!/usr/bin/env bash
# k8s/run_k8s_matrix.sh — Kubernetes experiment matrix orchestrator (Step 5)
#
# Prerequisites (see RUNBOOK.md for full setup):
#   - k3s installed and running
#   - NVIDIA device plugin with time-slicing applied (4 replicas)
#   - Experiment code at /opt/remanence/experiments/t4-remanence
#   - kubectl configured to point to the local cluster
#
# Usage:
#   bash k8s/run_k8s_matrix.sh [--n-trials 30] [--delay-s 0]
#
# Trial record sharing between victim and probe:
#   We use a HostPath volume pointing to a host-side temp directory.
#   The victim writes the nonce to it; the probe reads it.

set -euo pipefail

N_TRIALS="${1:-30}"
DELAY_S="${2:-0}"
SHARED_DIR="/tmp/remanence_k8s_trials"
RESULTS_DIR="$(cd "$(dirname "$0")/.." && pwd)/results/raw"
mkdir -p "$SHARED_DIR" "$RESULTS_DIR"

TIMESTAMP=$(date -u '+%Y%m%dT%H%M%SZ')
OUT_FILE="$RESULTS_DIR/k8s_matrix_${TIMESTAMP}.jsonl"

echo "========================================================"
echo " GPU VRAM Remanence — Kubernetes Stage"
echo " n_trials=$N_TRIALS delay_s=$DELAY_S"
echo " Results: $OUT_FILE"
echo "========================================================"

for TRIAL_ID in $(seq 1 "$N_TRIALS"); do
    echo ""
    echo "--- Trial $TRIAL_ID / $N_TRIALS ---"
    TRIAL_DIR="$SHARED_DIR/trial_${TRIAL_ID}"
    mkdir -p "$TRIAL_DIR"

    # Pre-write trial record
    cat > "$TRIAL_DIR/trial_record.json" <<EOF
{"trial_id": $TRIAL_ID, "config_name": "k8s_baseline", "source": "k8s"}
EOF

    VICTIM_EXIT_TS=""
    PROBE_ALLOC_TS=""

    # --------------------------------------------------------
    # Case A: Sequential (victim deleted, then probe scheduled)
    # --------------------------------------------------------
    echo "[K8S] Applying victim pod..."
    # Patch YAML with current trial values on-the-fly
    kubectl apply -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: remanence-victim-t${TRIAL_ID}
  labels:
    app: remanence-experiment
    role: victim
    trial: "${TRIAL_ID}"
spec:
  restartPolicy: Never
  containers:
    - name: victim
      image: python:3.11-slim
      command: ["/bin/bash", "-c"]
      args:
        - |
          pip install cupy-cuda12x 2>/dev/null || pip install torch 2>/dev/null || true
          cd /experiment
          python victim.py \\
            --trial-record /shared/trial_record.json \\
            --size-bytes 1073741824 \\
            --backend auto \\
            --exit-mode clean \\
            --alloc-style single \\
            --trial-id ${TRIAL_ID} \\
            --device 0
      env:
        - name: PYTORCH_NO_CUDA_MEMORY_CACHING
          value: "1"
      resources:
        limits:
          nvidia.com/gpu: "1"
      volumeMounts:
        - name: experiment-code
          mountPath: /experiment
        - name: shared-trial
          mountPath: /shared
  volumes:
    - name: experiment-code
      hostPath:
        path: /opt/remanence/experiments/t4-remanence
    - name: shared-trial
      hostPath:
        path: ${TRIAL_DIR}
YAML

    # Wait for victim to complete
    echo "[K8S] Waiting for victim pod to complete..."
    kubectl wait --for=condition=ready pod/remanence-victim-t${TRIAL_ID} --timeout=60s 2>/dev/null || true
    kubectl wait --for=jsonpath='{.status.phase}'=Succeeded \
        pod/remanence-victim-t${TRIAL_ID} --timeout=300s

    VICTIM_EXIT_TS=$(date +%s%N)
    echo "[K8S] Victim completed at: $VICTIM_EXIT_TS"

    # Delete victim pod
    kubectl delete pod remanence-victim-t${TRIAL_ID} --grace-period=0 --force 2>/dev/null || true
    echo "[K8S] Victim pod deleted."

    # Apply configured delay
    if [ "$DELAY_S" -gt 0 ]; then
        echo "[K8S] Waiting ${DELAY_S}s..."
        sleep "$DELAY_S"
    fi

    # Apply probe pod
    echo "[K8S] Applying probe pod..."
    PROBE_ALLOC_TS=$(date +%s%N)
    kubectl apply -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: remanence-probe-t${TRIAL_ID}
  labels:
    app: remanence-experiment
    role: probe
    trial: "${TRIAL_ID}"
spec:
  restartPolicy: Never
  containers:
    - name: probe
      image: python:3.11-slim
      command: ["/bin/bash", "-c"]
      args:
        - |
          pip install cupy-cuda12x 2>/dev/null || pip install torch 2>/dev/null || true
          cd /experiment
          python probe.py \\
            --trial-record /shared/trial_record.json \\
            --size-bytes 1073741824 \\
            --backend auto \\
            --probe-mode all_free \\
            --trial-id ${TRIAL_ID} \\
            --device 0
      env:
        - name: PYTORCH_NO_CUDA_MEMORY_CACHING
          value: "1"
      resources:
        limits:
          nvidia.com/gpu: "1"
      volumeMounts:
        - name: experiment-code
          mountPath: /experiment
        - name: shared-trial
          mountPath: /shared
  volumes:
    - name: experiment-code
      hostPath:
        path: /opt/remanence/experiments/t4-remanence
    - name: shared-trial
      hostPath:
        path: ${TRIAL_DIR}
YAML

    echo "[K8S] Waiting for probe pod to complete..."
    kubectl wait --for=jsonpath='{.status.phase}'=Succeeded \
        pod/remanence-probe-t${TRIAL_ID} --timeout=600s

    echo "[K8S] Probe completed."

    # Collect results from trial record
    RESULT=$(cat "$TRIAL_DIR/trial_record.json" 2>/dev/null || echo '{}')
    RESULT_WITH_META=$(echo "$RESULT" | python3 -c "
import json, sys
r = json.load(sys.stdin)
r['k8s_victim_exit_ts_ns'] = '$VICTIM_EXIT_TS'
r['k8s_probe_alloc_ts_ns'] = '$PROBE_ALLOC_TS'
r['k8s_experiment_type'] = 'k8s_sequential'
r['delay_configured_s'] = $DELAY_S
print(json.dumps(r))
")
    echo "$RESULT_WITH_META" >> "$OUT_FILE"
    echo "[K8S] Trial $TRIAL_ID result written."

    # Cleanup probe pod
    kubectl delete pod remanence-probe-t${TRIAL_ID} --grace-period=0 --force 2>/dev/null || true

done

# --------------------------------------------------------
# Case B: Concurrent (victim alive while probe runs)
# --------------------------------------------------------
echo ""
echo "========================================================"
echo " Concurrent case: victim alive while probe scans"
echo "========================================================"

for TRIAL_ID in $(seq $((N_TRIALS + 1)) $((N_TRIALS + 10))); do
    echo "--- Concurrent Trial $TRIAL_ID ---"
    TRIAL_DIR="$SHARED_DIR/trial_${TRIAL_ID}"
    mkdir -p "$TRIAL_DIR"
    cat > "$TRIAL_DIR/trial_record.json" <<EOF
{"trial_id": $TRIAL_ID, "config_name": "k8s_concurrent", "source": "k8s"}
EOF

    # Apply victim (with no_destroy exit to keep it running)
    kubectl apply -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: remanence-victim-c${TRIAL_ID}
spec:
  restartPolicy: Never
  containers:
    - name: victim
      image: python:3.11-slim
      command: ["/bin/bash", "-c"]
      args:
        - |
          pip install cupy-cuda12x 2>/dev/null || pip install torch 2>/dev/null || true
          cd /experiment && python victim.py \\
            --trial-record /shared/trial_record.json \\
            --size-bytes 1073741824 --backend auto \\
            --exit-mode no_destroy --alloc-style single \\
            --trial-id ${TRIAL_ID} --device 0 && sleep 3600
      env:
        - name: PYTORCH_NO_CUDA_MEMORY_CACHING
          value: "1"
      resources:
        limits:
          nvidia.com/gpu: "1"
      volumeMounts:
        - name: experiment-code
          mountPath: /experiment
        - name: shared-trial
          mountPath: /shared
  volumes:
    - name: experiment-code
      hostPath:
        path: /opt/remanence/experiments/t4-remanence
    - name: shared-trial
      hostPath:
        path: ${TRIAL_DIR}
YAML

    sleep 5  # let victim write pattern

    # Apply probe WHILE victim is alive
    kubectl apply -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: remanence-probe-c${TRIAL_ID}
spec:
  restartPolicy: Never
  containers:
    - name: probe
      image: python:3.11-slim
      command: ["/bin/bash", "-c"]
      args:
        - |
          pip install cupy-cuda12x 2>/dev/null || pip install torch 2>/dev/null || true
          cd /experiment && python probe.py \\
            --trial-record /shared/trial_record.json \\
            --size-bytes 1073741824 --backend auto \\
            --probe-mode all_free --trial-id ${TRIAL_ID} --device 0
      env:
        - name: PYTORCH_NO_CUDA_MEMORY_CACHING
          value: "1"
      resources:
        limits:
          nvidia.com/gpu: "1"
      volumeMounts:
        - name: experiment-code
          mountPath: /experiment
        - name: shared-trial
          mountPath: /shared
  volumes:
    - name: experiment-code
      hostPath:
        path: /opt/remanence/experiments/t4-remanence
    - name: shared-trial
      hostPath:
        path: ${TRIAL_DIR}
YAML

    kubectl wait --for=jsonpath='{.status.phase}'=Succeeded \
        pod/remanence-probe-c${TRIAL_ID} --timeout=600s 2>/dev/null || true

    kubectl delete pod remanence-victim-c${TRIAL_ID} --grace-period=0 --force 2>/dev/null || true
    kubectl delete pod remanence-probe-c${TRIAL_ID} --grace-period=0 --force 2>/dev/null || true

    RESULT=$(cat "$TRIAL_DIR/trial_record.json" 2>/dev/null || echo '{}')
    echo "$RESULT" | python3 -c "
import json, sys
r = json.load(sys.stdin)
r['k8s_experiment_type'] = 'k8s_concurrent'
print(json.dumps(r))
" >> "$OUT_FILE"
    echo "[K8S] Concurrent trial $TRIAL_ID written."
done

echo ""
echo "========================================================"
echo " Kubernetes stage complete. Results: $OUT_FILE"
echo " Run: python analyze.py to generate report."
echo "========================================================"
