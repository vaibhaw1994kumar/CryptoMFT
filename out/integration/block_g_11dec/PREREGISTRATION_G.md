# Block G: acceptance file for the adaptive controllers (G7)

**STATUS: RULE B SET BY THE OWNER, FILE NOT YET COMPLETE, SO NOT IN FORCE.** Set on 12 Dec 2026 for whole orders (parents): the margin, completion, deadline misses and p95. Still not set: p99, the number of days, stressed windows, sizes, the final holdout days, and every hedge-leg number. No Block G comparison run is read until those are set and this file is committed again without this line.

Source: the six gates of the 11 Dec review ("Acceptance gates"). The review says the numbers "should come from the desk's risk budget and not from these samples". The numbers marked "owner, 12 Dec" are the owner's choice, passed on by the session running the five-day test. The owner typed the 1.0 bps; the completion and p95 values were that session's recommendation, which the owner accepted.

Covers: the pair-parent controller, the hedge-leg controller and the one-leg parent controller. Baseline: the fixed schedule (twap for a parent, the single capped hedge for a hedge leg). Every figure is EXPLORATORY: simulated fills.

## The six gates

| Gate | Pass means | Number | Set by | Measured with |
|---|---|---|---|---|
| 1 Integrity | Cost terms reconcile to the ledger; no depth used twice; no missing terminal exposure | No unexplained difference | fixed | Economics gate (RECONCILED, 0 failures); `s3_report.py n1` fill reconciliation; OWN-1 netting; the end mark of both legs |
| 2 Calibration | The fits hold on untouched later days, with intervals | The N3 rule: HOLDS / CONSISTENT / FAILS (`../optexec_11dec/N6_PREREGISTRATION.md` section 3) | fixed 11 Dec | `impact_fit n3-holdout` |
| 3 Economic | Lower shortfall per parent than the baseline, the interval excluding zero | Parents: at least **1.0 bps** lower than TWAP, and the whole interval below zero. Hedge leg: **owner, not set** | owner, 12 Dec ("1 bps per order") | N1a per parent, both legs marked at the end mid, with cost per acquired unit and cost plus waiting risk beside it (both report only) |
| 4 Risk | Completion | Parents: at most **2 percentage points** below TWAP's. Hedge leg: **owner, not set** | owner, 12 Dec | Filled / target at the deadline |
| 4 Risk | Deadline misses | Parents: **no more than TWAP's** over the same windows. Hedge leg: **owner, not set** | owner, 12 Dec | PARENT_EXPIRED with a remainder |
| 4 Risk | p95 cost | Parents: at most **1.0 bps** above TWAP's. Hedge leg: **owner, not set** | owner, 12 Dec | Per increment, as the five-day test (one parent gives no p95) |
| 4 Risk | p99 cost | **owner, not set** (2.0 bps above TWAP's is proposed) | owner | Per increment, pooled over all windows |
| 5 Robustness | Holds across independent days | Number of days: **owner, not set** (planning figure about 36 for a 1 bps saving, not confirmed) | owner | Day-clustered interval |
| 5 Robustness | Holds in stressed windows | Which windows: **owner, not set** (proposed: the most volatile quarter, the most volatile gap quarter and the thinnest quarter) | owner | Reported apart from the main table |
| 5 Robustness | Holds across size bands | Which bands: **owner, not set** (proposed: USD 250,000, 500,000 and 1,000,000) | owner | Per band |
| 6 Operational | Shadow, then enforce on a TEST profile, with the fallback and the independent limits tested | All stated tests pass | fixed | `docs/strategy_contract.md`, the controllers' section. Its NO TEST lines are open against this gate |

A controller passes only if it passes every gate. A better mean with a failed guard is not a pass.

## Days
- Used to fit or select a controller input or policy, never a holdout: 29 Oct 2026, 30 Oct 2026, and 2 Dec 19:32 to 3 Dec 17:56 UTC. Registered in `impact_fit.CONTROLLER_FIT_REGISTER`; a holdout that overlaps one is refused in code. For the final holdout the block is by whole UTC day (owner, 12 Dec).
- Every result on those days is IN-SAMPLE and can adopt nothing.
- 3 to 4 Dec and 7 to 8 Dec are the held-out days of the N6 and N3 check. If that check is used to choose anything, they are registered too and need replacing.
- The final holdout: **owner, not set** (proposed: only days recorded from 12 Dec on). It is opened once, after this file is in force.

## G2, the ablation (arms fixed before any run)
- Windows: 29 Oct w1, 29 Oct w2, 30 Oct w1 (the windows with stored twap cells). 30 Oct w2 stays out (the owner's cut of 10 Dec).
- Parent: USD 500,000 buy, 3,600 s, 12 slices; v1_22 (TEST); the N5 margin tiers; Bybit Supreme and Binance VIP 9 fees.
- Arms: `twap`; `adaptive`; `adaptive_lt`, which is `adaptive` with `liquidity_timing` at its N5 values and nothing else changed. N5's `uz_lt` and `mr_lt` also change the risk source, so they do not isolate m.
- The N5 arms `uz_lt` and `mr_lt` run again beside them, on the same code, to answer the order's question: do zero urgency and measured risk again agree within 0.06 bps? These are the same windows as on 10 Dec, so agreement repeats the result on the new code. It is not new evidence.
- All 15 cells run from one frozen copy (outer 3ec988b, core 085b6c6): `list_g2.txt`, `queue_g2_mac.sh`.
- Reported per window: cost per unit bought, shortfall per parent, completion, p95. One parent per window, so p95 over parents cannot be estimated from these runs and will be reported as "not estimable".
- Two days, both in-sample. The ablation can describe; it cannot adopt.
- Already read before this file existed: the 10 Dec N5 cells (`twap`, `adaptive`, `uz_lt`, `mr_lt`).

## How rule B was chosen
Two sessions passed on two different answers from the owner on 12 Dec. Asked to choose, with both side by side, the owner answered "1 bps per order".

| | Rule B, chosen | Rule A, not chosen |
|---|---|---|
| Compared | Implementation shortfall per parent | Average cost plus waiting risk |
| Win | At least 1.0 bps below TWAP, the interval below zero | Better by more than noise, no fixed margin |
| Completion, p95 | Within 2 points; within 1.0 bps | No worse than TWAP |

**Rule A's figure is reported beside it and decides nothing.** Fixed here, by the build session, before any G2 cost is read:
- Waiting risk = lambda x sigma0^2 x the time integral of (quantity left)^2, from the parent's open to its deadline, in quote currency, then in bps of target quantity times arrival mid.
- The same constants for both arms: sigma0 0.0041384 (gap, price units per root second) and lambda = 3 x eta0 / (sigma0^2 x T0^2) = 5.1723e-05, with eta0 0.0009567 and T0 1,800 s. **T0 is ASSUMED, so lambda is too.**
- Quantity left = target less what the parent has bought, from the recorded fills.

Unfilled quantity is marked at the end mid, as in N1a. Completion is its own guard.

## Reading G2
- **What it can give.** Three windows on two days already used. It can rule an arm out. It cannot pass gate 3 or 5, and it cannot lead to adoption.
- **Shared cells.** The five-day test uses the costs of G2's `twap` and `adaptive` cells under its own file, only after this version is committed. No cost of a G2 cell was read before the rule was fixed. **They are still not unseen evidence:** the 10 Dec N5 cells of the same arms and windows were read, and on 29 w1 and 29 w2 the G2 orders are identical to them. The other nine G2 cells stay unread until this file is in force.
