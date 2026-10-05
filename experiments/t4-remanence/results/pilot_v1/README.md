# Pilot Data — v1 Archive

**Label:** pilot, n=2 per config, superseded

These files are the original pilot results collected before the TASK 1–6
validity audit. They are preserved here UNCHANGED as an archival copy.
Do not modify or delete them.

## Files
- `matrix_20261003T*` — RTX 2050 local pilot (10 trials)
- `matrix_20261004T193148Z.jsonl` — Tesla T4 broken pilot (4 probe_error OOM)
- `matrix_20261004T195410Z.jsonl` — Tesla T4 successful pilot (10 trials, n=2 per config)
- `validation_20261003T185922Z.json` — RTX 2050 scanner validation
- `validation_20261004T192915Z.json` — Tesla T4 scanner validation
- `env_*.json` — environment manifests

## Validity Status (per audit_pilot.md)
- `baseline` (n=2): PROVISIONALLY VALID — no handshake, no free-VRAM log,
  overlap NOT guaranteed (fixed_size probe)
- `exit_sigkill` (n=2): PROVISIONALLY VALID — same caveats, no SIGKILL nonce
- `probe_all_free_vram` (n=2): PROVISIONALLY VALID — overlap guaranteed, no handshake
- `concurrent_victim_alive` (n=2): VALIDITY DISPUTED — see audit_pilot.md §1a
- `same_process_reuse` (n=2): VALID (intra-process control, no cross-process claim)
