# RUNBOOK — GPU VRAM Remanence Experiment (T4)

Complete, step-by-step commands to set up an AWS g4dn.xlarge and run every stage.

> [!IMPORTANT]
> **Do NOT start the AWS instance without confirming with the researcher first.**
> **Do NOT hardcode AWS credentials anywhere in the repo.**
> **Remember to STOP (not just pause) the instance when done to avoid charges.**

---

## 0. AWS Prerequisites

### 0.1 Launch g4dn.xlarge

```bash
# From your local machine:
aws ec2 run-instances \
  --image-id ami-0c02fb55956c7d316 \   # Ubuntu 22.04 LTS (us-east-1; verify before use)
  --instance-type g4dn.xlarge \
  --key-name YOUR_KEY_PAIR_NAME \
  --security-group-ids sg-XXXXXXXX \
  --subnet-id subnet-XXXXXXXX \
  --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":100}}]' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=remanence-t4}]'
```

**Verify the instance ID in the output and record it.**

```bash
# Check that the T4 is recognized:
aws ec2 describe-instances --instance-ids i-XXXXXXXXXXXX \
  --query 'Reservations[].Instances[].{State:State.Name,Type:InstanceType,GPU:GpuInfo}'
```

### 0.2 SSH in

```bash
ssh -i ~/.ssh/YOUR_KEY.pem ubuntu@<PUBLIC_IP>
```

---

## 1. System Setup on g4dn.xlarge (Ubuntu 22.04)

### 1.1 NVIDIA Driver

```bash
# Check if a driver is already installed:
nvidia-smi

# If not, install the recommended driver:
sudo apt-get update
sudo apt-get install -y linux-headers-$(uname -r)
sudo apt-get install -y ubuntu-drivers-common
sudo ubuntu-drivers autoinstall   # installs the recommended driver
sudo reboot
# After reboot:
nvidia-smi  # should show T4, driver version, CUDA version
```

Expected output (driver 535.x or later, CUDA 12.x):
```
+-----------------------------------------------------------------------------+
| NVIDIA-SMI 535.86.10   Driver Version: 535.86.10   CUDA Version: 12.2      |
| GPU  0   Tesla T4                  ...                                      |
```

### 1.2 CUDA Toolkit (for CuPy)

```bash
# CUDA toolkit (nvcc) — needed to build CuPy if no wheel matches:
wget https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/cuda-keyring_1.0-1_all.deb
sudo dpkg -i cuda-keyring_1.0-1_all.deb
sudo apt-get update
sudo apt-get install -y cuda-toolkit-12-2
echo 'export PATH=/usr/local/cuda/bin:$PATH' >> ~/.bashrc
echo 'export LD_LIBRARY_PATH=/usr/local/cuda/lib64:$LD_LIBRARY_PATH' >> ~/.bashrc
source ~/.bashrc
nvcc --version  # verify
```

### 1.3 Python Environment

```bash
sudo apt-get install -y python3.11 python3.11-venv python3.11-dev git
python3.11 -m venv ~/remanence-venv
source ~/remanence-venv/bin/activate

# Clone the repo
git clone https://github.com/DivKiller1/Multi-Tenant-GPU-Memory-Remanence.git
cd Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence

# Install dependencies
pip install --upgrade pip
pip install torch --index-url https://download.pytorch.org/whl/cu121  # CUDA 12.1
pip install cupy-cuda12x                                               # CUDA 12.x
pip install -r requirements.txt
```

### 1.4 Verify GPU access

```bash
python -c "import torch; print(torch.cuda.get_device_name(0))"
python -c "import cupy; print(cupy.cuda.runtime.runtimeGetVersion())"
```

---

## 2. Persistence Mode (Record and Toggle)

```bash
# Check current persistence mode
nvidia-smi -q | grep "Persistence Mode"

# To enable:
sudo nvidia-smi -pm 1

# To disable:
sudo nvidia-smi -pm 0

# Record before and after; run the matrix under each setting:
# Step 3 will detect and record the current persistence mode automatically.
```

---

## 3. Commit Environment (Step 0)

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence
source ~/remanence-venv/bin/activate

