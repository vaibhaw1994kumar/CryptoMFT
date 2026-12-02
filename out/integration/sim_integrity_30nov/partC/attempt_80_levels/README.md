# SUPERSEDED: Part C first attempt with an 80-level depth cap (1 Dec). Do not use these settings files.

This run re-prepared the March windows with the surviving `impact_prep.py` rule: depth from the best 80 levels.

It showed that this rule does **not** reproduce the 14 Nov March grids. D_2 and D_5 matched exactly; D_10 was lower at most grid points: 84% to over 99% on the 03-01 and 03-08 sides checked.

The 14 Nov March D_10 equals the depth over **every level the book holds**, its 200-level cap. It matched on all 215,962 grid points, on both sides (`fit/partc_fit.json` vs `prep/`; checked in the session). The 80-level cap was added to the prep at 16:54 on 14 Nov, after the March grids (15:11–15:13). Only the capture was prepared with it.

**What the 80-level cap would have done on March** (Bybit SOLUSDT, 0.001 tick; 10 bps is about 130 ticks):
- only 24% of runs had D_10 complete;
- D_held / D_80 was 1.20 at the median and 1.75 at the 90th percentile.

The corrected run is in `../fit/`. The moved prep now reads every held level for March, which reproduces the 14 Nov grids.
