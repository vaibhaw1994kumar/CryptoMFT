# Step 13a smoke (10 Dec 2026)

Run with `run.sh`, on a frozen copy of the uncommitted 13a source. 29 Oct, the first 30 minutes, v1_22 (a TEST profile), simulated fills. EXPLORATORY: mechanics only, not a P&L figure.

| Arm | Setting | Result |
|---|---|---|
| one | `sor.parent`: TWAP, USD 100k, 6 slices, 900 s | 1 parent opened and ended (filled); 8 slices; 121 orders; BYBIT +997.4 / BINANCE -997.4 |
| one_as_list | `sor.parents: [that parent, named a]` | identical to `one`: all 28 output files (`hashes_one*.txt`); only the manifest differs (it records the setting as written) |
| two (refused) | a and b, without `child_max_age_s` | refused at start: the children's resting lives differ (150 s against 225 s); `two_refused_lifetime.log` |
| two | a (priority 1) and b (USD 50k, 4 slices, priority 0, `child_max_age_s` 150) | 2 parents opened and ended; 16 slices; 192 orders; BYBIT +1496.1 / BINANCE -1496.1 = 997.4 + 498.7, both targets at a mid of about 100.25 |

The output folders are kept on disk, not committed (16 MB).