# Capture and inspect the environment manifest
python env_capture.py --out results/raw/env_initial.json
cat results/raw/env_initial.json
```

---

## 4. Scanner Validation (Step 2 — MANDATORY BEFORE MATRIX)

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence
source ~/remanence-venv/bin/activate

# With CuPy backend (preferred)
PYTORCH_NO_CUDA_MEMORY_CACHING=1 python validate_scanner.py \
    --backend cupy \
    --size-mb 256

# With PyTorch backend (additional check)
PYTORCH_NO_CUDA_MEMORY_CACHING=1 python validate_scanner.py \
    --backend torch \
    --size-mb 256

# Check exit code
echo "Exit code: $?"
# Exit code 0 = controls passed, proceed to matrix.
# Exit code 1 = controls FAILED, do NOT proceed.

# Results written to:
ls results/raw/validation_*.json
```

> [!CAUTION]
> Do NOT run `run_matrix.py` if `validate_scanner.py` exits with code 1.

**Show me (the researcher) the validation output before continuing.**

---

## 5. Experiment Matrix (Step 3)

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence
source ~/remanence-venv/bin/activate

# Baseline only (quick sanity check, 5 trials):
PYTORCH_NO_CUDA_MEMORY_CACHING=1 python run_matrix.py \
    --configs baseline \
    --n-trials 5 \
    --backend auto \
    --device 0

# Full matrix (all configurations, 30 trials each):
PYTORCH_NO_CUDA_MEMORY_CACHING=1 nohup python run_matrix.py \
    --n-trials 30 \
    --backend auto \
    --device 0 \
    > logs/matrix_run.log 2>&1 &

echo "Matrix running in background. PID: $!"
tail -f logs/matrix_run.log  # monitor

# Results written to:
ls results/raw/matrix_*.jsonl
```

### 5.1 Persistence-Mode Variant

```bash
# Run with persistence mode OFF:
sudo nvidia-smi -pm 0
PYTORCH_NO_CUDA_MEMORY_CACHING=1 python run_matrix.py \
    --n-trials 30 --backend auto --device 0 \
    --results-dir results/raw/pm_off/

# Run with persistence mode ON:
sudo nvidia-smi -pm 1
PYTORCH_NO_CUDA_MEMORY_CACHING=1 python run_matrix.py \
    --n-trials 30 --backend auto --device 0 \
    --results-dir results/raw/pm_on/
```

---

## 6. vLLM Canary Test (Step 4)

### 6.1 Install vLLM

```bash
source ~/remanence-venv/bin/activate
# vLLM requires specific torch/CUDA; install separately:
pip install vllm  # ~2 GB; allow 10-15 min
# Verify:
python -c "import vllm; print(vllm.__version__)"
```

### 6.2 Download the model (once)

```bash
# Qwen2.5-3B-Instruct fits in 16 GB T4 VRAM with float16:
huggingface-cli download Qwen/Qwen2.5-3B-Instruct \
    --local-dir ~/models/Qwen2.5-3B-Instruct

# If too large, use a quantized version (AWQ/GPTQ):
huggingface-cli download Qwen/Qwen2.5-3B-Instruct-AWQ \
    --local-dir ~/models/Qwen2.5-3B-Instruct-AWQ
```

### 6.3 Run the canary experiment

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence

# Auto-launch vLLM for each trial (kills it after each request):
python vllm_canary/run_canary.py \
    --model ~/models/Qwen2.5-3B-Instruct \
    --n-trials 10 \
    --kill-mode clean \
    --auto-launch \
    --backend cupy

python vllm_canary/run_canary.py \
    --model ~/models/Qwen2.5-3B-Instruct \
    --n-trials 10 \
    --kill-mode sigkill \
    --auto-launch \
    --backend cupy

# Results:
ls results/raw/canary_*.jsonl
```

---

## 7. Kubernetes Stage (Step 5)

### 7.1 Install k3s

```bash
curl -sfL https://get.k3s.io | sh -
sudo systemctl status k3s
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
kubectl get nodes
```

### 7.2 Install NVIDIA device plugin

