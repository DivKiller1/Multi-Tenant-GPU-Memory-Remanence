# Infrastructure and Setup Guide

> **Purpose of this document:** The exact AWS/Kubernetes infrastructure choices for this project, with the reasoning behind each decision, plus cost-management guidance. Self-contained.

---

## 1. Project Context (brief recap)

This project requires a real Kubernetes cluster with multi-tenant GPU sharing to reproduce and then fix a GPU memory remanence vulnerability, plus a basic agent/tool-call setup for the MCP layer. See `01_Project_Master_Overview.md` for full background.

---

## 2. Cloud Provider and Instance Choice

**Provider:** AWS (the team will pay for usage out of pocket; see cost-management section below).

**Instance type: `g4dn.xlarge`** (1x NVIDIA T4 GPU, 16GB VRAM)

**Why this specific instance, and why it's the *correct* choice, not just the cheap one:**
- The NVIDIA T4 **does not support MIG** (Multi-Instance GPU hardware partitioning). This is exactly right for this project — the entire premise is studying the security gap in time-sliced, non-hardware-isolated GPU sharing, which is the setup most real-world budget-conscious organizations actually use (since MIG requires expensive A100/H100-class hardware). Using a T4 forces the testbed into the realistic, vulnerable configuration being studied, rather than needing or wanting MIG-capable hardware.
- On-demand pricing starts at approximately $0.526/hour in the us-east-1 region — roughly $12-13 for a full 24-hour day, though the instance will not run continuously (see cost management below).

**Fallback option if 16GB VRAM proves too tight:** `g5.xlarge` (1x NVIDIA A10G GPU, more VRAM) — also does not support MIG, so it preserves the project's core premise. Pricing is approximately $1.006/hour in us-east-1. Only upgrade to this if the T4 configuration actually hits a memory ceiling running two concurrent tenant workloads.

---

## 3. Kubernetes Distribution: k3s (not EKS)

**Decision: do not provision a managed AWS EKS cluster.**

**Reasoning:**
- EKS's managed control plane has a flat cost of approximately $73/month, **regardless of usage** — an unnecessary fixed cost for a project that doesn't need multi-node, production-grade orchestration.
- The project only needs to demonstrate tenant-to-tenant leakage on a **single shared GPU** — this does not require multi-node cluster orchestration.
- Instead, run **k3s** (a lightweight, single-binary Kubernetes distribution) directly on the EC2 instance. It provides full kubectl/RBAC/admission-controller compatibility — everything this project's Kubernetes work actually needs — at effectively zero additional cost beyond the EC2 instance itself.
- This is also a more realistic choice for the project's framing: a lightweight, single-node k3s setup running on budget hardware is closer to how a real budget-constrained organization might actually deploy this kind of workload, which reinforces the project's "practical, realistic deployment" narrative.

---

## 4. GPU Sharing Configuration

- Install the **NVIDIA device plugin** for Kubernetes.
- Configure it for **time-slicing** (not MIG) — this is a small ConfigMap-based configuration, not a complex rebuild. Time-slicing allows multiple pods to take turns using the full GPU with no hardware-enforced memory boundary between them, which is exactly the vulnerable configuration this project targets.
- Deploy two separate tenant pods, each running **vLLM** serving a small quantized model (e.g., Qwen2.5-3B, Phi-3-mini, or a 7B-class model in INT4 quantization) so that both fit comfortably within the T4's 16GB VRAM.

---

## 5. Cost Management (since the team is self-funding)

- **Set an AWS Budget with alerts on day one.** Configure a hard monthly spending cap with email notifications at 50%, 80%, and 100% thresholds. This takes about five minutes to set up and prevents a forgotten running instance from becoming a surprise bill.
- **Stop (don't terminate) the instance between work sessions.** Billing only applies while the instance is actively running; EBS storage keeps the setup fully intact for a negligible cost per month while stopped.
- **Estimated realistic cost:** with a few work sessions per week across a semester, total usage is likely in the range of 60–100 GPU-hours, which on the g4dn.xlarge instance comes to roughly $30–55 USD total — not a significant recurring monthly cost.
- **Avoid Spot Instances for this specific project.** Spot GPU instances can be reclaimed mid-session by AWS, and this project's experiments (particularly the timing-sensitive memory-remanence exploit) should not risk being interrupted mid-run. Use on-demand instances despite the slightly higher cost.
- **Use us-east-1 or us-east-2** — consistently among the cheapest AWS regions for GPU instances.
- **Before spending anything, check for available credits.** If the team has access to any startup/founder credit programs (e.g., AWS Activate) or educational credit programs, it is worth checking whether those could offset or fully cover this project's AWS costs before paying out of pocket.

---

## 6. Setup Order (recommended sequence)

1. Create/configure the AWS account, set up Budget alerts.
2. Launch the g4dn.xlarge EC2 instance (us-east-1 or us-east-2).
3. Install k3s on the instance.
4. Install and configure the NVIDIA device plugin with time-slicing enabled.
5. Deploy a single test vLLM pod and confirm GPU inference works end-to-end.
6. Deploy a second competing tenant pod and confirm both can run on the shared GPU via time-slicing.
7. At this point, the testbed is ready for exploit development work to begin (see `02_Technical_Architecture_and_Methodology.md` and `04_Roadmap_Timeline_and_Milestones.md`).

---

## 7. Actual Deployed Infrastructure & Execution Manifest (October 2026)

The experimental infrastructure was successfully provisioned, executed, and archived according to the planned configuration:

### 7.1 AWS Cloud Testbed (`g4dn.xlarge`)
- **Instance ID:** `i-0cdaafa7d0b9f5a2a`
- **Region:** `ap-south-1` (selected for low network latency and spot/on-demand availability)
- **GPU:** 1x NVIDIA Tesla T4 (15,360 MiB VRAM; UUID `GPU-b4ff0381-19b8-842e-dd47-ed8ff682b0ff`)
- **OS / Kernel:** Ubuntu 22.04 LTS, Linux `6.8.0-1066-aws` x86_64
- **NVIDIA Driver:** `580.178.04` (Datacenter Server driver)
- **CUDA Versions:** Driver 13.0, Runtime 12.4
- **Environment Manifest Hash:** `03f1f919e31a56a5d396e2578497844ab93193a64eabf75242a0d77caf283d4f`
- **Current Operational Status:** `stopped` (verified; compute charges halted, only EBS storage persists)

### 7.2 Secondary Local Pilot Platforms
- **Local Formal Pilot GPU:** NVIDIA GeForce RTX 2050 Laptop GPU (4,096 MiB VRAM, Driver `555.97`, Windows 11 WDDM, CUDA 12.4, Manifest `f69aa6855094...`)
- **Preliminary Bare-Metal Platform:** NVIDIA GeForce RTX 3050 Laptop GPU (4,096 MiB VRAM, initial 3-trial baseline validation)

### 7.3 Container and Cluster Artifacts
- **Docker Images:** Defined in `deployment/docker/Dockerfile.gateway` and `deployment/docker/Dockerfile.agent`
- **Kubernetes Manifests:** Defined in `deployment/kubernetes/` and `experiments/t4-remanence/k8s/`
- **Cross-Plane Controller:** Verified via local kind/k3s and cloud testbed (`crossplane/k8s_controller.py`)

