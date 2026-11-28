# Pre-registration: KV-cache value inversion (`kv_inversion.py`)

**Date:** 2026-11-28. **Status:** fixed before the n=30 evidence runs. A 3-trial smoke run (not
evidence; not in `results/`, only `results/smoke/`) already showed the attack works mechanically:
the secret was recovered verbatim from leaked fp16 KV values alone (no token IDs used) in all 3
smoke trials, confirmed by manual inspection of the decoded text.

## Question
`two_tenant_leak.py` shows tenant A's KV-cache *bytes* persist in memory the next allocation
receives. This asks whether those bytes are invertible back to the *prompt*, using only:
* the leaked fp16 values (never A's token IDs, which an attacker would not have),
* the public model weights (precomputed per-token layer-0 value vectors; valid because Qwen2.5
  applies RoPE to keys, not values, so a layer-0 value vector depends on the token alone).

## Method (unchanged from the smoke run)
Nearest-neighbour match (cosine similarity, threshold 0.99) of every `head_dim`-wide row of the
leaked bytes against the per-token value table; consecutive matched rows (run length ≥ 3) are
decoded with the tokenizer. Verdict per trial: does tenant A's secret appear verbatim in any
decoded run (`secret_recovered`), regardless of how many other runs are noise.

## Conditions, n = 30 each
* `none` — normal server.
* `control` — tenant A never runs (false-positive check).
* `scrub` (`--defense scrub`, i.e. TenantIsolation) — the already-built, already-measured defense
  applied to a new attack path it was not tested against.

## Pass criteria (fixed now, before running)
| Condition | Pass |
|---|---|
| `none` | secret recovered in ≥ 27 of 30 trials (one short of unanimous, so one odd decode doesn't flip the verdict) |
| `control` | 0 of 30 |
| `scrub` | 0 of 30 |

If `none` is below 27/30 but above 3/30: INCONCLUSIVE, reported as such, not re-thresholded.
If `control` or `scrub` show any secret recovery: investigated before any verdict (could mean the
value table accidentally matches the scanner's own tokenization, or the defense doesn't cover this
path).

## Known limitation, disclosed in advance
Most of the ~15 decoded runs per trial are not the prompt: nearest-neighbour matching over a
151,936-token vocabulary at a fixed cosine threshold produces real-looking but spurious text from
noise (seen in the smoke run). This does not affect the verdict, which only checks for the secret
itself, but it means "prompt_share_recovered" (also logged) is noisier and is reported only as a
secondary, descriptive number, not used for the pass/fail verdict.

## What this does not test
One model (Qwen2.5-0.5B), one GPU (RTX 2050), the `none`/`scrub` defenses only (not `pools`), and
only layer-0 values (keys and later layers are not attacked here).