```bash
# Apply the Helm chart or the manual DaemonSet:
kubectl create namespace kube-system 2>/dev/null || true
kubectl apply -f k8s/time-slice-config.yaml
kubectl apply -f k8s/device-plugin-daemonset.yaml

# Verify GPU resources are visible:
kubectl describe nodes | grep nvidia.com/gpu
# Expected: nvidia.com/gpu: 4  (with time-slicing x4)
```

### 7.3 Copy experiment code to host path

```bash
sudo mkdir -p /opt/remanence
sudo cp -r ~/Multi-Tenant-GPU-Memory-Remanence /opt/remanence/
sudo chmod -R a+rX /opt/remanence/
```

### 7.4 Run the Kubernetes matrix

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence
chmod +x k8s/run_k8s_matrix.sh

# Sequential case (30 trials):
bash k8s/run_k8s_matrix.sh 30 0   # n_trials=30, delay_s=0

# With 1-second delay:
bash k8s/run_k8s_matrix.sh 30 1

# Results:
ls results/raw/k8s_matrix_*.jsonl
```

---

## 8. Analysis and Report (Step 6)

```bash
cd ~/Multi-Tenant-GPU-Memory-Remanence/experiments/t4-remanence
source ~/remanence-venv/bin/activate

pip install matplotlib scipy  # if not already installed

# Recomputes statistics and figures from the October 2026 files named in the script.
# For a new run, change those file names in analyze.py first.
# REPORT.md and COMPREHENSIVE_EXPERIMENT_RESULTS.md were edited by hand; they are
# only overwritten if you add --write-reports.
python analyze.py

# View the report:
cat REPORT.md
ls figures/
```

---

## 9. Stopping the AWS Instance

> [!CAUTION]
> **STOP the instance when done to avoid charges.**
> Do NOT terminate unless you no longer need the storage.

```bash
# From your local machine (or via AWS Console):
aws ec2 stop-instances --instance-ids i-XXXXXXXXXXXX
```

Verify:
```bash
aws ec2 describe-instances --instance-ids i-XXXXXXXXXXXX \
  --query 'Reservations[].Instances[].State.Name'
# Expected: "stopped"
```

---

## 10. Troubleshooting

### CuPy import error
```bash
# Check CUDA version compatibility:
nvcc --version
# Install matching CuPy:
pip install cupy-cuda12x   # for CUDA 12.x
pip install cupy-cuda11x   # for CUDA 11.x
```

### CUDA out of memory during 4 GiB allocation
```bash
# Check available VRAM:
nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits
# The config matrix automatically skips sizes that exceed free VRAM.
```

### vLLM fails to load the model
```bash
# Ensure float16 and the model fits:
nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits
# Qwen2.5-3B-Instruct at float16 needs ~6-7 GB.
# If too large, use AWQ quantized version (~3-4 GB).
```

### nvidia-smi not found
```bash
which nvidia-smi || sudo apt-get install -y nvidia-utils-535
```

---

## 11. File Manifest

| File | Purpose |
|------|---------|
| `PREREGISTRATION.md` | Pre-registered verdict rules (do not modify after first run) |
| `env_capture.py` | Step 0: environment manifest |
| `remlib/allocator.py` | Raw GPU allocator (CuPy + PyTorch backends) |
| `remlib/pattern.py` | Pattern generator with cryptographic nonce |
| `remlib/scanner.py` | Memory scanner (exact + partial + entropy) |
| `validate_scanner.py` | Step 2: mandatory scanner validation |
| `victim.py` | Cross-process victim |
| `probe.py` | Cross-process probe |
| `run_matrix.py` | Step 3: experiment matrix orchestrator |
| `vllm_canary/run_canary.py` | Step 4: vLLM realistic workload test |
| `k8s/` | Step 5: Kubernetes manifests and script |
| `analyze.py` | Step 6: analysis + report generation |
| `REPORT.md` | Report: generated, then edited by hand (`analyze.py --write-reports` overwrites it) |
| `results/raw/` | Raw JSONL trial records |
| `figures/` | Generated figures |
| `requirements.txt` | Python dependencies |
| `RUNBOOK.md` | This file |
