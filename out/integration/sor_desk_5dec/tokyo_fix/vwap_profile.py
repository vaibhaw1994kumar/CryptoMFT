"""Owner 6 Dec (open item 5b, Ariel 7.2): a thin caller. It reads the public prints of EARLIER recorded days and hands them to the core's venue_selector.volume_profile.
Usage: python -I vwap_profile.py SRC OUT.json BUCKET_S SESSION_DIR [SESSION_DIR ...]   (each SESSION_DIR holds part-*/trades.jsonl.gz)
It counts only TRADE rows of the perp (instrument SOL-USDT-PERP), on every venue in the recording, and writes the profile plus its coverage (prints per venue, the hours seen per day).
No logic lives here; the profile is the core's."""
import gzip, json, sys
from collections import Counter, defaultdict
from pathlib import Path
src, out, bucket_s, dirs = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3]), [Path(d) for d in sys.argv[4:]]
sys.path.insert(0, src)
from crypto_stat_arb.ems.venue_selector import volume_profile
prints, per_venue, hours = [], Counter(), defaultdict(set)
for d in dirs:
    for part in sorted(d.glob("part-*")):
        f = part / "trades.jsonl.gz"
        if not f.exists():
            continue
        with gzip.open(f, "rt") as fh:
            for line in fh:
                r = json.loads(line)
                if r.get("event_type") != "TRADE" or r.get("instrument_id") != "SOL-USDT-PERP":
                    continue
                ts = int(r["exchange_ts_ns"]) / 1e9
                prints.append((ts, float(r["quantity"] if "quantity" in r else r["qty"])))
                per_venue[str(r.get("venue") or r.get("adapter_version", "").split("-")[0]).upper()] += 1
                hours[int(ts // 86400)].add(int((ts % 86400) // 3600))
funding = [d * 86400 + h * 3600 for d in hours for h in (0, 8, 16)]
prof = volume_profile(prints, bucket_s, funding_times_s=funding)
prof["coverage"] = {"prints": len(prints), "prints_per_venue": dict(per_venue), "hours_seen_per_day": {str(k): sorted(v) for k, v in sorted(hours.items())},
                    "missing": "OKX (no earlier-day OKX recording)", "sessions": [str(d.name) for d in dirs]}
out.write_text(json.dumps(prof, indent=1))
print(json.dumps(prof["coverage"]), "buckets", len(prof["shares"]), "funding_buckets", prof["funding_buckets"])
