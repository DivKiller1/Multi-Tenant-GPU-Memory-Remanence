import csv, glob, json, statistics as s
out = {}
for iso in (0, 1):
    rows = []
    for f in sorted(glob.glob(f"iso{iso}_r*_stats.csv")):
        for r in csv.DictReader(open(f)):
            if r["Name"] == "Aggregated":
                rows.append({k: float(r[k]) for k in ("Request Count", "Failure Count", "Average Response Time", "Requests/s", "50%", "95%")})
    def ms(k): v = [r[k] for r in rows]; return {"mean": s.mean(v), "sd": s.stdev(v)}
    scrub = [json.load(open(f))["scrub_mean_ms"] for f in sorted(glob.glob(f"iso{iso}_r*_stats.json"))]
    out[f"isolation_{'on' if iso else 'off'}"] = {"runs": len(rows), "requests": sum(r["Request Count"] for r in rows),
        "failures": sum(r["Failure Count"] for r in rows), "avg_ms": ms("Average Response Time"),
        "p50_ms": ms("50%"), "p95_ms": ms("95%"), "rps": ms("Requests/s"), "scrub_mean_ms": s.mean(scrub)}
off, on = out["isolation_off"], out["isolation_on"]
out["throughput_change_pct"] = 100 * (on["rps"]["mean"] - off["rps"]["mean"]) / off["rps"]["mean"]
out["avg_latency_change_pct"] = 100 * (on["avg_ms"]["mean"] - off["avg_ms"]["mean"]) / off["avg_ms"]["mean"]
json.dump(out, open("load_summary.json", "w"), indent=2)
print(json.dumps(out, indent=1))
