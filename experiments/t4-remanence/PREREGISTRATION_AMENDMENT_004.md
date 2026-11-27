# Pre-Registration Amendment 004: CUDA MPS Study Rerun and Completed

**Date:** 2026-11-28
**Status:** Adopted. Written **after** the data was collected. No verdict rule or detection threshold changes.
**Supersedes/Amends:** Supersedes Amendment 003 §2 (MPS withdrawn at 5 of 30 trials).

---

## 1. Design of the rerun

The harness (`run_mps_trials.py`) was revised before the run:

| Change | Reason |
|---|---|
| Three configurations: `mps_baseline` (fixed 1 GiB probe), `mps_probe_all_free_vram`, `mps_exit_sigkill_all_free` | The October design had no full-coverage probe, so it could only give weak evidence |
| Probe timeout 300 s → 900 s | A full-VRAM scan takes 7–9 minutes on a T4 |
| A trial is valid only if the victim exits as expected, the probe exits 0 and a scan result exists | A failed probe must not count as "no match" |
| Free VRAM read with `nvidia-smi` | The orchestrator must not become an MPS client |
| Trial order randomised (seed 20261127) | Spreads time-dependent effects across configurations |

The run started at 2026-11-27T11:52Z. The revised harness was committed at 12:25Z (commit `848501d`),
about 33 minutes **after** the start; the file on the instance was checked to be byte-identical to the
committed one (SHA-256 `af72159284d066f417d72b1d5cd6ec0b7b939f457b6820e0733736323338bb53`). No separate
pre-registration note was filed before the run. The verdict rules applied are those of
`PREREGISTRATION.md` §3 and Amendment 002, unchanged.

## 2. Environment

AWS g4dn.xlarge (`ap-south-1`), Tesla T4, NVIDIA driver **595.112.07**, CUDA 13.2, kernel 6.8.0-1069-aws,
compute mode Default, persistence mode enabled, CuPy 14.2.0, MPS binary version 13020. One MPS control
daemon and one MPS server process served all 90 trials. Victim and probe ran under the same user.

This is a separate environment. It is **not pooled** with the October 2026 trials (driver 595.91.07).

## 3. Results

| Configuration | Probe | Valid / scheduled | Trials with an exact match | 8-byte fragments | Non-zero bytes read | Verdict (Amendment 002) |
|---|---|---|---|---|---|---|
| `mps_baseline` | 1 GiB | 30 / 30 | 0 | 0 | 0 | `NO_LEAK_OBSERVED (Weak Evidence)` |
| `mps_probe_all_free_vram` | 14.37 GiB | 30 / 30 | 0 | 0 | 0 | `NO_LEAK_OBSERVED` (≤ 10.0%) |
| `mps_exit_sigkill_all_free` | 14.37 GiB | 30 / 30 | 0 | 0 | 0 | `NO_LEAK_OBSERVED` (≤ 10.0%) |

Pooled over the two full-coverage configurations: 0 of 60, Rule-of-Three upper bound **≤ 5.0%**
(Wilson 95% CI [0.000, 0.060]). This pools clean exit and SIGKILL.

**Overlap.** The full-coverage probe scanned 98.9% of the memory that was free before the victim started
(164 MiB short). Even if all of that gap fell inside the victim's 1 GiB, at least 84% of the victim's
pages would be in the probe. For the fixed-size probe (6.9% of free memory), the chance of 30 trials all
missing under uniform random placement is about 11.8%.

## 4. Checks

* Scanner validation passed before the MPS run and after it.
* Every trial: victim sentinel found, a unique nonce, the victim held 1.1 GiB, probe exit code 0, and the
  victim exited 0 (clean) or −9 (SIGKILL).
* All 180 victim and probe process IDs appear as clients in the MPS server log, so every process did go
  through MPS. In all 90 trials the server logged the victim's disconnect 0.33–0.36 s before the probe's
  first connection.

## 5. Limitations

* Clients ran **one after the other**. Reads between two clients that are alive at the same time were not tested.
* Memory freed by a client that **stays alive** was not tested; the victim always exited.
* Both clients ran as the same user. `-multiuser-server` mode was not tested.
* The scanner's positive control ran without MPS (before and after the run), not through the MPS server.
* One victim size (1 GiB), one GPU model, one driver.

## 6. Correction to the harness description

The harness docstring said MPS clients run inside one server process that the driver sees as a single
process, so freed memory might pass between clients uncleared. That premise is wrong for this GPU: from
Volta onwards (the T4 is Turing), MPS clients have separate GPU address spaces
([NVIDIA MPS documentation](https://docs.nvidia.com/deploy/mps/when-to-use-mps.html)). The docstring was
corrected after the run; no code changed. The result applies to Volta-and-later MPS only.

The harness set the MPS log directory through its own environment, which `sudo` does not pass on, so the
daemon logged to `/var/log/nvidia-mps/`. The logs were copied from there.

## 7. Raw files

`results/raw/rerun_20261127_mps/`: trial records, environment manifest, validation outputs, run log,
`server.log` and `control.log`. The October file (5 trials) is kept and is not pooled.
