import json

with open("results/raw/matrix_20261005T083343Z.jsonl", encoding="utf-8") as f:
    for line in f:
        d = json.loads(line)
        if d.get("config_name") == "concurrent_victim_alive":
            before = d.get("free_vram_before_victim_bytes", 0) / (1024*1024)
            after_victim = d.get("free_vram_after_victim_alloc_bytes", 0) / (1024*1024)
            probe_start = d.get("free_vram_at_probe_start_bytes", 0) / (1024*1024)
            probe_alloc = d.get("free_vram_at_probe_alloc_bytes", 0) / (1024*1024)
            victim_drop = before - probe_start
            probe_alloc_size = probe_start - probe_alloc
            print(f"Trial {d['trial_id']}:")
            print(f"  Pre-victim free VRAM:       {before:.2f} MiB")
            print(f"  Post-victim free VRAM:      {after_victim:.2f} MiB")
            print(f"  Probe start free VRAM:      {probe_start:.2f} MiB (Drop due to victim: {victim_drop:.2f} MiB)")
            print(f"  Probe after alloc free VRAM:{probe_alloc:.2f} MiB (Probe allocated: {probe_alloc_size:.2f} MiB)")
            break
