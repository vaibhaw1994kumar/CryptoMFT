import json, sys
on, off = (json.load(open(p)) for p in sys.argv[1:3])
T, F = on["timers"], off["timers"]
def row(name, d):
    if not d.get("calls"): return f"| {name} | 0 | | | | | | |"
    return f"| {name} | {d['calls']:,} | {d['mean_us']:.1f} | {d['p50_us_le']} | {d['p99_us_le']} | {d['p999_us_le']} | {d['max_us']:,.0f} | {d['total_s']:.2f} |"
print(f"wall: on {on['wall_s']} s (exit {on['exit']}), off {off['wall_s']} s (exit {off['exit']})")
print("| timer | calls | mean us | p50 us <= | p99 us <= | p99.9 us <= | max us | total s |\n|---|---|---|---|---|---|---|---|")
for k in ("VenueState.on_book", "VenueState._dq_book", "VenueState._dq_scan", "VenueState._dq_update_medians", "VenueState._dq_baselines", "VenueState.gap_depth", "VenueState.depth_quality", "CrossVenueArbStrategy._hole_size"):
    print(row("ON " + k, T.get(k, {})))
print(row("OFF VenueState.on_book", F["VenueState.on_book"]))
print(row("timer overhead (no-op)", T["timer_overhead_noop"]))
ob, sc = T["VenueState.on_book"], T["VenueState._dq_scan"]
gd = T.get("VenueState.gap_depth", {}).get("calls", 0)
evals = (sc["calls"] - gd) / 2          # gap_depth (the hole rule's reader) runs one scan per call; the rest are on_book's evaluations, 2 sides each
print(f"added per book event (on mean - off mean): {ob['mean_us'] - F['VenueState.on_book']['mean_us']:.1f} us; dq part mean {T['VenueState._dq_book']['mean_us']:.1f} us")
print(f"events with a gap-scan evaluation (on_book only): {evals:,.0f} of {ob['calls']:,} = {evals / ob['calls']:.1%}; cost of one evaluation (2 sides) ~ {2 * sc['mean_us']:.0f} us")
print(f"on_book over 1 ms: on {ob['over_1ms']:,}, off {F['VenueState.on_book']['over_1ms']:,}; over 100 us: on {ob['over_100us']:,}, off {F['VenueState.on_book']['over_100us']:,}")
print(f"tracker CPU share of the run: on_book total {ob['total_s']:.1f} s of {on['wall_s']} s wall; dq part {T['VenueState._dq_book']['total_s']:.1f} s")
