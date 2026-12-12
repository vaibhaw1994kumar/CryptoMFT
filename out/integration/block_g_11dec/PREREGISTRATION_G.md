# Block G: acceptance file for the adaptive controllers (G7)

**STATUS: DRAFT, NOT IN FORCE.** The owner's numbers are not set. No Block G comparison run is read until they are filled in by the owner and this file is committed again without this line.

Source: the six gates of the 11 Dec review ("Acceptance gates"). The review says the numbers "should come from the desk's risk budget and not from these samples". No number below was proposed or filled in by the build session.

Covers: the pair-parent controller, the hedge-leg controller and the one-leg parent controller. Baseline: the fixed schedule (twap for a parent, the single capped hedge for a hedge leg). Every figure is EXPLORATORY: simulated fills.

## The six gates

| Gate | Pass means | Number | Set by | Measured with |
|---|---|---|---|---|
| 1 Integrity | Cost terms reconcile to the ledger; no depth used twice; no missing terminal exposure | No unexplained difference | fixed | Economics gate (RECONCILED, 0 failures); `s3_report.py n1` fill reconciliation; OWN-1 netting; the end mark of both legs |
| 2 Calibration | The fits hold on untouched later days, with intervals | The N3 rule: HOLDS / CONSISTENT / FAILS (`../optexec_11dec/N6_PREREGISTRATION.md` section 3) | fixed 11 Dec | `impact_fit n3-holdout` |
| 3 Economic | Lower shortfall per parent than the baseline, the interval excluding zero | Margin, bps: **owner, not set** | owner | N1a per parent, both legs marked at the end mid, with cost per acquired unit beside it |
| 4 Risk | Completion | Lowest acceptable, %: **owner, not set** | owner | Filled / target at the deadline |
| 4 Risk | Deadline misses | Most acceptable, % of parents: **owner, not set** | owner | PARENT_EXPIRED with a remainder |
| 4 Risk | p95 shortfall | Highest acceptable, bps: **owner, not set** | owner | Per parent |
| 4 Risk | p99 shortfall | Highest acceptable, bps: **owner, not set** | owner | Per parent |
| 5 Robustness | Holds across independent days | Number of days: **owner, not set** | owner | Day-clustered interval |
| 5 Robustness | Holds in stressed windows | Which windows: **owner, not set** | owner | Reported apart from the main table |
| 5 Robustness | Holds across size bands | Which bands: **owner, not set** | owner | Per band |
| 6 Operational | Shadow, then enforce on a TEST profile, with the fallback and the independent limits tested | All stated tests pass | fixed | `docs/strategy_contract.md`, the controllers' section. Its NO TEST lines are open against this gate |

A controller passes only if it passes every gate. A better mean with a failed guard is not a pass.

## Days
- Used to fit or select a controller input or policy, never a holdout: 29 Oct 2026, 30 Oct 2026, and 2 Dec 19:32 to 3 Dec 17:56 UTC. Registered in `impact_fit.CONTROLLER_FIT_REGISTER`; a holdout that overlaps one is refused in code.
- Every result on those days is IN-SAMPLE and can adopt nothing.
- 3 to 4 Dec and 7 to 8 Dec are the held-out days of the N6 and N3 check. If that check is used to choose anything, they are registered too and need replacing.
- The final holdout: **owner, not set**. It is opened once, after this file is in force.

## G2, the ablation (arms fixed before any run)
- Windows: 29 Oct w1, 29 Oct w2, 30 Oct w1 (the windows with stored twap cells). 30 Oct w2 stays out (the owner's cut of 10 Dec).
- Parent: USD 500,000 buy, 3,600 s, 12 slices; v1_22 (TEST); the N5 margin tiers; Bybit Supreme and Binance VIP 9 fees.
- Arms: `twap`; `adaptive`; `adaptive_lt`, which is `adaptive` with `liquidity_timing` at its N5 values and nothing else changed. N5's `uz_lt` and `mr_lt` also change the risk source, so they do not isolate m.
- The N5 arms `uz_lt` and `mr_lt` run again beside them, on the same code, to answer the order's question: do zero urgency and measured risk again agree within 0.06 bps? These are the same windows as on 10 Dec, so agreement repeats the result on the new code. It is not new evidence.
- All 15 cells run from one frozen copy (outer 3ec988b, core 085b6c6): `list_g2.txt`, `queue_g2_mac.sh`.
- Reported per window: cost per unit bought, shortfall per parent, completion, p95. One parent per window, so p95 over parents cannot be estimated from these runs and will be reported as "not estimable".
- Two days, both in-sample. The ablation can describe; it cannot adopt.
- Already read before this file existed: the 10 Dec N5 cells (`twap`, `adaptive`, `uz_lt`, `mr_lt`).
