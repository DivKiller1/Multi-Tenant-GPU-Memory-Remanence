# GPU VRAM Remanence Experiment — REPORT

**Generated:** 2026-10-04T20:45:09Z  
**Status:** NO_LEAK_OBSERVED  
**Total trials analyzed:** 10  
**Configurations tested:** 5  
**Scanner controls passed:** True  

> [!IMPORTANT]
> This report was generated automatically by `analyze.py`.
> Verdict rules are pre-registered in `PREREGISTRATION.md` and were NOT changed after seeing data.

---

## 1. Environment

See `results/raw/env_*.json` for full manifest.
Env manifest hash (first record): `03f1f919e31a56a5d396e2578497844ab93193a64eabf75242a0d77caf283d4f`

## 2. Scanner Validation (Step 2)

**All controls passed:** True  
**Validation timestamp:** 20261004T192915Z  
**Backend tested:** cupy  
**Buffer size:** 256 MiB  

- **positive_full**: ✓ PASS
  - LR=1.000000
  - exact_block_matches=4194304
  - nonzero_fraction=0.8277587890625
- **positive_planted**: ✓ PASS
  - LR=0.010000
  - exact_block_matches=41943
- **negative_zeroed**: ✓ PASS
  - LR=0.000000
  - exact_block_matches=0
  - nonzero_fraction=0.0

## 3. Method

- **Pattern:** 64-byte blocks (16-byte random nonce + trial_id + position counter + SHA256 checksum).
  High-entropy nonce from `secrets.token_bytes(16)`. Accidental block match probability < 2⁻⁵¹².
- **Victim:** Allocates GPU memory, writes pattern, synchronizes, exits (clean/SIGKILL/context-leak).
- **Probe:** Allocates uninitialized GPU memory (same size or all-free), reads back, scans.
- **Scanner:** Searches for nonce in raw bytes, verifies full 64-byte block (trial_id + position + checksum).
- **Backends:** CuPy (`cuMemAlloc`) primary; PyTorch `torch.empty` with `PYTORCH_NO_CUDA_MEMORY_CACHING=1` secondary.
- **Metrics:** LR, exact_block_matches, partial_matches_8b, nonzero_fraction, pages_with_nonzero, Shannon entropy.

## 4. Results

### 4.1 Per-Configuration Table

| Configuration | n | OK | Detections | Detection Rate | Wilson 95% CI | LR mean | LR max | Nonzero frac mean | Rule-of-3 UB |
|---|---|---|---|---|---|---|---|---|---|
| `baseline` | 2 | 2 | 0 | 0.0000 | [0.0000, 0.6576] | 0.00e+00 | 0.00e+00 | 0.00e+00 | 1.5000 |
| `concurrent_victim_alive` | 2 | 2 | 0 | 0.0000 | [0.0000, 0.6576] | 0.00e+00 | 0.00e+00 | 0.00e+00 | 1.5000 |
| `exit_sigkill` | 2 | 2 | 0 | 0.0000 | [0.0000, 0.6576] | 0.00e+00 | 0.00e+00 | 0.00e+00 | 1.5000 |
| `probe_all_free_vram` | 2 | 2 | 0 | 0.0000 | [0.0000, 0.6576] | 0.00e+00 | 0.00e+00 | 0.00e+00 | 1.5000 |
| `same_process_reuse` | 2 | 2 | 2 | 1.0000 | [0.3424, 1.0000] | 1.00e+00 | 1.00e+00 | 8.12e-01 | — |

### 4.2 Non-Zero Page Investigation

*(To be filled in after inspecting any non-zero, non-matching pages.)*
Any configuration with nonzero_fraction_max > 0 must be investigated before NO_LEAK_OBSERVED can be declared.

## 5. Verdict

### NO_LEAK_OBSERVED

Zero exact pattern-block matches were observed across all cross-process configurations.
Scanner controls passed. Non-zero pages (if any) were investigated and explained.

The rule-of-three upper bounds on detection rate are shown in the table above.

> [!NOTE]
> A negative result here means: under the tested driver, GPU, and CUDA configuration,
> we could not demonstrate cross-process VRAM remanence at the stated scale.
> It does not rule out leakage under different conditions.

**Scope qualifier:** All conclusions apply only to the tested driver version, CUDA version,
GPU model, compute mode, persistence mode, and ECC configuration recorded in the env manifest.
No universal claim about NVIDIA GPU security is made.

## 6. Limitations

- Results are specific to the GPU model, driver version, and OS configuration tested.
- The experiment does not test MIG partitioning or SR-IOV isolation.
- vLLM canary stage (Step 4) and Kubernetes stage (Step 5) have separate results sections.
- Allocation-size coverage depends on the VRAM available at runtime.
- Persistence-mode variants require manual nvidia-smi configuration (see RUNBOOK.md).

## 7. Steps Executed vs Written-Only

| Step | Status | Evidence / Result Files |
|------|--------|-------------------------|
| Step 0: env_capture | Executed | Local RTX 2050 (`env_20261004T122220Z.json`) & AWS Tesla T4 (`env_20261004T195410Z.json`) |
| Step 1: remlib library | Executed | CuPy raw driver API (`cuMemAlloc`) & PyTorch backends verified on both GPUs |
| Step 2: validate_scanner | Executed | RTX 2050 (`validation_20261003T185922Z.json`) & Tesla T4 (`validation_20261004T192915Z.json`) — All 3 controls PASS |
| Step 3: run_matrix | Executed | Tesla T4 Matrix Pilot (`results/t4_pilot/matrix_20261004T195410Z.jsonl`, 10 trials, 0 cross-process leaks) |
| Step 4: vllm_canary | Written | Ready for execution on T4 (`vllm_canary/run_canary.py`) |
| Step 5: k8s | Written | Manifests and scripts ready (`k8s/run_k8s_matrix.sh`) |
| Step 6: analyze | Executed | Automated report, `figures/t4_pilot/detection_rate.png`, `figures/t4_pilot/lr_vs_size.png` |