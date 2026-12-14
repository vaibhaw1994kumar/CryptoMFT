"""Cross-venue arbitrage signal generation.

The edge, stated plainly: when venue A's best ask is below venue B's best bid by
more than the round-trip fee, buying on A and selling on B locks in the
difference. Everything hard about this is in the qualifiers.

Gates, and why each one exists — each blocks a distinct way a backtest invents
profit that does not exist live:

  staleness   A book that has not updated in 500ms is not a price, it is a
              memory. If one venue's feed gaps, the other venue moves, and the
              stale side shows an enormous spread against it. Unfiltered, feed
              gaps become the single largest source of "profit" in the run.

  crossed     A book whose bid exceeds its own ask has lost a delete. Its touch
              is not tradeable. Skip until the next snapshot resyncs it.

  toxicity    A spread that opens while depth collapses and trades run one way
              is not an opportunity — it is one venue repricing and the other
              about to follow. Taking it buys the top of a move.

  depth       Edge measured at the touch is only available for the touch size.
              Sizing beyond it walks the book and the realised VWAP can erase
              the entire spread. Size is capped by depth reachable within
              max_walk_bps.

  inventory   Selling base on venue B requires base on venue B. Cross-exchange
              arb is inventory-bounded rebalancing, not free money: withdrawals
              take minutes, so intraday you trade only what you already hold.
              This is the real capacity constraint and it is modelled, not
              assumed away.

Two execution modes:

  TAKER_TAKER  Both legs aggressive. Both fills near-certain, both pay taker
               fees (~10bps round trip). On liquid majors this is usually a
               losing structure and the backtest should say so.

  MAKER_TAKER  Rest passive on the wide venue; when it fills, immediately take
               on the tight venue. Round-trip fee falls to roughly maker+taker,
               which is where the economics actually work — at the cost of leg
               risk, since the passive fill is probabilistic and the hedge can
               slip. EmpiricalFillModel prices that fill probability.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ..models import Opportunity, OrderState, stable_id
from ..simulation.models import Side
from ..simulation.order_book import OrderBook, float_mirror
from ..simulation.venue_state import VenueState
from . import edge as edge_mod


TAKER_TAKER = "taker_taker"
MAKER_TAKER = "maker_taker"
PROFILES = ("legacy_v0", "perp_perp_maker_taker_v1")
DISPATCH_MODES = ("fill_triggered", "simultaneous")


def validate_maker_lifetime(value: float) -> None:
    """maker_max_age_s is seconds from exchange arrival; 0 disables expiry. Negative or non-finite values are errors, not 'off'."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"ArbConfig.maker_max_age_s must be a finite number >= 0 (0 disables expiry), got {value!r}")


@dataclass
class ArbConfig:
    mode: str = TAKER_TAKER

    # Edge thresholds
    min_net_edge_bps: float = 1.0        # after fees, before slippage
    safety_buffer_bps: float = 0.5       # extra cushion for in-flight drift
    # Quote validity (owner 12 Nov, EMS note 09 Nov section 4; OFF by default, set by profile v1_8): on every book update a RESTING maker quote's net edge is recomputed against the current hedge-venue
    # executable price for the quote's size (VWAP over the depth needed); below the entry threshold minus the hysteresis it is withdrawn (cancelled). Withdrawal only: no repricing (S0 stays off).
    quote_withdraw: bool = False
    quote_withdraw_hysteresis_bps: float = 0.5   # ASSUMED
    # Owner 16 Nov (approved "1 s no-requote after a withdrawal"): a quote withdrawn by validity is not placed again on the same venue and side for this long (ASSUMED 1.0 s in v1_10; 0 = off, bit-identical).
    # Counted (requote_blocked_after_withdraw). Funding-window withdrawals and S0 repricing cancels are not validity withdrawals and start no delay.
    requote_delay_after_withdraw_s: float = 0.0
    # Entry hedge price (owner 13 Nov, edge calibration item 1; default "touch" = every profile up to v1_8 unchanged, "vwap" set by v1_9): "vwap" prices the hedge at the VWAP the hedge venue's book gives for the
    # size the quote will really have (the same walk quote_validity uses, one helper), in the quote price AND the entry edge, so entry and quote_validity give the same net edge for the same book, price and size.
    # expected_hedge_slippage_bps then stays 0 by design: the depth cost is already in the price.
    entry_hedge_price: str = "touch"

    # Gates
    max_book_age_s: float = 0.50
    # The best level we intend to hit must have been confirmed (snapshot, delta
    # at that price, or trade at that price) within this window. The Bybit
    # collector drops most level removals, so an unconfirmed touch is often a
    # level that no longer exists.
    max_touch_age_s: float = 0.30
    max_spread_bps: float = 50.0         # absurd spread => bad data, not an edge
    block_on_toxic: bool = True
    toxic_trade_sign: float = 0.75
    toxic_depth_collapse: float = 0.60

    # Sizing
    max_clip_base: float = 0.0           # 0 => derive from max_position_base
    max_clip_notional: float = 25_000.0
    max_walk_bps: float = 2.0            # how far past touch we will consume
    min_clip_notional: float = 50.0
    depth_utilisation: float = 0.50      # take at most this share of visible depth

    # Inventory
    max_position_base: float = 1.0       # |net base across venues|; used as clip-size and as the denominator for the 2x net ceiling
    max_venue_imbalance_base: float = 0.0  # 0 => 2x max_position_base
    # Opt-in hard ceiling on |net base| across all venues (Task 2b).
    # None (default) keeps the legacy 2× behaviour (net_room = 2× max_position_base).
    # Set to max_position_base for a 1× hard ceiling; set to 2× for the legacy equivalent but explicit.
    max_net_base_hard: float | None = None
    # Opt-in allowance added to max_net_base_hard (or the net_ceiling_multiple ceiling) to give room for a pending fill + pending
    # hedge that have not yet settled. It is a SEPARATE parameter from the ceiling, but what it buys is room: the cap used by
    # _inventory_room (net, and per venue unless max_venue_imbalance_base is set) is ceiling + headroom, so the effective sizing
    # limit is e.g. 1.25 x max_position_base for ceiling 1.0 and headroom 0.25 x max_position_base. Headroom 0 = the bare ceiling.
    fill_headroom_base: float = 0.0
    # False (default, legacy): position limits look at filled inventory only. True: they also assume the worst case for
    # orders that are not in the inventory yet (resting maker remainders, maker legs in flight, hedges in flight),
    # with no netting between them. With maker_max_live_orders > 1 the legacy check can be breached by orders that
    # all fill; see PendingExposure.
    count_pending_exposure: bool = False
    # WP6 — reachable-exposure limits. net_ceiling_multiple: the hard net ceiling is this x max_position_base when max_net_base_hard
    # is None (legacy 2.0; the perp profile asks for 1.0 — DECISION_PENDING: 1x vs fill headroom). Gross limits (None = off): the
    # worst-case long / short base summed over venues, pending orders included when count_pending_exposure is on.
    net_ceiling_multiple: float = 2.0
    max_gross_long_base: float | None = None
    max_gross_short_base: float | None = None
    # Opt-in (Task 2c): when True, orders the strategy has written off (ghost/UNKNOWN) are still counted as potential
    # exposure until the exchange confirms they are cancelled or filled. Requires count_pending_exposure=True.
    # Prevents new positions when an UNKNOWN order is unresolved; needed to stop the ghost scenario exceeding max_net_base_hard.
    count_unknown_exposure: bool = False

    # Opt-in (Task 5): when set to a venue name, all open inventory is marked at that venue's mid rather than each
    # venue's own mid. Eliminates stale-mid distortion when the two venues' books last updated at different times.
    # None (default) preserves the legacy per-venue marking. Typical value: the venue with the more reliable feed.
    mark_inventory_venue: str | None = None
    # Opt-in (Task 5): when common_mid_staleness_s exceeds this threshold the
    # common_timestamp_equity is unreliable (one venue's book is too far behind) and
    # the result falls back to ending_equity with common_mid_staleness_s=inf.
    # Default 1.0 s is tight enough to flag typical feed-lag spikes; set to inf to
    # disable the threshold (report staleness but never reject the mark).
    max_common_staleness_s: float = 1.0

    # Maker-taker
    maker_max_live_orders: int = 1
    maker_max_age_s: float = 0.0         # seconds from exchange arrival until a cancel is requested; 0 = off (rest until filled); negative/NaN raise
    maker_count_inflight: bool = True    # orders still in flight count toward maker_max_live_orders (False = legacy stacking)
    # Which passive direction(s) a maker venue may quote. "bid" (default, the behaviour so far): rest a buy, hedge by selling on
    # the taker venue. "both": also rest a sell (an improved ask) hedged by BUYING on the taker venue; per evaluation the
    # direction with the higher net edge wins. On a perpetual both directions are equally available.
    maker_passive_side: str = "bid"      # "bid" (legacy: passive buy only) | "ask" (passive sell only) | "both" (better net edge wins)
    # Owner 16 Nov (Order 3 B): "off" (the default, every profile) | "reduce_only_quote". While a pair is open (a net position on the maker venue, hedged on the other), ALSO quote the opposite maker side for at most the
    # open size (less what a closing quote already rests for), priced by the same edge formula in the reducing direction (fees, S1 table, VWAP hedge, funding). The hedge that follows a fill closes the other leg and is
    # reduce-only. It never opens risk and never takes a position through flat. Maker-taker mode only. A separate switch, NOT in v1_10.
    close_pairs: str = "off"
    # F05 (owner 20 Nov; all OFF by default, read only with close_pairs on): `close_reservation` True = a closing quote is sized from the OMS's per-pair closable quantity (pair legs less outstanding close
    # reservations, capped by the venue position) and reserves it until it ends; False = the Order 3 B rule (|position| less resting closing quotes). `close_triggers`: what may send a closing quote: "edge" (the
    # Order 3 B rule: the edge formula in the reducing direction; the default) and, each sending the closing quote at the maker touch (ASSUMED; post-only, never aggressive) whatever the edge: "time_stop" (the
    # oldest open pair is older than max_pair_hold_s), "funding" (a funding settlement within funding_window_s + funding_close_lead_s), "inventory_limit" (no inventory room left in the pair's opening direction),
    # "margin_limit" (the A4 margin stop is active), "end_of_session" (UTC second of day at or after end_of_session_utc_s). `close_unfilled_after_s` > 0: a closing quote resting longer is reported once as
    # CLOSE_UNFILLED (nothing aggressive is sent). Every number ASSUMED.
    close_reservation: bool = False
    close_triggers: tuple = ("edge",)
    max_pair_hold_s: float = 0.0
    funding_close_lead_s: float = 0.0
    end_of_session_utc_s: float = -1.0
    close_unfilled_after_s: float = 0.0
    # Owner 21 Nov (item 6 c): which resting CLOSING quotes quote withdrawal may cancel. "all" (the default, every profile; today's rule): every resting primary post-only quote is tested, so a closing
    # quote sent by a non-edge trigger (time_stop, funding, inventory_limit, margin_limit, end_of_session: it rests at the maker touch whatever its edge) fails the edge test at once and is withdrawn and re-sent.
    # "edge_closes_only": a closing quote whose signal's close_trigger is not "edge" is exempt from BOTH the validity withdrawal and the funding-window blanket withdrawal (a funding close fires inside that
    # window); it lives until its order lifetime (maker_max_age_s) and close_unfilled_after_s reports it. Needs close_reservation (the trigger is recorded only then). Changes behaviour: OFF in every profile.
    close_withdraw: str = "all"
    # Phase 3 C4 (owner 22 Nov, build order of the W12 review): the stale-quote rule. "off" (the default, every profile): quote validity withdraws a resting quote only when its re-priced edge falls below the
    # threshold minus the hysteresis, and an edge it cannot measure (no hedge price, stale hedge touch, hedge depth short) keeps the quote. "entry_checks": a resting quote is also withdrawn when a check the ENTRY
    # applies would refuse it now: either book not tradeable (the entry's own _book_problem: not ready, stale, crossed, wide spread, toxic when block_on_toxic), the cross-venue skew above
    # max_cross_venue_skew_s, the hedge touch older than max_touch_age_s, the hedge book unable to fill the remaining quantity, or no hedge price. Same thresholds as the entry (each ASSUMED where the entry's is);
    # no hysteresis on these checks. Needs quote_withdraw. Changes cancels: OFF in every profile until the owner decides on an ON-against-OFF table.
    stale_quote_rule: str = "off"
    # Phase 3 C3 (owner 23 Nov batch): entry refusal on hedge depth. "off" (default, every profile). "refuse_short": an entry whose hedge quantity does not fit inside the hedge cap on the hedge book
    # at the decision (depth within touch -/+ entry_hedge_depth_cap_bps below the quantity, while the book shows a level beyond that price) is refused (reject hedge_depth_short_at_cap); when the
    # visible book ends inside the cap and holds less than the quantity, the depth is UNKNOWN (a captured or best-bid/ask-only book): counted (hedge_depth_unknown_at_cap_admitted) and admitted.
    # "refuse_short_and_unknown": the unknown case is refused too (reject hedge_depth_unknown_at_cap). The size-aware cap never goes past the touch by more than execution.hedge.max_slip_bps, so the
    # check uses that bound (apply_profile copies it into entry_hedge_depth_cap_bps). No synthetic depth: the recorded book only. Changes entries: OFF in every profile.
    entry_hedge_depth_check: str = "off"
    entry_hedge_depth_cap_bps: float = 0.0
    # Step 4 (owner 2 Dec, Option 2 sizing; option2_tier1_holes_30nov PART2_PLAN). Each OFF in every profile:
    #   entry_size_rule  "walk_band" (default, today: 0.5 x the depth within max_walk_bps of the touch) | "hedge_cap": min(visible depth of the whole side, depth_utilisation x the depth within the hedge
    #                    cap's own bound B = touch -/+ entry_hedge_depth_cap_bps (execution.hedge.max_slip_bps, 15 bps ASSUMED), placed on the price grid like the OMS cap). P2 (b): our own unrefilled
    #                    takes are NOT netted at the decision (every sizing record says own_unrefilled_netted false). Needs C3 (entry_hedge_depth_check refuse_short or refuse_short_and_unknown).
    #   edge_size        "pre_participation" (default, today: the edge is walked at the size before the participation cut) | "final" (2b: at the size the quote will have, after participation).
    #   sizing_record    False (default) | True (P3, observation only): each maker-taker signal carries `sizing` (every cap, the binding one, the rule, the bound) and the maker-taker paths count
    #                    clip_binding (depth, inventory, clip, participation), which the EMS path-coverage table reads (until then its maker_* sizing fields are false zeros on maker-taker runs).
    entry_size_rule: str = "walk_band"
    edge_size: str = "pre_participation"
    sizing_record: bool = False
    # clip_binding_counters False (default) | True (coordinator queue item 3, owner 3 Dec): the maker-taker paths count clip_binding (the EMS coverage's maker_* sizing fields) even with
    #                    sizing_record off; the signal carries no sizing. A switch because counting always changes v1_18's coverage file.
    clip_binding_counters: bool = False
    # Part 3 (owner 2 Dec; option2_tier1_holes_30nov PART3_PLAN item 3): book holes before a maker fill. "off" (default, every profile) | "size_to_gap", read from the hedge venue's depth-quality
    # tracker (needs venue_state.depth_quality): H02, a hole at least hole_persistence_s old (1 s, ASSUMED) INSIDE the size the quote needs cuts it to depth_utilisation x the depth before the
    # hole, and a cut below min_clip_notional withholds the quote (reject hole_inside_size); a younger hole is only counted; H01, a hole beyond the needed size or beyond the sizing band is counted,
    # no veto. A gap seen in a feed fault is never a hole; beyond the last captured level the status is NO_GAP_WITHIN_CAPTURE, never a hole (owner 2 Dec). H03 and H04: R1/R2.
    hole_policy: str = "off"
    hole_persistence_s: float = 1.0
    # W7 7.D (owner 17 Nov, profile block `cost_records.estimate_at_decision`): False (every profile up to v1_13) | True: each maker-taker signal carries `estimate`, the pre-trade cost and edge terms
    # the gate used, taken from the same variables (never recomputed). It changes no decision; only the signal row and the primary intent record gain the key.
    estimate_at_decision: bool = False

    # ── Strategy profile (docs/strategy_contract.md) ─────────────────────────
    # "legacy_v0" (default): the edge expressions and gate used by every result before 2026-11-01, kept bit-identical.
    # "perp_perp_maker_taker_v1": one edge function (edge.py) everywhere — taker/taker edge is depth-weighted (VWAP over the
    # levels the size consumes, reference = buy venue mid), and the maker/taker gate uses the CONDITIONAL expected edge
    # (expected hedge price given a fill, hedge slippage, funding/holding, p_fail x loss_fail) instead of the current quote.
    profile: str = "legacy_v0"
    # How the hedge is dispatched in MAKER_TAKER: "fill_triggered" (canonical: the hedge is sent when the maker fill is
    # confirmed, for the filled quantity) or "simultaneous" (the hedge is sent with the maker order; if the maker never fills
    # the hedge is an orphan position, reported as such). Both profiles default to fill_triggered.
    dispatch_mode: str = "fill_triggered"
    # Conditional-edge parameters (perp_perp_maker_taker_v1). Hedge-move: expected move of the hedge venue's executable price
    # between quote time and maker-fill time, conditional on a fill, in bps of the hedge price, signed so that NEGATIVE is
    # adverse for the hedge (a lower bid for a sell hedge, a higher ask for a buy hedge). First estimates come from the replay's
    # own legging_report (hedge_move_bps by side); default 0 = no information yet.
    expected_hedge_move_bps_bid: float = 0.0     # passive bid -> sell hedge
    expected_hedge_move_bps_ask: float = 0.0     # passive ask -> buy hedge
    # S1 (owner 9 Nov): an `edge.AdverseTable` (fitted on market-data labels only) replaces the two numbers above. None = off: the numbers above are used, as in every profile before v1_6. When set it needs a declared
    # tick for the maker venue (the table's depth buckets are in ticks). The object comes from the profile's pinned file (new_backtest.profiles); it is not a profile key and is not part of any dump.
    adverse_table: Any = None
    do_not_quote: Any = None            # S3 (owner 10 Nov): a `DoNotQuoteFilter` (market-data-fitted, pinned by the profile); None = off, same arithmetic as before. Applied at placement, on features read now (the study scored 8 ms before the sweep)
    adverse_horizon_s: float = 1.0               # the table's horizon read as the hedge move in the quote price and the entry rule: the one closest to the hedge arrival delay (v1_6: 0.05 s)
    adverse_requote_horizon_s: float | None = None   # the horizon the repricing rule (S0 `requote_target`) reads; None = the same as adverse_horizon_s (v1_6: 1 s, the markout horizon)
    expected_hedge_slippage_bps: float = 0.0     # hedge VWAP beyond the touch for the clip size
    funding_holding_bps: float = 0.0             # expected funding / holding cost of the hedged pair until it is closed (a constant; the live term below is added to it)
    # Expected funding cost for the expected holding time (owner 13 Nov, edge calibration item 3). OFF by default (0 = the term is exactly the constant above, bit-identical). With funding_expected_holding_s > 0 the term is
    # holding_s x (funding rate per second of the venue we are LONG on - that of the venue we are SHORT on) x 1e4 bps, from the latest predicted rates the derivative stream gave (`observe_funding_rate`); a long pays a positive rate.
    # funding_credit: "floor_zero" (ASSUMED, conservative: a credit never raises the edge) | "allow" (a credit lowers the cost). A missing or stale rate adds 0 and is COUNTED (funding_term_unavailable).
    # The holding time is an owner value (no basis in the data yet: the strategy has no exit for an open pair), so there is no default. The stop-quoting window before a settlement is a separate rule and is NOT BUILT.
    funding_expected_holding_s: float = 0.0
    funding_credit: str = "floor_zero"
    funding_rate_max_age_s: float = 600.0        # ASSUMED: a predicted rate older than this is not used
    # Phase 4 P6 (owner 3 Dec), OFF ("linear" = the term above, unchanged). "settlements": the expected funding cost counts each venue's OWN settlements that fall inside planned_holding_s (ASSUMED),
    # from the instrument's own funding interval and next funding time on the derivative stream: cost = (settlements_long x rate_long - settlements_short x rate_short) x 1e4. funding_expected_holding_s
    # (the fixed 8 h of v1_18) is then not read. A venue with no interval on its tick, no next funding time, or a next time more than one interval old is NOT_EVALUABLE: counted
    # (funding_horizon_not_evaluable) and only the constant is charged, never an 8 h default.
    funding_horizon: str = "linear"
    planned_holding_s: float = 0.0
    # Phase 4 P7 (owner 3 Dec), OFF: record (never act on) every evaluation the funding rules refused: the funding term in the edge (the edge without it, above the constant, would have passed
    # min_net_edge_bps) and the funding window (it refuses before any edge exists: the edge is not computed); labelled COUNTERFACTUAL. Signals the term only shrank are read from their estimates.
    funding_counterfactual: bool = False
    # Funding stop-quoting window (owner 14 Nov): no NEW quote within funding_window_s before a funding timestamp on EITHER venue (the next funding time from the derivative stream); resting quotes are withdrawn when the
    # window starts; quoting resumes once the settlement has passed and the stream shows the next one (funding booked), or funding_window_after_s after the timestamp (ASSUMED 30 s) if it does not. 0 = off (bit-identical).
    # With no next-funding time for a venue the window is NOT EVALUABLE: counted (reject funding_window_not_evaluable), never skipped silently, and nothing is blocked.
    funding_window_s: float = 0.0
    # Participation limit on NEW quotes (E3, owner 13 Nov; risk control, the same rule live and in replay): a new quote's size is capped at participation_max x the public volume printed at its price level on the maker
    # venue over the last participation_window_s. 0 = off (bit-identical). A cap that leaves less than min_clip_notional refuses the quote (reject "participation"); a cap that only shrinks it is counted
    # (participation_size_capped). Hedges are never touched: they keep their depth cap. ASSUMED 10% of the last 60 s in v1_9 (owner to approve).
    participation_max: float = 0.0
    participation_window_s: float = 60.0
    funding_window_after_s: float = 30.0
    # PLACEHOLDER — NOT MEASURED. p_fail = 0.07 is the hedge-failure study's break-even figure, an assumed value. A replay with no
    # injected failures cannot measure a production hedge-failure rate: the zero failures seen in the Jan-2022 replays are only the
    # simulator's own depth misses and say nothing about rejects, outages or disconnects. Sensitivity (0.02 / 0.05 / 0.07 / 0.10)
    # is in perp_mechanics_report.html; calibrate from live or testnet order data before relying on any value.
    p_fail: float = 0.07                         # hedge-failure probability — PLACEHOLDER
    loss_fail_bps: float = 7.8                   # loss per hedge failure in bps of notional (hedge-failure study ~-7.8 bps)

    # Pacing
    min_resignal_gap_s: float = 0.0      # throttle repeat fires on one edge

    # Phase 1 fill-probability gate (MAKER_TAKER only)
    # Set min_fill_prob > 0 to skip quotes where the fitted model predicts a low
    # fill probability.  fill_gate_horizon_s selects which trained horizon to use.
    min_fill_prob: float = 0.0           # 0 = gate disabled
    fill_gate_horizon_s: int = 15
    # WP8: the fill gate's queue feature. Legacy 0.0 = "queue_ahead=0" (the order is scored as if it were at the front, which
    # over-estimates the fill probability and gates too little). > 0: the PRE-PLACEMENT expected queue = the displayed size at the
    # quote price when the level exists, else this floor (the same proxy the fill engine uses for an absent level).
    fill_gate_queue_floor: float = 0.0
    # Stage 4: adverse-selection gate (FillModelV2 only; 1.0 = disabled)
    max_adverse_prob: float = 1.0
    # TTF gate: skip if E[TTF] > max_ttf_s.  Reduces inventory lock-up in slow
    # markets.  0.0 = disabled.  Typical value: 8.0 (seconds).
    max_ttf_s: float = 0.0
    # Cross-venue temporal coherence: reject if the two books' last_update_ts
    # differ by more than this threshold.  Prevents comparing prices that were
    # never simultaneously actionable (e.g. Bybit at T vs Binance at T-490ms).
    # 0.0 = disabled.  Default 0.2 s is half the per-venue max_book_age_s.
    max_cross_venue_skew_s: float = 0.2
    # B7 (15 Oct gap order, DAT07, 3 Dec): which clock the cross-venue skew rule compares. "receive" (default) = each book's local receive time, exactly as before.
    # "exchange_corrected" = each venue's own stamp of its last book event, moved onto the host clock by that venue's measured offset (local minus venue, from the
    # session's server-time probe; 0 until one is measured, counted). A book without an exchange stamp falls back to receive time for that decision, counted.
    cross_venue_skew_clock: str = "receive"
    # v1.1 step 9, opt-in (defaults keep every result unchanged). round_quotes_to_tick: a maker quote is rounded onto the venue's price grid BEFORE the
    # improve-the-touch check and the edge calculation (bids down, asks up), so the edge, the gate and the order that is sent are the same price.
    # venue_ticks = the declared tick per venue ({"bybit": 0.001, ...}), supplied by the runner from the dataset; there is no fallback (a missing tick is an
    # error). A quote that no longer improves the touch once rounded is refused (reject "tick_rounding_no_improve"), it does not join the queue.
    round_quotes_to_tick: bool = False
    venue_ticks: dict = field(default_factory=dict)
    # v1.2 (owner decision B0, 5 Nov), opt-in, needs round_quotes_to_tick. A quote that was inside the spread before rounding and lands ON the touch once rounded joins the back of that
    # level's queue instead of being refused ("tick_rounding_no_improve"), provided the edge recomputed at the rounded price still passes (else reject "tick_rounding_join_no_edge").
    # Counted as "tick_rounding_joined_touch" in the rejects dict (a count of signals, not a reject). A quote rounded BELOW the touch is still refused. Both sides.
    join_touch_on_tick_rounding: bool = False
    # maker_venues: the venues a passive quote may rest on (empty = either, as before). The hedge goes to the other venue.
    maker_venues: tuple = ()
    # EMS and routing order 4 Dec, decision 1 (owner: yes). respect_route_map False (default, every profile up to v1_19: the strategy evaluates every venue pair) | True = with route_map set, a
    # maker venue in the map is evaluated only against its mapped hedge venue and a maker venue not in the map is not quoted (opening and closing quotes); every pair left out is counted
    # (pairs_skipped_off_map, "maker->hedge"). No other change: same edge rule, sizing and placement. route_map: maker venue -> hedge venue in the strategy's venue names, filled by the
    # profile glue from execution.routing.hedge_venue_of (never a profile key of its own); empty = the switch does nothing.
    respect_route_map: bool = False
    route_map: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.cross_venue_skew_clock not in ("receive", "exchange_corrected"):
            raise ValueError("arb.cross_venue_skew_clock must be 'receive' or 'exchange_corrected'")
        validate_maker_lifetime(self.maker_max_age_s)
        if self.requote_delay_after_withdraw_s < 0:
            raise ValueError("arb.requote_delay_after_withdraw_s must be >= 0")
        if self.entry_hedge_price not in ("touch", "vwap"):
            raise ValueError(f"arb.entry_hedge_price must be 'touch' or 'vwap', got {self.entry_hedge_price!r}")
        if self.funding_credit not in ("floor_zero", "allow"):
            raise ValueError(f"arb.funding_credit must be 'floor_zero' or 'allow', got {self.funding_credit!r}")
        if not 0.0 <= self.participation_max <= 1.0 or self.participation_window_s <= 0:
            raise ValueError("arb.participation_max must be in [0, 1] and participation_window_s > 0")
        if self.funding_window_s < 0 or self.funding_window_after_s < 0:
            raise ValueError("arb.funding_window_s and funding_window_after_s must be >= 0")
        if self.funding_expected_holding_s < 0 or self.funding_rate_max_age_s <= 0:
            raise ValueError("arb.funding_expected_holding_s must be >= 0 and funding_rate_max_age_s > 0")
        if self.funding_horizon not in ("linear", "settlements") or self.planned_holding_s < 0:
            raise ValueError(f"arb.funding_horizon must be 'linear' or 'settlements' and planned_holding_s >= 0, got {self.funding_horizon!r}, {self.planned_holding_s!r}")
        if self.funding_horizon == "settlements" and self.planned_holding_s <= 0:
            raise ValueError("arb.funding_horizon settlements needs arb.planned_holding_s > 0 (ASSUMED holding time)")
        if self.entry_hedge_price == "vwap" and self.profile == "legacy_v0":
            raise ValueError("arb.entry_hedge_price 'vwap' needs a non-legacy profile (legacy_v0 stays byte-identical)")


@dataclass
class ArbLeg:
    venue: str
    side: str                # "buy" | "sell"
    qty: float
    limit_price: float
    is_taker: bool
    expected_price: float
    fee_bps: float


@dataclass
class ArbSignal:
    signal_id: int
    ts: float
    buy_venue: str
    sell_venue: str
    qty: float
    gross_edge_bps: float
    fee_bps: float
    net_edge_bps: float
    legs: list[ArbLeg]
    mode: str
    buy_price: float
    sell_price: float
    depth_limited: bool = False
    inventory_limited: bool = False
    # Logged on every signal (perp_perp_maker_taker_v1): the edge if the current opposite quote were locked, and the conditional
    # expected edge the gate used; edge_ref names the reference price of the bps figures.
    naive_edge_bps: float | None = None
    conditional_edge_bps: float | None = None
    edge_ref: str = "buy_ask"
    close_pair: bool = False             # Order 3 B: this signal CLOSES an open pair (a reducing quote; its hedge is reduce-only)
    close_trigger: str | None = None     # F05: why a closing quote was sent ("edge" or a non-edge trigger); None for every opening signal and with the F05 keys off
    estimate: dict | None = None         # W7 7.D: the pre-trade estimate (ArbConfig.estimate_at_decision only; None otherwise and the key is never written)
    sizing: dict | None = None           # Step 4 P3: every sizing cap of a maker-taker signal (ArbConfig.sizing_record only; None otherwise and the key is never written)

    # MAKER_TAKER: the passive leg is legs[0]; the hedge is a taker on the other venue, on the opposite side. For a passive
    # bid (the only direction before maker_passive_side) these equal buy_venue / sell_venue / "sell".
    @property
    def maker_venue(self) -> str:
        return self.legs[0].venue if self.legs else self.buy_venue

    @property
    def hedge_venue(self) -> str:
        return self.sell_venue if self.maker_venue == self.buy_venue else self.buy_venue

    @property
    def hedge_side(self) -> str:
        return "sell" if self.maker_venue == self.buy_venue else "buy"


@dataclass
class PendingExposure:
    """Base quantity (positive magnitudes) per venue that would still be bought / sold if every order that is not in the
    InventoryBook yet executed in full: resting maker remainders, maker legs in flight and hedges in flight."""
    closing: dict[str, float] = field(default_factory=dict)       # Order 3 B: remaining size of resting REDUCING quotes per maker venue (not counted in buys / sells)
    closable: dict[str, float] | None = None                     # F05 (close_reservation only): what a closing quote on each maker venue may close now (the OMS's per-pair closable quantity); None = Order 3 B rule
    oldest_pair_ts: dict[str, float] | None = None               # F05: the opening time (s) of the oldest open pair per maker venue (the time stop)
    buys: dict[str, float] = field(default_factory=dict)
    sells: dict[str, float] = field(default_factory=dict)

    def add(self, venue: str, side: str, qty: float) -> None:
        book = self.buys if side == "buy" else self.sells
        book[venue] = book.get(venue, 0.0) + qty


@dataclass
class InventoryBook:
    """Per-venue base balances, plus the aggregate net position.

    Quote balances are tracked as running cash rather than a hard constraint —
    the binding constraint in practice is base inventory on the sell side.
    """
    base: dict[str, float] = field(default_factory=dict)
    cash: dict[str, float] = field(default_factory=dict)

    def ensure(self, venues: tuple[str, ...]) -> None:
        for v in venues:
            self.base.setdefault(v, 0.0)
            self.cash.setdefault(v, 0.0)

    @property
    def net_base(self) -> float:
        return sum(self.base.values())

    @property
    def total_cash(self) -> float:
        return sum(self.cash.values())

    def apply(self, venue: str, signed_qty: float, cash_delta: float) -> None:
        self.base[venue] = self.base.get(venue, 0.0) + signed_qty
        self.cash[venue] = self.cash.get(venue, 0.0) + cash_delta

    def imbalance(self) -> float:
        """Largest single-venue absolute base position."""
        return max((abs(v) for v in self.base.values()), default=0.0)


class CrossVenueArbStrategy:
    def __init__(
        self,
        pair: str,
        venues: dict[str, Any],      # name -> object with .fees (maker_bps, taker_bps): new_backtest.config.VenueSpec (Phase D move: a typing change, no behaviour)
        config: ArbConfig | None = None,
        fill_model_v1: Any = None,      # new_backtest.fill_model_v1.FillModelV1 (research code stays in new_backtest; the core must not import it)
    ) -> None:
        self.pair = pair
        self.venues = venues
        self.config = config or ArbConfig()
        if self.config.close_pairs not in ("off", "reduce_only_quote"):
            raise ValueError(f"ArbConfig.close_pairs must be 'off' or 'reduce_only_quote', got {self.config.close_pairs!r}")
        if self.config.close_pairs != "off" and self.config.mode != MAKER_TAKER:
            raise ValueError("ArbConfig.close_pairs needs the maker-taker mode")
        if self.config.close_pairs != "off" and not self.config.count_pending_exposure:
            raise ValueError("ArbConfig.close_pairs needs count_pending_exposure (a resting closing quote is read from the pending exposure: without it every evaluation would quote the open size again)")
        bad_triggers = set(self.config.close_triggers) - {"edge", "time_stop", "funding", "inventory_limit", "margin_limit", "end_of_session"}
        if bad_triggers:
            raise ValueError(f"ArbConfig.close_triggers has unknown triggers {sorted(bad_triggers)}")
        if (self.config.close_reservation or tuple(self.config.close_triggers) != ("edge",) or self.config.close_unfilled_after_s) and self.config.close_pairs == "off":
            raise ValueError("ArbConfig.close_reservation, close_triggers and close_unfilled_after_s need close_pairs reduce_only_quote")
        if "time_stop" in self.config.close_triggers and not (self.config.close_reservation and self.config.max_pair_hold_s > 0):
            raise ValueError("the time_stop close trigger needs close_reservation (pair ages) and max_pair_hold_s > 0")
        if "funding" in self.config.close_triggers and not (self.config.funding_window_s > 0 or self.config.funding_close_lead_s > 0):
            raise ValueError("the funding close trigger needs funding_window_s or funding_close_lead_s")
        if "end_of_session" in self.config.close_triggers and not 0 <= self.config.end_of_session_utc_s < 86400:
            raise ValueError("the end_of_session close trigger needs end_of_session_utc_s in [0, 86400)")
        if self.config.close_withdraw not in ("all", "edge_closes_only"):
            raise ValueError(f"ArbConfig.close_withdraw must be 'all' or 'edge_closes_only', got {self.config.close_withdraw!r}")
        if self.config.close_withdraw != "all" and not (self.config.close_pairs == "reduce_only_quote" and self.config.close_reservation):
            raise ValueError("ArbConfig.close_withdraw edge_closes_only needs close_pairs reduce_only_quote and close_reservation (a closing quote's trigger is recorded only with the reservation)")
        if self.config.entry_hedge_depth_check not in ("off", "refuse_short", "refuse_short_and_unknown"):
            raise ValueError(f"ArbConfig.entry_hedge_depth_check must be 'off', 'refuse_short' or 'refuse_short_and_unknown', got {self.config.entry_hedge_depth_check!r}")
        if self.config.entry_hedge_depth_check != "off" and not self.config.entry_hedge_depth_cap_bps > 0:
            raise ValueError("ArbConfig.entry_hedge_depth_check needs entry_hedge_depth_cap_bps > 0 (the hedge cap's bound past the touch; from execution.hedge.max_slip_bps)")
        if self.config.entry_size_rule not in ("walk_band", "hedge_cap"):
            raise ValueError(f"ArbConfig.entry_size_rule must be 'walk_band' or 'hedge_cap', got {self.config.entry_size_rule!r}")
        if self.config.entry_size_rule == "hedge_cap" and self.config.entry_hedge_depth_check == "off":
            raise ValueError("ArbConfig.entry_size_rule hedge_cap needs entry_hedge_depth_check refuse_short or refuse_short_and_unknown (C3: owner 2 Dec)")
        if self.config.hole_policy not in ("off", "size_to_gap"):
            raise ValueError(f"ArbConfig.hole_policy must be 'off' or 'size_to_gap', got {self.config.hole_policy!r}")
        if not self.config.hole_persistence_s > 0:
            raise ValueError("ArbConfig.hole_persistence_s must be > 0")
        if self.config.edge_size not in ("pre_participation", "final"):
            raise ValueError(f"ArbConfig.edge_size must be 'pre_participation' or 'final', got {self.config.edge_size!r}")
        if self.config.stale_quote_rule not in ("off", "entry_checks"):
            raise ValueError(f"ArbConfig.stale_quote_rule must be 'off' or 'entry_checks', got {self.config.stale_quote_rule!r}")
        if self.config.stale_quote_rule != "off" and not self.config.quote_withdraw:
            raise ValueError("ArbConfig.stale_quote_rule entry_checks needs quote_withdraw (it extends quote validity; without it nothing would run)")
        if self.config.maker_passive_side not in ("bid", "ask", "both"):
            raise ValueError(f"ArbConfig.maker_passive_side must be 'bid', 'ask' or 'both', got {self.config.maker_passive_side!r}")
        if self.config.join_touch_on_tick_rounding and not self.config.round_quotes_to_tick:
            raise ValueError("ArbConfig.join_touch_on_tick_rounding needs round_quotes_to_tick")
        if self.config.round_quotes_to_tick:
            missing = [v for v in self.venue_names_cfg(venues) if not (self.config.venue_ticks.get(v, 0.0) > 0.0)]
            if missing:
                raise ValueError(f"ArbConfig.round_quotes_to_tick needs a declared venue_ticks[venue] > 0 for every venue; missing {missing}")
        unknown = [v for v in self.config.maker_venues if v not in venues]
        if unknown:
            raise ValueError(f"ArbConfig.maker_venues {unknown} are not among the venues {sorted(venues)}")
        off = sorted({v for pair in self.config.route_map.items() for v in pair} - set(venues))
        if off:
            raise ValueError(f"ArbConfig.route_map names venues {off} that are not among the venues {sorted(venues)}")
        if self.config.profile not in PROFILES:
            raise ValueError(f"ArbConfig.profile must be one of {PROFILES}, got {self.config.profile!r}")
        if self.config.dispatch_mode not in DISPATCH_MODES:
            raise ValueError(f"ArbConfig.dispatch_mode must be one of {DISPATCH_MODES}, got {self.config.dispatch_mode!r}")
        if not (0.0 <= self.config.p_fail <= 1.0) or self.config.loss_fail_bps < 0.0:
            raise ValueError("ArbConfig.p_fail must be in [0, 1] and loss_fail_bps >= 0")
        self.venue_names = tuple(sorted(venues))
        if self.config.adverse_table is not None:
            missing = [v for v in self.venue_names_cfg(venues) if not (self.config.venue_ticks.get(v, 0.0) > 0.0)]
            if missing:
                raise ValueError(f"ArbConfig.adverse_table needs a declared venue_ticks[venue] > 0 (its depth buckets are in ticks); missing {missing}")
            for name, h in (("adverse_horizon_s", self.config.adverse_horizon_s), ("adverse_requote_horizon_s", self.config.adverse_requote_horizon_s)):
                if h is not None and f"{h:g}" not in {f"{x:g}" for x in self.config.adverse_table.horizons_s}:
                    raise ValueError(f"ArbConfig.{name} {h} is not a horizon of the table {self.config.adverse_table.horizons_s}")
        self._adverse_features = edge_mod.AdverseFeatures() if self.config.adverse_table is not None else None
        self._quote_features = edge_mod.QuoteFeatures() if self.config.do_not_quote is not None else None
        self._adverse_states: dict | None = None
        self._adverse_now = 0.0
        self._ids = itertools.count(1)
        self._last_signal_ts = 0.0
        self.fill_model_v1 = fill_model_v1

        self.clip_binding: dict[str, int] = {"depth": 0, "inventory": 0, "clip": 0}
        self.pairs_skipped_off_map: dict[str, int] = {}    # respect_route_map (4 Dec): "maker->hedge" -> evaluations left out; empty while the switch is off
        self._hole_ctx = None                # Part 3: (states, now) of the maker-taker decision being evaluated, for the edge's size (hole_policy only)
        self.participation_samples: list[tuple] = []                              # observation only: (time, price, size, public volume at the level over the window); filled only when participation_sample_cap > 0
        self.participation_sample_cap = 0
        self.participation_ticks: dict[str, float] = {}                           # venue -> the instrument's own tick (set by the session shim); empty: the strategy's price is looked up as it is
        self._last_part_key = None
        self._funding_interval_unknown: set[str] = set()                           # P6: venues whose last rate tick carried no funding interval
        self.funding_counterfactuals: list[dict] = []                              # P7 (arb.funding_counterfactual, OFF): record only
        self.funding_counterfactuals_dropped = 0
        self._next_funding: dict[str, float] = {}                                   # venue -> the next funding timestamp (seconds) the derivative stream last gave
        self._funding_rates: dict[str, tuple[float, float, float]] = {}       # venue -> (predicted rate per interval, interval seconds, as-of time); fed by observe_funding_rate
        self.rejects: dict[str, int] = {
            "not_ready": 0, "stale": 0, "crossed": 0, "wide_spread": 0,
            "toxic": 0, "no_edge": 0, "stale_touch": 0, "no_depth": 0,
            "inventory": 0, "clip_too_small": 0, "throttled": 0,
            "maker_limit": 0,
            "low_fill_prob": 0,   # Phase 1 gate: P(fill) < min_fill_prob
            "high_adverse_prob": 0,  # Stage 4 gate: P(adverse) > max_adverse_prob
            "slow_ttf": 0,           # TTF gate: E[TTF] > max_ttf_s
            "cross_venue_skew": 0,   # cross-venue coherence: |ts_buy - ts_sell| > max_cross_venue_skew_s
        }
        self._exchange_ts: dict[str, float] = {}                 # B7: feed -> the venue's stamp of its last book event (s); fed only with cross_venue_skew_clock "exchange_corrected"
        self._clock_offset_s: dict[str, float] = {}              # B7: feed -> local minus venue clock (s), from the server-time probe
        self.skew_clock_counts = {"exchange_corrected": 0, "fallback_receive": 0, "offset_unmeasured": 0}
        self.evaluations = 0
        self.signals = 0
        self.best_edge_seen_bps = float("-inf")

    @staticmethod
    def venue_names_cfg(venues) -> list[str]:
        return sorted(venues)

    def _observe_adverse_features(self, books: dict, states: dict, now: float) -> None:
        """S1: keep the quote-time features current (one hedge-mid sample per whole second per venue; the maker venue's print state for the flow). Called first in `evaluate`; a no-op without a table."""
        if self._adverse_features is None:
            return
        self._adverse_states, self._adverse_now = states, now
        for v, b in books.items():
            if b.ready:
                self._adverse_features.on_mid(v, now, b.mid)

    def _observe_quote_features(self, books: dict, now: float) -> None:
        """S3: keep the touch-change clock and the hedge-mid samples of the do-not-quote filter current. A no-op without a filter."""
        if self._quote_features is None:
            return
        for v, b in books.items():
            if b.ready:
                if v in self.config.maker_venues or not self.config.maker_venues:
                    self._quote_features.on_touch(now, b.best_bid, b.best_ask)

    @staticmethod
    def _hedge_of(maker_venue: str, books: dict, hedge_venue: str | None) -> str:
        """K3B phase 2 step 1 (owner 2 Dec): the hedge venue of a maker quote: the one given (the plan's other leg), else the other venue of a two-venue book set (today's rule; with a third venue it
        would be whichever comes first, so every N-venue caller passes it)."""
        return hedge_venue if hedge_venue is not None else next(v for v in books if v != maker_venue)

    def _dnq_skip(self, side: str, quote_px: float, maker_venue: str, books: dict, states: dict, maker_bps: float, taker_bps: float, now: float, hedge_venue: str | None = None) -> bool:
        """S3: True when the do-not-quote filter says to skip this quote: naive edge after fees + the model's predicted hedge move < the filter's threshold. Counts a `dnq` reject (the key exists only once used)."""
        flt = self.config.do_not_quote
        if flt is None:
            return False
        taker_venue = self._hedge_of(maker_venue, books, hedge_venue)
        st = self._quote_features.observe(now, books[maker_venue], books[taker_venue], states[maker_venue])
        if flt.skip(side, edge_mod.QuoteFeatures.vector(side, st, quote_px, maker_bps, taker_bps)):
            self.rejects["dnq"] = self.rejects.get("dnq", 0) + 1
            return True
        return False

    def _hedge_move_bps(self, side: str, maker_venue: str, taker_venue: str, books: dict, quote_px: float | None = None, horizon_s: float | None = None) -> float:
        """The expected hedge-venue move, in bps, for a passive `side` quote on `maker_venue` (the one place it is chosen: the quote price, the entry rule and the repricing rule all read it).
        No table: the profile's number for that side, unchanged. With a table: the move for a quote `quote_px` behind the maker touch (None = at the touch, all sweeps), at the volatility, flow and spread now.
        The quote price itself is built from the all-depth value (quote_px None), then the entry rule reads the value for the depth that price lands on: one pass, no iteration."""
        cfg = self.config
        table = cfg.adverse_table
        if table is None:
            return cfg.expected_hedge_move_bps_bid if side == "bid" else cfg.expected_hedge_move_bps_ask
        maker_book, taker_book = books[maker_venue], books[taker_venue]
        depth = 0
        if quote_px is not None:
            tick = cfg.venue_ticks[maker_venue]
            behind = (maker_book.best_bid - quote_px) if side == "bid" else (quote_px - maker_book.best_ask)
            depth = max(0, int(round(behind / tick)))
        st = (self._adverse_states or {}).get(maker_venue)
        flow = edge_mod.AdverseFeatures.side_flow(st.signed_volume_within(self._adverse_now, 1.0), side) if st is not None else 0.0
        return table.expected_move_reaching_bps(side, quote_depth_ticks=depth, vol_bps=self._adverse_features.vol_bps(taker_venue, taker_book.mid), flow=flow,
                                                spread_bps=maker_book.spread_bps if maker_book.ready else None, horizon_s=cfg.adverse_horizon_s if horizon_s is None else horizon_s)

    def _quote_limit(self, side: str, hedge_px: float, fee_bps: float, move_bps: float | None = None, funding_bps: float | None = None) -> float:
        """The most a passive bid may rest at / the least a passive ask may rest at, from the hedge-venue price `hedge_px` (the one place this is computed:
        first placement and repricing both call it).
        legacy_v0: the naive edge. Other profiles: the quote is built from the EXPECTED hedge price (touch moved by the conditional hedge-move estimate) less
        fees, edge, buffer, expected slippage, funding/holding and p_fail x loss_fail. The required edge is measured against the price we PAY (the hedge)."""
        cfg = self.config
        required_bps = fee_bps + cfg.min_net_edge_bps + cfg.safety_buffer_bps
        funding = cfg.funding_holding_bps if funding_bps is None else funding_bps
        if move_bps is None:
            move_bps = cfg.expected_hedge_move_bps_bid if side == "bid" else cfg.expected_hedge_move_bps_ask
        if side == "bid":
            px = hedge_px * (1.0 - required_bps / 10_000.0)
            if cfg.profile != "legacy_v0":
                extra_bps = cfg.expected_hedge_slippage_bps + funding + cfg.p_fail * cfg.loss_fail_bps
                expected_hedge = hedge_px * (1.0 + move_bps / 10_000.0)
                px = expected_hedge * (1.0 - (required_bps + extra_bps) / 10_000.0)
            return px
        px = hedge_px / (1.0 - required_bps / 10_000.0)
        if cfg.profile != "legacy_v0":
            extra_bps = cfg.expected_hedge_slippage_bps + funding + cfg.p_fail * cfg.loss_fail_bps
            expected_hedge = hedge_px * (1.0 - move_bps / 10_000.0)
            px = expected_hedge / (1.0 - (required_bps + extra_bps) / 10_000.0)
        return px

    def requote_target(self, maker_venue: str, side: str, qty: float, books: dict, now: float, hedge_venue: str | None = None) -> tuple[float | None, str]:
        """S0: where a RESTING passive quote should sit now, by the same edge rule as its first placement, evaluated at the CURRENT hedge-venue price (not the
        maker venue's mid). Returns (price, "ok"), or (None, why): "stale_hedge_touch" (do not act on an old touch), "no_hedge_price", "no_edge" (the edge at the
        current hedge price no longer clears the minimum, or the grid price would not rest). Pure apart from reading the books; it counts no rejects."""
        cfg = self.config
        if cfg.profile == "legacy_v0":
            raise ValueError("requote_target needs a non-legacy profile (conditional edge)")
        taker_venue = self._hedge_of(maker_venue, books, hedge_venue)
        maker_book, taker_book = books[maker_venue], books[taker_venue]
        maker_fees, taker_fees = self.venues[maker_venue].fees, self.venues[taker_venue].fees
        bid = side == "buy"
        hedge_px = taker_book.best_bid if bid else taker_book.best_ask
        if hedge_px <= 0 or not maker_book.ready:
            return None, "no_hedge_price"
        if taker_book.touch_age_s("bid" if bid else "ask", now) > cfg.max_touch_age_s:
            return None, "stale_hedge_touch"
        fee_bps = maker_fees.maker_bps + taker_fees.taker_bps
        rq_h = cfg.adverse_requote_horizon_s                                 # the repricing rule reads its own horizon (None: the entry rule's)
        funding_bps = self._funding_holding_bps(maker_venue, taker_venue, "bid" if bid else "ask", now)
        edge_book, price_px = taker_book, hedge_px
        if cfg.entry_hedge_price == "vwap":                                   # the same walk as entry and quote_validity: the hedge is priced at the VWAP for the quote's remaining size
            edge_book = self._hedge_vwap_view(taker_book, "bid" if bid else "ask", qty)
            if edge_book is None:
                return None, "no_hedge_price"
            price_px = edge_book.best_bid if bid else edge_book.best_ask
        px = self._quote_limit("bid" if bid else "ask", price_px, fee_bps, self._hedge_move_bps("bid" if bid else "ask", maker_venue, taker_venue, books, None, rq_h), funding_bps)
        if cfg.round_quotes_to_tick:
            px = self._quote_to_tick(maker_venue, px, "bid" if bid else "ask")
            tick = cfg.venue_ticks[maker_venue]
            touch_bid, touch_ask = maker_book.best_bid, maker_book.best_ask
            if bid and px >= touch_ask:
                px = round(touch_ask - tick, 10)               # never cross: the post-only rule would reject it
            elif not bid and px <= touch_bid:
                px = round(touch_bid + tick, 10)
        if px <= 0:
            return None, "no_edge"
        er = edge_mod.maker_taker_expected_edge_bps(
            px, "bid" if bid else "ask", edge_book, qty, maker_fees.maker_bps, taker_fees.taker_bps,
            expected_hedge_move_bps=self._hedge_move_bps("bid" if bid else "ask", maker_venue, taker_venue, books, px, rq_h),
            expected_hedge_slippage_bps=cfg.expected_hedge_slippage_bps, funding_holding_bps=funding_bps, p_fail=cfg.p_fail, loss_fail_bps=cfg.loss_fail_bps)
        if er.net_bps - cfg.safety_buffer_bps < cfg.min_net_edge_bps:
            return None, "no_edge"
        return px, "ok"

    def quote_validity(self, maker_venue: str, side: str, price: float, qty: float, books: dict, now: float, states: dict | None = None, hedge_venue: str | None = None) -> tuple[bool, float | None, str]:
        """Quote validity: is a RESTING maker quote (`side` "buy" or "sell", `price`, remaining `qty`) still worth resting? Its net edge is recomputed by the entry rule's own formula (edge.maker_taker_expected_edge_bps,
        the one place an edge is computed) with the hedge priced at the VWAP the hedge venue's book gives for `qty` NOW, and compared with the entry threshold minus `quote_withdraw_hysteresis_bps`.
        Returns (valid, net_bps, why). Valid with a reason when it cannot be measured (stale hedge touch, no price, not enough depth to price the size): with stale_quote_rule off an unmeasurable edge never withdraws a quote.
        C4 (stale_quote_rule entry_checks): the entry's own book, skew, hedge-touch and hedge-depth checks withdraw it (reason "stale_rule:<check>"); `states` (feed name -> VenueState) feeds the toxic check.
        Pure apart from reading the books; it counts no rejects."""
        cfg = self.config
        if cfg.profile == "legacy_v0":
            raise ValueError("quote_validity needs a non-legacy profile (conditional edge)")
        taker_venue = self._hedge_of(maker_venue, books, hedge_venue)
        taker_book = books[taker_venue]
        maker_fees, taker_fees = self.venues[maker_venue].fees, self.venues[taker_venue].fees
        key = "bid" if side == "buy" else "ask"
        hedge_side = "bid" if key == "bid" else "ask"          # a buy quote is hedged by SELLING into the hedge venue's bids; a sell quote by BUYING from its asks
        stale_rule = cfg.stale_quote_rule != "off"              # C4 (owner 22 Nov): off = today's rule, an unmeasurable edge keeps the quote
        if stale_rule:
            for role, venue in (("maker", maker_venue), ("hedge", taker_venue)):
                problem = self._book_problem(books[venue], (states or {}).get(venue), now)
                if problem is not None:
                    return False, None, f"stale_rule:{role}_{problem}"
            if self._cross_venue_skew_exceeded(books[maker_venue], taker_book):
                return False, None, "stale_rule:cross_venue_skew"
        if not taker_book.ready:
            return (False, None, "stale_rule:no_hedge_price") if stale_rule else (True, None, "no_hedge_price")
        if taker_book.touch_age_s(hedge_side, now) > cfg.max_touch_age_s:
            return (False, None, "stale_rule:hedge_touch_stale") if stale_rule else (True, None, "stale_hedge_touch")
        vwap_book = self._hedge_vwap_view(taker_book, hedge_side, qty)
        if vwap_book is None:
            return (False, None, "stale_rule:hedge_depth_short") if stale_rule else (True, None, "hedge_depth_unknown")
        er = edge_mod.maker_taker_expected_edge_bps(
            price, key, vwap_book, qty, maker_fees.maker_bps, taker_fees.taker_bps,
            expected_hedge_move_bps=self._hedge_move_bps(key, maker_venue, taker_venue, books, price, None),
            expected_hedge_slippage_bps=cfg.expected_hedge_slippage_bps, funding_holding_bps=self._funding_holding_bps(maker_venue, taker_venue, key, now), p_fail=cfg.p_fail, loss_fail_bps=cfg.loss_fail_bps)
        if er.net_bps is None:
            return (False, None, "stale_rule:no_hedge_price") if stale_rule else (True, None, "no_hedge_price")
        net = er.net_bps - cfg.safety_buffer_bps
        if net < cfg.min_net_edge_bps - cfg.quote_withdraw_hysteresis_bps:
            return False, net, "edge_below_threshold"
        return True, net, "ok"

    def observe_funding_rate(self, venue: str, rate: float | None, interval_s: float, ts: float, next_funding_ts: float | None = None, interval_known: bool = True) -> None:
        """The latest PREDICTED funding rate of `venue` (a fraction per settlement interval of `interval_s` seconds) from the derivative stream, as of `ts`, and the next funding timestamp (seconds) when the tick has it.
        Never realised funding. A next-funding time later than the one held means the held one has settled: the window of that venue ends."""
        if rate is not None and interval_s > 0:
            self._funding_rates[venue] = (float(rate), float(interval_s), float(ts))
            if not interval_known:
                self._funding_interval_unknown.add(venue)                         # P6: the tick had no interval (the 8 h fallback was used for the rate's per-second form only)
            else:
                self._funding_interval_unknown.discard(venue)
        if next_funding_ts:
            self._next_funding[venue] = float(next_funding_ts)

    def funding_window_state(self, now: float) -> tuple[str, str]:
        """The funding stop-quoting window at `now`: ("off", "") when funding_window_s is 0; ("blocked", venue) when a venue is inside its window (from funding_window_s before its next funding timestamp until the stream shows the
        settlement has passed, at most funding_window_after_s after the timestamp); ("not_evaluable", venue) when a venue has no usable next-funding time (never seen, or the held one is more than funding_window_after_s past
        with no newer one); else ("open", "")."""
        cfg = self.config
        if cfg.funding_window_s <= 0:
            return "off", ""
        unusable = ""
        for venue in self.venue_names:
            t = self._next_funding.get(venue)
            if t is None or now > t + cfg.funding_window_after_s:
                unusable = unusable or venue                                      # never seen, or the held timestamp passed with no newer one: nothing to evaluate against
            elif t - cfg.funding_window_s <= now:
                return "blocked", venue                                           # a stream tick after the settlement moves t to the next timestamp, which ends the window (funding booked)
        return ("not_evaluable", unusable) if unusable else ("open", "")

    def _funding_holding_bps(self, maker_venue: str, taker_venue: str, side: str, now: float) -> float:
        """The funding / holding deduction of the edge in bps: the configured constant, plus (only when funding_expected_holding_s > 0) the expected funding cost of holding the pair for that time. `side` "bid": we buy
        (LONG) on the maker venue and hedge short on the taker venue; "ask": the reverse. Cost = holding_s x (rate per second of the long venue - that of the short venue) x 1e4; a positive value is a cost. A missing or
        stale rate adds 0 and is counted (funding_term_unavailable); funding_credit floor_zero never lets a credit raise the edge. Default settings return the constant exactly."""
        cfg = self.config
        if cfg.funding_horizon == "settlements":
            return self._funding_settlements_bps(maker_venue, taker_venue, side, now)
        if cfg.funding_expected_holding_s <= 0:
            return cfg.funding_holding_bps
        long_v, short_v = (maker_venue, taker_venue) if side == "bid" else (taker_venue, maker_venue)
        rates = []
        for venue in (long_v, short_v):
            got = self._funding_rates.get(venue)
            if got is None or now - got[2] > cfg.funding_rate_max_age_s:
                self.rejects["funding_term_unavailable"] = self.rejects.get("funding_term_unavailable", 0) + 1
                return cfg.funding_holding_bps
            rates.append(got[0] / got[1])
        cost = cfg.funding_expected_holding_s * (rates[0] - rates[1]) * 10_000.0
        if cost < 0 and cfg.funding_credit == "floor_zero":
            cost = 0.0
        return cfg.funding_holding_bps + cost

    FUNDING_COUNTERFACTUAL_MAX = 100_000

    def _note_funding_counterfactual(self, now: float, side: str, maker_venue: str, net_bps: float, funding_bps: float) -> None:
        """P7: an evaluation refused for its edge whose edge WITHOUT the funding term (only the configured constant) would have passed min_net_edge_bps. Record only."""
        cfg = self.config
        alt = net_bps + (funding_bps - cfg.funding_holding_bps)
        if alt < cfg.min_net_edge_bps:
            return                                                                  # the funding term was not what refused it
        self._funding_cf_append({"ts": now, "kind": "refused_by_funding_term", "side": side, "maker_venue": maker_venue, "net_bps": net_bps, "funding_bps": funding_bps,
                                 "funding_constant_bps": cfg.funding_holding_bps, "net_bps_without_funding_term": alt, "min_net_edge_bps": cfg.min_net_edge_bps,
                                 "funding_horizon": cfg.funding_horizon, "label": "COUNTERFACTUAL"})

    def _note_funding_price_counterfactual(self, now: float, side: str, maker_venue: str, limit: float, limit_without: float, touch_bid: float, touch_ask: float, funding_bps: float) -> None:
        """P7: a quote refused because its limit did not improve the touch, where the limit WITHOUT the funding term (only the constant) would have (before any tick rounding). Record only."""
        if not touch_bid < limit_without < touch_ask:
            return
        self._funding_cf_append({"ts": now, "kind": "refused_by_funding_term", "stage": "quote_limit_not_inside_the_touch", "side": side, "maker_venue": maker_venue, "quote_limit": limit,
                                 "quote_limit_without_funding_term": limit_without, "touch_bid": touch_bid, "touch_ask": touch_ask, "funding_bps": funding_bps,
                                 "funding_constant_bps": self.config.funding_holding_bps, "funding_horizon": self.config.funding_horizon, "label": "COUNTERFACTUAL",
                                 "note": "before tick rounding; the edge at the alternative price is not computed here (the quote would rest inside the touch)"})

    def _note_funding_window_counterfactual(self, now: float, venue: str) -> None:
        self._funding_cf_append({"ts": now, "kind": "refused_by_funding_window", "window_venue": venue, "net_bps_without_funding_window": None,
                                 "not_computed_because": "the window refuses before any edge is computed (computing it would mean a second evaluation)", "label": "COUNTERFACTUAL"})

    def _funding_cf_append(self, row: dict) -> None:
        if len(self.funding_counterfactuals) < self.FUNDING_COUNTERFACTUAL_MAX:
            self.funding_counterfactuals.append(row)
        else:
            self.funding_counterfactuals_dropped += 1

    def _funding_settlements_bps(self, maker_venue: str, taker_venue: str, side: str, now: float) -> float:
        """Phase 4 P6 (funding_horizon settlements): the constant plus the funding of each venue's own settlements inside (now, now + planned_holding_s]. The next settlement is the stream's next funding
        time, rolled on by the venue's own interval when it has just passed (at most one interval ago); further ones every interval after it. Missing rate (stale or none): funding_term_unavailable;
        missing interval or next time, or a next time more than one interval old: funding_horizon_not_evaluable (NOT_EVALUABLE); both add 0, never an 8 h default."""
        cfg = self.config
        long_v, short_v = (maker_venue, taker_venue) if side == "bid" else (taker_venue, maker_venue)
        end = now + cfg.planned_holding_s
        costs = []
        for venue in (long_v, short_v):
            got = self._funding_rates.get(venue)
            if got is None or now - got[2] > cfg.funding_rate_max_age_s:
                self.rejects["funding_term_unavailable"] = self.rejects.get("funding_term_unavailable", 0) + 1
                return cfg.funding_holding_bps
            rate, interval = got[0], got[1]
            nxt = self._next_funding.get(venue)
            if venue in self._funding_interval_unknown or interval <= 0 or nxt is None or now - nxt > interval:
                self.rejects["funding_horizon_not_evaluable"] = self.rejects.get("funding_horizon_not_evaluable", 0) + 1
                return cfg.funding_holding_bps
            if nxt <= now:
                nxt += interval * (math.floor((now - nxt) / interval) + 1)
            n = 0 if nxt > end else int(math.floor((end - nxt) / interval + 1e-9)) + 1
            costs.append(n * rate)
        cost = (costs[0] - costs[1]) * 10_000.0
        if cost < 0 and cfg.funding_credit == "floor_zero":
            cost = 0.0
        return cfg.funding_holding_bps + cost

    @staticmethod
    def _hedge_vwap_view(taker_book, side: str, qty: float):
        """THE walk that prices a hedge for `qty` on the hedge venue's book (`side` "bid": the hedge sells into the bids; "ask": it buys from the asks): a one-price stand-in carrying the VWAP, or None when the book cannot
        fill `qty` (or `qty` is not positive). Entry (entry_hedge_price "vwap") and quote_validity both call it, so they cannot disagree about the hedge price."""
        if qty <= 0:
            return None
        walk = taker_book.walk(side, qty)
        if walk.exhausted or walk.filled_qty + 1e-12 < qty or walk.vwap <= 0:
            return None
        return _VwapTouch(walk.vwap)

    def _participation_level(self, state, price: float, now: float, venue: str = "", side: str = "bid") -> tuple[float, float]:
        """(the level price on the venue's own grid, the public volume printed there in the last participation_window_s). Reads only."""
        cfg = self.config
        state.track_level_volume(cfg.participation_window_s)
        tick = self.participation_ticks.get(venue)
        if tick:                                    # the level is the price the ORDER will have on the venue's own grid (a bid rounds down, an ask up): the strategy may quote on a finer grid than the venue prints on
            n = price / tick
            price = round((math.floor(n + 1e-9) if side == "bid" else math.ceil(n - 1e-9)) * tick, 9)
        return price, state.level_volume(price, now, cfg.participation_window_s)

    def _participation_limit(self, state, price: float, now: float, venue: str = "", side: str = "bid", sample: bool = True) -> float | None:
        """participation_max x the public volume printed at the quote's level; None when the limit is off. Counts nothing (the cut, Step 4's 2b and the sizing record read it)."""
        cfg = self.config
        if cfg.participation_max <= 0:
            return None
        return cfg.participation_max * self._participation_level(state, price, now, venue, side)[1]

    def _participation_qty(self, state, price: float, qty: float, now: float, venue: str = "", side: str = "bid") -> tuple[float, bool]:
        """The quote size after the participation limit and whether the limit cut it: participation_max x the public volume printed at `price` on the maker venue in the last participation_window_s. Off (0): unchanged."""
        cfg = self.config
        if cfg.participation_max <= 0:
            return qty, False
        level, seen = self._participation_level(state, price, now, venue, side)
        key = (round(level, 9), int(now))
        if self.participation_sample_cap and key != self._last_part_key and len(self.participation_samples) < self.participation_sample_cap:      # observation only (owner 14 Nov): one row per (price, second) of a candidate that reached this check
            self._last_part_key = key
            self.participation_samples.append((round(now, 3), level, qty, seen))
        limit = self._participation_limit(state, price, now, venue, side)
        if limit >= qty - 1e-12:
            return qty, False
        self.rejects["participation_size_capped"] = self.rejects.get("participation_size_capped", 0) + 1
        return limit, True

    def _entry_quote_qty(self, side: str, price: float, taker_book, hedge_px: float, maker_venue: str, taker_venue: str, inventory, pending, close_cap: float | None = None) -> float:
        """The size a signal at `price` will have: min(tradeable hedge depth, inventory room, max clip), the formula the signal itself uses below. 0 when a limit leaves nothing (the signal then fails its own later
        checks, so the edge is measured at the clip size just as before)."""
        clip = self._max_clip(price)
        depth = self._tradeable_depth(taker_book, side, hedge_px)
        room = close_cap if close_cap is not None else (self._inventory_room(maker_venue, taker_venue, inventory, pending) if side == "bid" else self._inventory_room(taker_venue, maker_venue, inventory, pending))
        if depth <= 0 or room <= 0:
            return clip
        size = min(depth, room, clip)
        if self.config.hole_policy == "size_to_gap" and self._hole_ctx is not None:        # Part 3: the edge's size reads the same hole rule as the signal (counted there, not here)
            states, now = self._hole_ctx
            size = self._hole_size(taker_book, side, size, states.get(taker_venue), now, count=False)
        return size

    def _quote_to_tick(self, venue: str, price: float, side: str) -> float:
        """The quote on the venue's price grid: bids round down, asks up (1e-9 of a tick of float slack)."""
        tick = self.config.venue_ticks[venue]
        n = math.floor(price / tick + 1e-9) if side == "bid" else math.ceil(price / tick - 1e-9)
        return round(n * tick, 10)

    def _maker_allowed(self, venue: str) -> bool:
        return not self.config.maker_venues or venue in self.config.maker_venues

    def _off_route_map(self, maker: str, hedge: str) -> bool:
        """respect_route_map (4 Dec): True = this maker-to-hedge pair is left out (the maker venue is not in the map, or the map names another hedge venue); counted per pair. False when the
        switch is off or the map is empty, and for a maker venue that may not quote anyway (maker_venues), which is left to its own rule and not counted."""
        cfg = self.config
        if not (cfg.respect_route_map and cfg.route_map) or not self._maker_allowed(maker) or cfg.route_map.get(maker) == hedge:
            return False
        key = f"{maker}->{hedge}"
        self.pairs_skipped_off_map[key] = self.pairs_skipped_off_map.get(key, 0) + 1
        return True

    # ── Gates ────────────────────────────────────────────────────────────────

    def _book_problem(self, book: OrderBook, state: VenueState | None, now: float) -> str | None:
        """THE entry's per-book check, in its order: the reject name of the first check the book fails, or None. Counts nothing. The entry (`_venue_tradeable`) and the C4 stale-quote rule both call it,
        so they cannot disagree about a book. With no venue state (a caller that has none) the toxic check is skipped."""
        cfg = self.config
        if not book.ready:
            return "not_ready"
        if book.is_stale(now, cfg.max_book_age_s):
            return "stale"
        if book.is_crossed():
            return "crossed"
        if book.spread_bps > cfg.max_spread_bps:
            return "wide_spread"
        if cfg.block_on_toxic and state is not None and state.is_toxic(book, cfg.toxic_trade_sign, cfg.toxic_depth_collapse):
            return "toxic"
        return None

    def note_exchange_time(self, feed: str, ts_s: float | None) -> None:
        """B7: the venue's own stamp of its last book event (seconds); None/0 = not known."""
        if ts_s:
            self._exchange_ts[feed] = float(ts_s)
        else:
            self._exchange_ts.pop(feed, None)                    # no stamp on the current book: never compare against an older one (falls back to receive, counted)

    def set_venue_clock_offset(self, feed: str, offset_s: float) -> None:
        """B7: local minus venue clock (seconds), from the server-time probe (time_integrity.ClockMeasurement.offset_ns / 1e9)."""
        self._clock_offset_s[feed] = float(offset_s)

    def _cross_venue_skew_exceeded(self, book_a: OrderBook, book_b: OrderBook) -> bool:
        """THE entry's cross-venue coherence check (max_cross_venue_skew_s; 0 = off), shared with the C4 stale-quote rule. B7: with cross_venue_skew_clock "exchange_corrected"
        the two venues' own stamps, each moved onto the host clock by its measured offset, are compared; a missing stamp falls back to receive time (counted)."""
        cfg = self.config
        if cfg.max_cross_venue_skew_s <= 0.0:
            return False
        if getattr(cfg, "cross_venue_skew_clock", "receive") == "exchange_corrected":         # getattr: a config built without the field is "receive"
            ta, tb = self._exchange_ts.get(book_a.venue), self._exchange_ts.get(book_b.venue)
            if ta is not None and tb is not None:
                self.skew_clock_counts["exchange_corrected"] += 1
                if book_a.venue not in self._clock_offset_s or book_b.venue not in self._clock_offset_s:
                    self.skew_clock_counts["offset_unmeasured"] += 1
                ca, cb = ta + self._clock_offset_s.get(book_a.venue, 0.0), tb + self._clock_offset_s.get(book_b.venue, 0.0)
                return abs(ca - cb) > cfg.max_cross_venue_skew_s
            self.skew_clock_counts["fallback_receive"] += 1
        return abs(book_a.last_update_ts - book_b.last_update_ts) > cfg.max_cross_venue_skew_s

    def _venue_tradeable(self, venue: str, book: OrderBook, state: VenueState, now: float) -> bool:
        problem = self._book_problem(book, state, now)
        if problem is not None:
            self.rejects[problem] += 1
            return False
        return True

    # ── Sizing ───────────────────────────────────────────────────────────────

    def _max_clip(self, price: float) -> float:
        cfg = self.config
        clip = cfg.max_clip_base if cfg.max_clip_base > 0 else cfg.max_position_base
        if cfg.max_clip_notional > 0 and price > 0:
            clip = min(clip, cfg.max_clip_notional / price)
        return max(0.0, clip)

    def _band_bound(self, book: OrderBook, side: str, touch: float, bps: float) -> float:
        """Step 4 P1 (B01-1): the bound `bps` past the hedge touch the way the OMS cap places it: Decimal, then on the hedge venue's price grid without loosening (the book's bid side is a sell
        hedge: rounds up; the ask side is a buy hedge: rounds down). The float form touch x (1 - bps/1e4) gave 99.85000000000001 at touch 100.00 and 15 bps and dropped the 99.85 level the OMS cap
        keeps. Without a declared tick the Decimal bound alone (exact where the bound lands on the grid)."""
        from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
        t = Decimal(repr(touch))
        slack = t * Decimal(repr(bps)) / Decimal(10_000)
        bound = t - slack if side == "bid" else t + slack
        tick = self.config.venue_ticks.get(getattr(book, "venue", None) or "", 0.0)
        if tick and tick > 0:
            dt = Decimal(repr(tick))
            bound = (bound / dt).to_integral_value(rounding=ROUND_CEILING if side == "bid" else ROUND_FLOOR) * dt
        return float(bound)

    def _visible_depth(self, book: OrderBook, side: str) -> float:
        return sum(book._bids.values()) if side == "bid" else sum(book._asks.values())

    def _tradeable_depth(self, book: OrderBook, side: str, touch: float) -> float:
        """Depth reachable without walking more than max_walk_bps past the touch (walk_band, today's rule). Step 4 hedge_cap: min(the visible depth of the side, depth_utilisation x the depth within
        the hedge cap's own bound B, placed on the grid as the OMS does (P1)); own unrefilled takes NOT netted (P2 (b))."""
        cfg = self.config
        if touch <= 0:
            return 0.0
        if cfg.entry_size_rule == "hedge_cap":
            inside = book.depth_within(side, self._band_bound(book, side, touch, cfg.entry_hedge_depth_cap_bps))
            return min(self._visible_depth(book, side), cfg.depth_utilisation * inside)
        slack = touch * cfg.max_walk_bps / 10_000.0
        limit = touch + slack if side == "ask" else touch - slack
        return book.depth_within(side, limit) * cfg.depth_utilisation

    def _hole_size(self, book: OrderBook, side: str, needed: float, state, now: float, count: bool = True) -> float:
        """Part 3 item 3 (hole_policy size_to_gap): the size the hedge side's holes leave of `needed`. Reads the depth-quality tracker's record of `side` (the side the hedge consumes). Counts its
        outcome (hole_*) when `count`; the edge's size reads it with count False, so the edge and the signal cannot disagree."""
        cfg = self.config
        g = state.gap_depth(book, side, now) if state is not None else {"status": "NOT_EVALUABLE"}
        status = g.get("status")
        tally = (lambda k: self.rejects.__setitem__(k, self.rejects.get(k, 0) + 1)) if count else (lambda k: None)
        if status == "FEED_FAULT":
            tally("hole_feed_fault_ignored")                  # owner 2 Dec: a gap seen in a feed fault is never a hole
            return needed
        if status != "GAP":
            if status == "NOT_EVALUABLE":
                tally("hole_not_evaluable")
            return needed                                     # NO_GAP_WITHIN_CAPTURE (a truncated capture included): never a hole
        band = cfg.entry_hedge_depth_cap_bps if cfg.entry_size_rule == "hedge_cap" else cfg.max_walk_bps
        if needed <= g["depth"] + 1e-12 or g["distance_bps"] > band:
            tally("hole_beyond_size")                         # H01: no veto
            return needed
        if (g.get("first_gap_age_s") or 0.0) >= cfg.hole_persistence_s:
            tally("hole_inside_size_cut")                     # H02: a persistent hole inside the size
            return min(needed, cfg.depth_utilisation * g["depth"])
        tally("hole_transient_counted")
        return needed

    def _sizing_record(self, side: str, book: OrderBook, touch: float, depth_cap: float, inv_cap: float, close: bool, clip_cap: float, part_limit: float | None, edge_size_base: float | None,
                       qty: float) -> dict:
        """Step 4 P3 (sizing_record only): every cap of a maker-taker signal, the binding one (ties listed) and the rule. Observation only: counted in clip_binding, read by no decision."""
        cfg = self.config
        caps = {"depth": depth_cap, "inventory": inv_cap, "clip": clip_cap}
        if part_limit is not None:
            caps["participation"] = part_limit
        low = min(caps.values())
        binding = sorted(k for k, v in caps.items() if v <= low + 1e-12)
        for k in binding:
            self.clip_binding[k] = self.clip_binding.get(k, 0) + 1
        hedge_cap = cfg.entry_size_rule == "hedge_cap"
        rec = {"side": side, "rule": cfg.entry_size_rule, "band_bps": cfg.entry_hedge_depth_cap_bps if hedge_cap else cfg.max_walk_bps, "hedge_touch": touch, "depth_cap": depth_cap,
               ("close_cap" if close else "inv_cap"): inv_cap, "clip_cap": clip_cap, "participation_limit": part_limit, "binding": binding, "edge_size_base": edge_size_base, "edge_size": cfg.edge_size,
               "qty": qty, "own_unrefilled_netted": False}
        if hedge_cap:
            rec.update({"cap_bound_bps": cfg.entry_hedge_depth_cap_bps, "cap_bound_price": self._band_bound(book, side, touch, cfg.entry_hedge_depth_cap_bps), "visible_depth": self._visible_depth(book, side)})
        return rec

    def _hedge_depth_at_cap(self, book: OrderBook, side: str, qty: float) -> str | None:
        """C3 (owner 23 Nov batch): None when the hedge for `qty` fits inside the cap bound on the hedge book (`side` "bid": the hedge sells into the bids; "ask": it buys from the asks), else
        "short" (the book shows a level past the cap price and the depth inside the cap is below `qty`) or "unknown" (the visible book ends inside the cap with less than `qty`: a captured or
        best-bid/ask-only book cannot say). Counts nothing."""
        is_bid = side == "bid"
        touch = book.best_bid if is_bid else book.best_ask
        if touch <= 0:
            return "unknown"
        cap = self._band_bound(book, side, touch, self.config.entry_hedge_depth_cap_bps)          # Step 4 P1: on the price grid, as the OMS cap (the float form dropped a level that lands on it)
        if book.depth_within(side, cap) + 1e-12 >= qty:
            return None
        prices = book._sorted_bids() if is_bid else book._sorted_asks()
        deepest = prices[-1] if prices else touch
        return "short" if (deepest < cap if is_bid else deepest > cap) else "unknown"

    def _entry_hedge_depth_refused(self, book: OrderBook, side: str, qty: float) -> bool:
        """C3: True (counted as a reject) when the entry must be refused; off: always False and nothing is counted."""
        cfg = self.config
        if cfg.entry_hedge_depth_check == "off":
            return False
        verdict = self._hedge_depth_at_cap(book, side, qty)
        if verdict is None:
            return False
        if verdict == "short" or cfg.entry_hedge_depth_check == "refuse_short_and_unknown":
            key = f"hedge_depth_{verdict}_at_cap"
            self.rejects[key] = self.rejects.get(key, 0) + 1
            return True
        self.rejects["hedge_depth_unknown_at_cap_admitted"] = self.rejects.get("hedge_depth_unknown_at_cap_admitted", 0) + 1     # counted beside the rejects; the entry goes on
        return False

    def _inventory_room(
        self, buy_venue: str, sell_venue: str, inv: InventoryBook, pending: "PendingExposure | None" = None,
    ) -> float:
        """How much we can trade before breaching a position limit.

        Buying on A and selling on B leaves the net flat but moves A's balance up
        and B's down. The binding limits are the per-venue imbalance cap (we
        cannot sell base we do not hold on that venue) and the aggregate net.
        """
        cfg = self.config
        cap = cfg.max_venue_imbalance_base or (cfg.net_ceiling_multiple * cfg.max_position_base + cfg.fill_headroom_base)
        # Hard net ceiling: opt-in (max_net_base_hard), default legacy net_ceiling_multiple (2) × max_position_base.
        # fill_headroom_base adds allowance on top of the effective net ceiling for pending settle.
        if cfg.max_net_base_hard is not None:
            net_ceil = cfg.max_net_base_hard + cfg.fill_headroom_base
        else:
            net_ceil = cfg.max_position_base * cfg.net_ceiling_multiple + cfg.fill_headroom_base
        buy_base, sell_base, net_hi, net_lo = inv.base.get(buy_venue, 0.0), inv.base.get(sell_venue, 0.0), inv.net_base, inv.net_base
        if pending is not None and cfg.count_pending_exposure:
            # Worst case per limit: every pending buy lands on the buy venue, every pending sell on the sell venue,
            # and nothing nets off against anything else.
            buy_base += pending.buys.get(buy_venue, 0.0)
            sell_base -= pending.sells.get(sell_venue, 0.0)
            net_hi += sum(pending.buys.values())
            net_lo -= sum(pending.sells.values())
        buy_room = max(0.0, cap - buy_base)
        sell_room = max(0.0, cap + sell_base)
        net_room = max(0.0, net_ceil - max(abs(net_hi), abs(net_lo)))
        room = min(buy_room, sell_room, net_room)
        # WP6 gross limits: worst case over venues, longs and shorts separately (a clip adds to both: +qty long, +qty short).
        if cfg.max_gross_long_base is not None or cfg.max_gross_short_base is not None:
            longs = sum(max(0.0, b) for b in inv.base.values())
            shorts = sum(max(0.0, -b) for b in inv.base.values())
            if pending is not None and cfg.count_pending_exposure:
                longs += sum(pending.buys.values())
                shorts += sum(pending.sells.values())
            if cfg.max_gross_long_base is not None:
                room = min(room, max(0.0, cfg.max_gross_long_base - longs))
            if cfg.max_gross_short_base is not None:
                room = min(room, max(0.0, cfg.max_gross_short_base - shorts))
        return room

    # ── Evaluation ───────────────────────────────────────────────────────────

    def evaluate(
        self,
        books: dict[str, OrderBook],
        states: dict[str, VenueState],
        inventory: InventoryBook,
        now: float,
        live_maker_orders: int = 0,
        pending: "PendingExposure | None" = None,
    ) -> ArbSignal | None:
        cfg = self.config
        self.evaluations += 1
        self.last_eval_ts = now                       # the time of the evaluation in progress (read by a reject trace: `session_replay.TracedRejects`; no decision reads it)
        self._observe_adverse_features(books, states, now)
        self._observe_quote_features(books, now)

        if cfg.min_resignal_gap_s > 0 and now - self._last_signal_ts < cfg.min_resignal_gap_s:
            self.rejects["throttled"] += 1
            return None

        window, _venue = self.funding_window_state(now)
        if window == "blocked":
            self.rejects["funding_window"] = self.rejects.get("funding_window", 0) + 1
            if cfg.funding_counterfactual:
                self._note_funding_window_counterfactual(now, _venue)               # P7: record only
            return None
        if window == "not_evaluable":
            self.rejects["funding_window_not_evaluable"] = self.rejects.get("funding_window_not_evaluable", 0) + 1      # labelled, nothing blocked

        if cfg.mode == MAKER_TAKER and cfg.close_pairs == "reduce_only_quote":
            close = self._close_pair_signal(books, states, inventory, now, pending)
            if close is not None:
                self.signals += 1
                self._last_signal_ts = now
                return close

        # A7: enforce maker_max_live_orders before even computing the signal.
        if cfg.mode == MAKER_TAKER and live_maker_orders >= cfg.maker_max_live_orders:
            self.rejects["maker_limit"] += 1
            return None

        tradeable = [
            v for v in self.venue_names
            if v in books and self._venue_tradeable(v, books[v], states[v], now)      # three-venue replay (owner 3 Dec): a book hidden by book_gate_rule valid_pair is absent, not tradeable (two venues: always present)
        ]
        if len(tradeable) < 2:
            return None

        best: ArbSignal | None = None
        for buy_venue in tradeable:
            for sell_venue in tradeable:
                if buy_venue == sell_venue:
                    continue
                if cfg.mode == MAKER_TAKER and self._off_route_map(buy_venue, sell_venue):      # maker-taker: the passive quote (bid or ask) rests on buy_venue, the hedge goes to sell_venue
                    continue
                sig = self._evaluate_direction(
                    buy_venue, sell_venue, books, states, inventory, now, pending,
                )
                if sig is not None and (best is None or sig.net_edge_bps > best.net_edge_bps):
                    best = sig

        if best is not None:
            self.signals += 1
            self._last_signal_ts = now
        return best

    def _close_pair_signal(self, books: dict, states: dict, inventory: InventoryBook, now: float, pending: "PendingExposure | None") -> ArbSignal | None:
        """Order 3 B: for each maker venue holding a net position, a REDUCING quote (a sell against a long, a buy against a short) for at most the open size less what a closing quote already rests for,
        by the same edge formula and gates as an opening quote (the signal is the ordinary maker-taker one with the size capped at the open size). None when nothing is open or nothing clears. It counts
        its rejects like any evaluation."""
        cfg = self.config
        tradeable = [v for v in self.venue_names if v in books and self._venue_tradeable(v, books[v], states[v], now)]     # a hidden book (valid_pair) is absent: not tradeable
        if len(tradeable) < 2:
            return None
        best: ArbSignal | None = None
        for maker in tradeable:
            if not self._maker_allowed(maker):
                continue
            position = inventory.base.get(maker, 0.0)
            already = (pending.closing.get(maker, 0.0) if pending is not None else 0.0)
            open_size = abs(position) - already
            if pending is not None and pending.closable is not None:
                open_size = pending.closable.get(maker, 0.0)                     # F05: the OMS's per-pair closable quantity (outstanding reservations already deducted)
            if open_size <= 1e-9:
                continue
            if cfg.respect_route_map and cfg.route_map:                       # 4 Dec: the closing quote's hedge is the mapped venue; a maker venue off the map is not quoted
                taker = cfg.route_map.get(maker)
                if taker is None:
                    self._off_route_map(maker, "*")
                    continue
                if taker not in tradeable:
                    continue
            else:
                taker = next(v for v in tradeable if v != maker)
            evaluate = self._evaluate_maker_taker_ask if position > 0 else self._evaluate_maker_taker
            sig = evaluate(maker, taker, books, states, inventory, now, pending, close_cap=open_size) if "edge" in cfg.close_triggers else None
            if sig is None and tuple(cfg.close_triggers) != ("edge",):
                trigger = self._close_trigger(maker, taker, position, inventory, now, pending)
                if trigger is not None:
                    sig = evaluate(maker, taker, books, states, inventory, now, pending, close_cap=open_size, force_close=trigger)
            if sig is not None and (best is None or sig.net_edge_bps > best.net_edge_bps):
                best = sig
        return best

    margin_limit_active: Any = None      # F05: a callable () -> bool the session sets (the A4 margin stop); None = never active

    def _close_trigger(self, maker: str, taker: str, position: float, inventory: InventoryBook, now: float, pending: "PendingExposure | None") -> str | None:
        """F05 (d): the first active non-edge close trigger for the open pair on `maker`, or None. Each only sends the closing quote at the touch (post-only); nothing aggressive."""
        cfg = self.config
        for trigger in cfg.close_triggers:
            if trigger == "time_stop" and pending is not None and pending.oldest_pair_ts is not None:
                t0 = pending.oldest_pair_ts.get(maker)
                if t0 is not None and now - t0 >= cfg.max_pair_hold_s:
                    return trigger
            elif trigger == "funding":
                lead = cfg.funding_window_s + cfg.funding_close_lead_s
                if any(t is not None and 0 <= t - now <= lead for t in (self._next_funding.get(maker), self._next_funding.get(taker))):
                    return trigger
            elif trigger == "inventory_limit":
                room = self._inventory_room(taker, maker, inventory, pending) if position < 0 else self._inventory_room(maker, taker, inventory, pending)
                if room <= 1e-12:
                    return trigger
            elif trigger == "margin_limit":
                if self.margin_limit_active is not None and self.margin_limit_active():
                    return trigger
            elif trigger == "end_of_session":
                if now % 86400 >= cfg.end_of_session_utc_s:
                    return trigger
        return None

    def _evaluate_direction(
        self,
        buy_venue: str,
        sell_venue: str,
        books: dict[str, OrderBook],
        states: dict[str, VenueState],
        inventory: InventoryBook,
        now: float,
        pending: "PendingExposure | None" = None,
    ) -> ArbSignal | None:
        cfg = self.config
        buy_book, sell_book = books[buy_venue], books[sell_venue]
        buy_fees, sell_fees = self.venues[buy_venue].fees, self.venues[sell_venue].fees

        # Cross-venue temporal coherence: both books must have been updated
        # within max_cross_venue_skew_s of each other.  Without this gate a
        # stale Binance book (T-490ms) is compared against a fresh Bybit book
        # (T), giving a spread that was never simultaneously actionable.
        if self._cross_venue_skew_exceeded(buy_book, sell_book):
            self.rejects["cross_venue_skew"] += 1
            return None

        if cfg.mode == MAKER_TAKER:
            if cfg.maker_passive_side == "ask":                       # passive sell on the maker venue only, hedge buys
                return self._evaluate_maker_taker_ask(buy_venue, sell_venue, books, states, inventory, now, pending)
            bid = self._evaluate_maker_taker(
                buy_venue, sell_venue, books, states, inventory, now, pending,
            )
            if cfg.maker_passive_side != "both":
                return bid
            ask = self._evaluate_maker_taker_ask(buy_venue, sell_venue, books, states, inventory, now, pending)
            if bid is None or (ask is not None and ask.net_edge_bps > bid.net_edge_bps):
                return ask
            return bid

        buy_px = buy_book.best_ask      # we lift the offer
        sell_px = sell_book.best_bid    # we hit the bid
        if buy_px <= 0 or sell_px <= 0:
            return None

        fee_bps = buy_fees.taker_bps + sell_fees.taker_bps
        naive_bps = cond_bps = None
        edge_ref = "buy_ask"
        if cfg.profile == "legacy_v0":
            gross_bps, _ = edge_mod.legacy_taker_taker_edge_bps(buy_px, sell_px, buy_fees.taker_bps, sell_fees.taker_bps)
        else:
            # perp_perp_maker_taker_v1: depth-weighted over the levels the clip consumes, reference = buy venue mid.
            probe = min(self._max_clip(buy_px), self._tradeable_depth(buy_book, "ask", buy_px), self._tradeable_depth(sell_book, "bid", sell_px))
            er = edge_mod.taker_taker_edge_bps(buy_book, sell_book, max(probe, 1e-12), buy_fees.taker_bps, sell_fees.taker_bps)
            if er.status != edge_mod.OK:
                self.rejects["no_depth" if er.status == edge_mod.INSUFFICIENT_DEPTH else "not_ready"] += 1
                return None
            gross_bps, edge_ref = er.gross_bps, er.ref_name
            naive_bps, _ = edge_mod.legacy_taker_taker_edge_bps(buy_px, sell_px, buy_fees.taker_bps, sell_fees.taker_bps)
            cond_bps = er.net_bps - cfg.safety_buffer_bps
        net_bps = gross_bps - fee_bps - cfg.safety_buffer_bps
        self.best_edge_seen_bps = max(self.best_edge_seen_bps, net_bps)

        if net_bps < cfg.min_net_edge_bps:
            self.rejects["no_edge"] += 1
            return None

        # Only after the edge check, so this counts phantom-touch edges
        # specifically rather than every quiet moment.
        if (buy_book.touch_age_s("ask", now) > cfg.max_touch_age_s
                or sell_book.touch_age_s("bid", now) > cfg.max_touch_age_s):
            self.rejects["stale_touch"] += 1
            return None

        buy_depth = self._tradeable_depth(buy_book, "ask", buy_px)
        sell_depth = self._tradeable_depth(sell_book, "bid", sell_px)
        depth_cap = min(buy_depth, sell_depth)
        if depth_cap <= 0:
            self.rejects["no_depth"] += 1
            return None

        inv_cap = self._inventory_room(buy_venue, sell_venue, inventory, pending)
        if inv_cap <= 0:
            self.rejects["inventory"] += 1
            return None

        clip_cap = self._max_clip(buy_px)
        qty = min(depth_cap, inv_cap, clip_cap)
        if qty * buy_px < cfg.min_clip_notional:
            self.rejects["clip_too_small"] += 1
            return None
        which = "depth" if depth_cap < min(inv_cap, clip_cap) else "inventory" if inv_cap < min(depth_cap, clip_cap) else "clip"      # which cap sized this signal (owner 12 Nov, the EMS path coverage table); a counter read by nothing else
        self.clip_binding[which] = self.clip_binding.get(which, 0) + 1

        # Limit prices bound how far the book may move during flight before we
        # decline the fill. Without them the sim would fill at any price and
        # report slippage as profit.
        slack_buy = buy_px * cfg.max_walk_bps / 10_000.0
        slack_sell = sell_px * cfg.max_walk_bps / 10_000.0

        return ArbSignal(
            signal_id=next(self._ids), ts=now,
            buy_venue=buy_venue, sell_venue=sell_venue, qty=qty,
            gross_edge_bps=gross_bps, fee_bps=fee_bps, net_edge_bps=net_bps,
            mode=TAKER_TAKER, buy_price=buy_px, sell_price=sell_px,
            depth_limited=qty >= depth_cap - 1e-12,
            inventory_limited=qty >= inv_cap - 1e-12,
            naive_edge_bps=naive_bps, conditional_edge_bps=cond_bps, edge_ref=edge_ref,
            legs=[
                ArbLeg(buy_venue, "buy", qty, buy_px + slack_buy, True, buy_px, buy_fees.taker_bps),
                ArbLeg(sell_venue, "sell", qty, sell_px - slack_sell, True, sell_px, sell_fees.taker_bps),
            ],
        )

    def _gate_queue(self, book: OrderBook, side: str, price: float) -> float:
        """WP8: pre-placement expected queue for the fill gate (0.0 = legacy front-of-queue assumption)."""
        if self.config.fill_gate_queue_floor <= 0.0:
            return 0.0
        shown = book.level_size(side, price)
        return shown if shown > 0.0 else self.config.fill_gate_queue_floor

    def _evaluate_maker_taker(
        self,
        maker_venue: str,
        taker_venue: str,
        books: dict[str, OrderBook],
        states: dict[str, VenueState],
        inventory: InventoryBook,
        now: float,
        pending: "PendingExposure | None" = None,
        close_cap: float | None = None,
        force_close: str | None = None,
    ) -> ArbSignal | None:
        """Rest a passive bid on maker_venue, hedge by selling on taker_venue. `close_cap` (Order 3 B only): the open size this bid may CLOSE (a short on the maker venue): it sizes the quote instead of the inventory room."""
        cfg = self.config
        self._hole_ctx = (states, now) if cfg.hole_policy == "size_to_gap" else None
        if not self._maker_allowed(maker_venue):
            return None
        maker_book, taker_book = books[maker_venue], books[taker_venue]
        maker_fees, taker_fees = self.venues[maker_venue].fees, self.venues[taker_venue].fees

        hedge_px = taker_book.best_bid
        if hedge_px <= 0 or not maker_book.ready:
            return None

        fee_bps = maker_fees.maker_bps + taker_fees.taker_bps
        vwap_entry = cfg.profile != "legacy_v0" and cfg.entry_hedge_price == "vwap"      # owner 13 Nov: the hedge is priced at the VWAP for the quote's size (quote price and edge), not at the touch
        price_px = hedge_px
        if vwap_entry:
            est_view = self._hedge_vwap_view(taker_book, "bid", self._entry_quote_qty("bid", hedge_px, taker_book, hedge_px, maker_venue, taker_venue, inventory, pending, close_cap))
            if est_view is None:
                self.rejects["no_depth"] += 1
                return None
            price_px = est_view.best_bid
        funding_bps = self._funding_holding_bps(maker_venue, taker_venue, "bid", now)
        move_bid = self._hedge_move_bps("bid", maker_venue, taker_venue, books)
        max_bid = self._quote_limit("bid", price_px, fee_bps, move_bid, funding_bps)

        # Must be a real improvement on the maker venue's book, and never cross it.
        touch_bid, touch_ask = maker_book.best_bid, maker_book.best_ask
        joins_touch = False
        if force_close is not None:
            max_bid, joins_touch = touch_bid, True                          # F05 (d): a non-edge close rests at the touch (ASSUMED), whatever the edge
        elif cfg.round_quotes_to_tick:
            was_ok = touch_bid < max_bid < touch_ask
            max_bid = self._quote_to_tick(maker_venue, max_bid, "bid")
            on_touch = abs(max_bid - touch_bid) < 1e-6 * cfg.venue_ticks[maker_venue]
            if on_touch:
                max_bid = touch_bid
            if was_ok and not touch_bid < max_bid < touch_ask:
                if cfg.join_touch_on_tick_rounding and on_touch:
                    joins_touch = True                              # rests at the back of the touch level; the edge below is computed at this price
                else:
                    self.rejects["tick_rounding_no_improve"] = self.rejects.get("tick_rounding_no_improve", 0) + 1
                    return None
        if not joins_touch and (max_bid <= touch_bid or max_bid >= touch_ask):
            if cfg.funding_counterfactual and force_close is None:                # P7: record only
                self._note_funding_price_counterfactual(now, "bid", maker_venue, max_bid, self._quote_limit("bid", price_px, fee_bps, move_bid, cfg.funding_holding_bps), touch_bid, touch_ask, funding_bps)
            self.rejects["no_edge"] += 1
            return None

        gross_bps, _ = edge_mod.legacy_maker_bid_edge_bps(hedge_px, max_bid, fee_bps)
        net_bps = gross_bps - fee_bps - cfg.safety_buffer_bps
        naive_bps = cond_bps = None
        est_inputs = None
        edge_ref = "maker_price"
        if cfg.profile != "legacy_v0":
            # perp_perp_maker_taker_v1: the gate uses the conditional expected edge; the naive one is logged beside it.
            edge_book, edge_qty = taker_book, self._max_clip(max_bid)
            if vwap_entry:
                edge_qty = self._entry_quote_qty("bid", max_bid, taker_book, hedge_px, maker_venue, taker_venue, inventory, pending, close_cap)       # the size the signal will have, walked once: the same walk quote_validity uses
                if cfg.edge_size == "final":                                                  # Step 4 2b (owner 2 Dec, OFF): the edge at the size the quote will have, after the participation cut
                    part = self._participation_limit(states[maker_venue], max_bid, now, maker_venue, "bid", sample=False)
                    if part is not None and part < edge_qty:
                        edge_qty = part
                edge_book = self._hedge_vwap_view(taker_book, "bid", edge_qty)
                if edge_book is None:
                    self.rejects["no_depth"] += 1
                    return None
            er = edge_mod.maker_taker_expected_edge_bps(
                max_bid, "bid", edge_book, edge_qty, maker_fees.maker_bps, taker_fees.taker_bps,
                expected_hedge_move_bps=self._hedge_move_bps("bid", maker_venue, taker_venue, books, max_bid), expected_hedge_slippage_bps=cfg.expected_hedge_slippage_bps,
                funding_holding_bps=funding_bps, p_fail=cfg.p_fail, loss_fail_bps=cfg.loss_fail_bps)
            naive_bps, cond_bps, edge_ref = er.naive_bps, er.net_bps - cfg.safety_buffer_bps, er.ref_name
            net_bps = cond_bps
            est_inputs = (er, edge_book, edge_qty)
        if force_close is None:
            self.best_edge_seen_bps = max(self.best_edge_seen_bps, net_bps)
        if cfg.funding_counterfactual and force_close is None and net_bps < cfg.min_net_edge_bps:
            self._note_funding_counterfactual(now, "bid", maker_venue, net_bps, funding_bps)      # P7: record only, the decision below is unchanged
        if net_bps < cfg.min_net_edge_bps and force_close is None:
            if joins_touch:
                self.rejects["tick_rounding_join_no_edge"] = self.rejects.get("tick_rounding_join_no_edge", 0) + 1
            else:
                self.rejects["no_edge"] += 1
            return None

        if taker_book.touch_age_s("bid", now) > cfg.max_touch_age_s:
            self.rejects["stale_touch"] += 1
            return None

        hedge_depth = self._tradeable_depth(taker_book, "bid", hedge_px)
        if hedge_depth <= 0:
            self.rejects["no_depth"] += 1
            return None

        inv_cap = close_cap if close_cap is not None else self._inventory_room(maker_venue, taker_venue, inventory, pending)
        if inv_cap <= 0:
            self.rejects["inventory"] += 1
            return None

        qty = min(hedge_depth, inv_cap, self._max_clip(max_bid))
        if cfg.hole_policy == "size_to_gap":                                         # Part 3 (owner 2 Dec, OFF): book holes on the hedge side before a maker fill
            needed = qty
            qty = self._hole_size(taker_book, "bid", qty, states.get(taker_venue), now)
            if qty < needed - 1e-12 and qty * max_bid < cfg.min_clip_notional:
                self.rejects["hole_inside_size"] = self.rejects.get("hole_inside_size", 0) + 1
                return None
        qty, part_cut = self._participation_qty(states[maker_venue], max_bid, qty, now, maker_venue, "bid")
        sizing = self._sizing_record("bid", taker_book, hedge_px, hedge_depth, inv_cap, close_cap is not None, self._max_clip(max_bid),
                                     self._participation_limit(states[maker_venue], max_bid, now, maker_venue, "bid", sample=False), est_inputs[2] if est_inputs else None, qty) if (cfg.sizing_record or cfg.clip_binding_counters) else None
        if not cfg.sizing_record:
            sizing = None                                          # clip_binding_counters only: counted, no record on the signal
        if qty * max_bid < cfg.min_clip_notional:
            self.rejects["participation" if part_cut else "clip_too_small"] = self.rejects.get("participation" if part_cut else "clip_too_small", 0) + 1
            return None
        if self._entry_hedge_depth_refused(taker_book, "bid", qty):                   # C3: off in every profile
            return None
        if self._dnq_skip("bid", max_bid, maker_venue, books, states, maker_fees.maker_bps, taker_fees.taker_bps, now, hedge_venue=taker_venue):
            return None

        # Fill-probability gate (Phase 1) + adverse-selection gate (Stage 4) ──
        # queue_ahead=0: order not yet placed; biases toward over-estimating
        # fill probability (conservative — gates fewer signals than reality).
        # relative_to_touch_ticks=0: tick_size unavailable at gate time; actual
        # value at placement is -1 (one tick inside the touch), so the gate
        # slightly over-estimates fill probability for improve-by-1 quotes.
        if (cfg.min_fill_prob > 0.0
                and self.fill_model_v1 is not None
                and self.fill_model_v1.horizon_s == cfg.fill_gate_horizon_s):
            ms = states[maker_venue]
            mb = books[maker_venue]
            top_depth = mb.best_bid_size + mb.best_ask_size
            feat = dict(
                queue_ahead=self._gate_queue(mb, "bid", max_bid),
                local_depth=top_depth,
                local_depth_baseline=ms.top_depth_baseline,
                spread_pct=mb.spread_bps / 100.0,
                short_vol=ms.short_vol,
                trade_count=ms.trade_rate,
                trade_sign=ms.trade_sign,
                regime_bucket=ms.last_regime.bucket.value,
            )
            model = self.fill_model_v1
            if hasattr(model, "predict_ttf"):
                pred = model.predict_ttf(**feat)
                p_fill = pred.p_fill
                if cfg.max_adverse_prob < 1.0 and pred.p_adverse > cfg.max_adverse_prob:
                    self.rejects["high_adverse_prob"] += 1
                    return None
                if cfg.max_ttf_s > 0.0 and pred.e_ttf > cfg.max_ttf_s:
                    self.rejects["slow_ttf"] += 1
                    return None
            else:
                p_fill = model.predict(**feat)
            if p_fill < cfg.min_fill_prob:
                self.rejects["low_fill_prob"] += 1
                return None

        if joins_touch and force_close is None:
            self.rejects["tick_rounding_joined_touch"] = self.rejects.get("tick_rounding_joined_touch", 0) + 1
        slack = hedge_px * cfg.max_walk_bps / 10_000.0
        return ArbSignal(
            signal_id=next(self._ids), ts=now,
            buy_venue=maker_venue, sell_venue=taker_venue, qty=qty,
            gross_edge_bps=gross_bps, fee_bps=fee_bps, net_edge_bps=net_bps,
            mode=MAKER_TAKER, buy_price=max_bid, sell_price=hedge_px,
            depth_limited=qty >= hedge_depth - 1e-12,
            inventory_limited=qty >= inv_cap - 1e-12,
            naive_edge_bps=naive_bps, conditional_edge_bps=cond_bps, edge_ref=edge_ref, close_pair=close_cap is not None,
            close_trigger=(force_close or "edge") if close_cap is not None and self.config.close_reservation else None,
            estimate=self._decision_estimate("bid", est_inputs, maker_book, hedge_px, max_bid, gross_bps, net_bps, vwap_entry) if cfg.estimate_at_decision else None,
            sizing=sizing,
            legs=[
                # Passive leg only. The hedge is fired on fill, not now — firing
                # it up front would be a naked short against a maybe-fill.
                ArbLeg(maker_venue, "buy", qty, max_bid, False, max_bid, maker_fees.maker_bps),
            ],
        )

    def _evaluate_maker_taker_ask(
        self,
        maker_venue: str,
        taker_venue: str,
        books: dict[str, OrderBook],
        states: dict[str, VenueState],
        inventory: InventoryBook,
        now: float,
        pending: "PendingExposure | None" = None,
        close_cap: float | None = None,
        force_close: str | None = None,
    ) -> ArbSignal | None:
        """Rest a passive ask on maker_venue, hedge by buying on taker_venue (mirror of _evaluate_maker_taker). `close_cap` (Order 3 B only): the open size this ask may CLOSE (a long on the maker venue)."""
        cfg = self.config
        self._hole_ctx = (states, now) if cfg.hole_policy == "size_to_gap" else None
        if not self._maker_allowed(maker_venue):
            return None
        maker_book, taker_book = books[maker_venue], books[taker_venue]
        maker_fees, taker_fees = self.venues[maker_venue].fees, self.venues[taker_venue].fees

        hedge_px = taker_book.best_ask
        if hedge_px <= 0 or not maker_book.ready:
            return None

        fee_bps = maker_fees.maker_bps + taker_fees.taker_bps
        vwap_entry = cfg.profile != "legacy_v0" and cfg.entry_hedge_price == "vwap"      # owner 13 Nov: see the bid path
        price_px = hedge_px
        if vwap_entry:
            est_view = self._hedge_vwap_view(taker_book, "ask", self._entry_quote_qty("ask", hedge_px, taker_book, hedge_px, maker_venue, taker_venue, inventory, pending, close_cap))
            if est_view is None:
                self.rejects["no_depth"] += 1
                return None
            price_px = est_view.best_ask
        funding_bps = self._funding_holding_bps(maker_venue, taker_venue, "ask", now)
        move_ask = self._hedge_move_bps("ask", maker_venue, taker_venue, books)
        min_ask = self._quote_limit("ask", price_px, fee_bps, move_ask, funding_bps)

        touch_bid, touch_ask = maker_book.best_bid, maker_book.best_ask
        joins_touch = False
        if force_close is not None:
            min_ask, joins_touch = touch_ask, True                          # F05 (d): a non-edge close rests at the touch (ASSUMED), whatever the edge
        elif cfg.round_quotes_to_tick:
            was_ok = touch_bid < min_ask < touch_ask
            min_ask = self._quote_to_tick(maker_venue, min_ask, "ask")
            on_touch = abs(min_ask - touch_ask) < 1e-6 * cfg.venue_ticks[maker_venue]
            if on_touch:
                min_ask = touch_ask
            if was_ok and not touch_bid < min_ask < touch_ask:
                if cfg.join_touch_on_tick_rounding and on_touch:
                    joins_touch = True
                else:
                    self.rejects["tick_rounding_no_improve"] = self.rejects.get("tick_rounding_no_improve", 0) + 1
                    return None
        if not joins_touch and (min_ask >= touch_ask or min_ask <= touch_bid):
            if cfg.funding_counterfactual and force_close is None:                # P7: record only
                self._note_funding_price_counterfactual(now, "ask", maker_venue, min_ask, self._quote_limit("ask", price_px, fee_bps, move_ask, cfg.funding_holding_bps), touch_bid, touch_ask, funding_bps)
            self.rejects["no_edge"] += 1
            return None

        gross_bps, _ = edge_mod.legacy_maker_ask_edge_bps(min_ask, hedge_px, fee_bps)
        net_bps = gross_bps - fee_bps - cfg.safety_buffer_bps
        naive_bps = cond_bps = None
        est_inputs = None
        edge_ref = "hedge_price"
        if cfg.profile != "legacy_v0":
            edge_book, edge_qty = taker_book, self._max_clip(min_ask)
            if vwap_entry:
                edge_qty = self._entry_quote_qty("ask", min_ask, taker_book, hedge_px, maker_venue, taker_venue, inventory, pending, close_cap)
                if cfg.edge_size == "final":                                                  # Step 4 2b (owner 2 Dec, OFF): the edge at the size the quote will have, after the participation cut
                    part = self._participation_limit(states[maker_venue], min_ask, now, maker_venue, "ask", sample=False)
                    if part is not None and part < edge_qty:
                        edge_qty = part
                edge_book = self._hedge_vwap_view(taker_book, "ask", edge_qty)
                if edge_book is None:
                    self.rejects["no_depth"] += 1
                    return None
            er = edge_mod.maker_taker_expected_edge_bps(
                min_ask, "ask", edge_book, edge_qty, maker_fees.maker_bps, taker_fees.taker_bps,
                expected_hedge_move_bps=self._hedge_move_bps("ask", maker_venue, taker_venue, books, min_ask), expected_hedge_slippage_bps=cfg.expected_hedge_slippage_bps,
                funding_holding_bps=funding_bps, p_fail=cfg.p_fail, loss_fail_bps=cfg.loss_fail_bps)
            naive_bps, cond_bps, edge_ref = er.naive_bps, er.net_bps - cfg.safety_buffer_bps, er.ref_name
            net_bps = cond_bps
            est_inputs = (er, edge_book, edge_qty)
        if force_close is None:
            self.best_edge_seen_bps = max(self.best_edge_seen_bps, net_bps)
        if cfg.funding_counterfactual and force_close is None and net_bps < cfg.min_net_edge_bps:
            self._note_funding_counterfactual(now, "ask", maker_venue, net_bps, funding_bps)      # P7: record only, the decision below is unchanged
        if net_bps < cfg.min_net_edge_bps and force_close is None:
            if joins_touch:
                self.rejects["tick_rounding_join_no_edge"] = self.rejects.get("tick_rounding_join_no_edge", 0) + 1
            else:
                self.rejects["no_edge"] += 1
            return None

        if taker_book.touch_age_s("ask", now) > cfg.max_touch_age_s:
            self.rejects["stale_touch"] += 1
            return None

        hedge_depth = self._tradeable_depth(taker_book, "ask", hedge_px)
        if hedge_depth <= 0:
            self.rejects["no_depth"] += 1
            return None

        inv_cap = close_cap if close_cap is not None else self._inventory_room(taker_venue, maker_venue, inventory, pending)   # we buy on the taker venue, sell on the maker venue
        if inv_cap <= 0:
            self.rejects["inventory"] += 1
            return None

        qty = min(hedge_depth, inv_cap, self._max_clip(min_ask))
        if cfg.hole_policy == "size_to_gap":                                         # Part 3 (owner 2 Dec, OFF): book holes on the hedge side before a maker fill
            needed = qty
            qty = self._hole_size(taker_book, "ask", qty, states.get(taker_venue), now)
            if qty < needed - 1e-12 and qty * min_ask < cfg.min_clip_notional:
                self.rejects["hole_inside_size"] = self.rejects.get("hole_inside_size", 0) + 1
                return None
        qty, part_cut = self._participation_qty(states[maker_venue], min_ask, qty, now, maker_venue, "ask")
        sizing = self._sizing_record("ask", taker_book, hedge_px, hedge_depth, inv_cap, close_cap is not None, self._max_clip(min_ask),
                                     self._participation_limit(states[maker_venue], min_ask, now, maker_venue, "ask", sample=False), est_inputs[2] if est_inputs else None, qty) if (cfg.sizing_record or cfg.clip_binding_counters) else None
        if not cfg.sizing_record:
            sizing = None                                          # clip_binding_counters only: counted, no record on the signal
        if qty * min_ask < cfg.min_clip_notional:
            self.rejects["participation" if part_cut else "clip_too_small"] = self.rejects.get("participation" if part_cut else "clip_too_small", 0) + 1
            return None
        if self._entry_hedge_depth_refused(taker_book, "ask", qty):                   # C3: off in every profile (a passive sell is hedged by buying the hedge venue's asks)
            return None
        if self._dnq_skip("ask", min_ask, maker_venue, books, states, maker_fees.maker_bps, taker_fees.taker_bps, now, hedge_venue=taker_venue):
            return None

        if (cfg.min_fill_prob > 0.0
                and self.fill_model_v1 is not None
                and self.fill_model_v1.horizon_s == cfg.fill_gate_horizon_s):
            ms = states[maker_venue]
            mb = books[maker_venue]
            feat = dict(
                queue_ahead=self._gate_queue(mb, "ask", min_ask), local_depth=mb.best_bid_size + mb.best_ask_size, local_depth_baseline=ms.top_depth_baseline,
                spread_pct=mb.spread_bps / 100.0, short_vol=ms.short_vol, trade_count=ms.trade_rate, trade_sign=ms.trade_sign,
                regime_bucket=ms.last_regime.bucket.value,
            )
            model = self.fill_model_v1
            if hasattr(model, "predict_ttf"):
                pred = model.predict_ttf(**feat)
                p_fill = pred.p_fill
                if cfg.max_adverse_prob < 1.0 and pred.p_adverse > cfg.max_adverse_prob:
                    self.rejects["high_adverse_prob"] += 1
                    return None
                if cfg.max_ttf_s > 0.0 and pred.e_ttf > cfg.max_ttf_s:
                    self.rejects["slow_ttf"] += 1
                    return None
            else:
                p_fill = model.predict(**feat)
            if p_fill < cfg.min_fill_prob:
                self.rejects["low_fill_prob"] += 1
                return None

        if joins_touch and force_close is None:
            self.rejects["tick_rounding_joined_touch"] = self.rejects.get("tick_rounding_joined_touch", 0) + 1
        return ArbSignal(
            signal_id=next(self._ids), ts=now,
            buy_venue=taker_venue, sell_venue=maker_venue, qty=qty,
            gross_edge_bps=gross_bps, fee_bps=fee_bps, net_edge_bps=net_bps,
            mode=MAKER_TAKER, buy_price=hedge_px, sell_price=min_ask,
            depth_limited=qty >= hedge_depth - 1e-12,
            inventory_limited=qty >= inv_cap - 1e-12,
            naive_edge_bps=naive_bps, conditional_edge_bps=cond_bps, edge_ref=edge_ref, close_pair=close_cap is not None,
            close_trigger=(force_close or "edge") if close_cap is not None and self.config.close_reservation else None,
            estimate=self._decision_estimate("ask", est_inputs, maker_book, hedge_px, min_ask, gross_bps, net_bps, vwap_entry) if cfg.estimate_at_decision else None,
            sizing=sizing,
            legs=[
                # Passive leg only; the buy hedge is fired on fill (see _evaluate_maker_taker).
                ArbLeg(maker_venue, "sell", qty, min_ask, False, min_ask, maker_fees.maker_bps),
            ],
        )

    def _decision_estimate(self, side: str, est_inputs, maker_book, hedge_touch: float, quote_px: float, gross_bps: float, net_bps: float, vwap_entry: bool) -> dict:
        """W7 7.D: the pre-trade estimate of one maker-taker signal, read from the variables the gate just used (`est_inputs` = the EdgeResult, the hedge book it walked and the size). Every field is a
        number or {"missing": reason}: nothing is a silent null. bps are against the edge's own reference price (`edge_ref`). Nothing here is read by any decision."""
        cfg = self.config
        missing = lambda why: {"missing": why}
        mid = (maker_book.best_bid + maker_book.best_ask) / 2.0
        est = {"side": side, "quote_price": quote_px, "hedge_touch": hedge_touch,
               "half_spread_bps": (maker_book.best_ask - maker_book.best_bid) / 2.0 / mid * 10_000.0 if mid > 0 else missing("maker book has no mid"),
               "safety_buffer_bps": cfg.safety_buffer_bps, "net_edge_bps": net_bps,
               "impact_bps": missing("the arb strategy reads no impact curve"), "delay_estimate_s": missing("the arb strategy reads no latency estimate"),
               "p_fill": missing("no fill-probability model is used by the arb strategy"), "opportunity_cost_bps": missing("no fill-probability model is used by the arb strategy")}
        if est_inputs is None:                        # legacy_v0: the edge is the legacy expression, no conditional terms exist
            est.update({"gross_edge_bps": gross_bps, "edge_ref": "legacy", "terms": missing("legacy_v0 edge: no conditional terms")})
            return est
        er, edge_book, edge_qty = est_inputs
        c = er.components or {}
        terms = {"maker_fee_bps": c.get("maker_fee_bps"), "taker_fee_bps": c.get("taker_fee_bps"), "expected_hedge_slippage_bps": c.get("hedge_slippage_bps"),
                 "funding_holding_bps": c.get("funding_holding_bps"), "failure_cost_bps": c.get("failure_cost_bps"), "safety_buffer_bps": cfg.safety_buffer_bps}
        used_px = edge_book.best_bid if side == "bid" else edge_book.best_ask
        est.update({"gross_edge_bps": er.gross_bps, "naive_edge_bps": er.naive_bps, "conditional_edge_bps": er.net_bps - cfg.safety_buffer_bps, "edge_ref": er.ref_name, "ref_price": er.ref,
                    "fee_bps": er.fee_bps, "expected_hedge_move_bps": c.get("hedge_move_bps"), "expected_hedge_slippage_bps": c.get("hedge_slippage_bps"),
                    "hedge_walk_bps": abs(hedge_touch - used_px) / hedge_touch * 10_000.0 if hedge_touch > 0 else missing("no hedge touch"),
                    "hedge_price_basis": "vwap_for_size" if vwap_entry else "touch", "edge_size_base": edge_qty,
                    "p_fail": cfg.p_fail, "loss_fail_bps": cfg.loss_fail_bps,
                    "terms": terms, "total_cost_bps": sum(v for v in terms.values() if v is not None),
                    "inputs_label": {"p_fail": "ASSUMED placeholder", "loss_fail_bps": "ASSUMED placeholder", "expected_hedge_move_bps": "profile S1 table or run-supplied value",
                                     "expected_hedge_slippage_bps": "profile value"}})
        return est

    def hedge_leg(self, signal: ArbSignal, filled_qty: float, book: OrderBook) -> ArbLeg | None:
        """Build the aggressive hedge after a passive leg fills: a sell after a passive bid, a buy after a passive ask."""
        if filled_qty <= 0 or not book.ready:
            return None
        if signal.hedge_side == "buy":
            px = book.best_ask
            if px <= 0:
                return None
            slack = px * max(self.config.max_walk_bps, 5.0) / 10_000.0
            return ArbLeg(
                venue=signal.hedge_venue, side="buy", qty=filled_qty,
                limit_price=px + slack, is_taker=True, expected_price=signal.buy_price,
                fee_bps=self.venues[signal.hedge_venue].fees.taker_bps,
            )
        px = book.best_bid
        if px <= 0:
            return None
        slack = px * max(self.config.max_walk_bps, 5.0) / 10_000.0
        return ArbLeg(
            venue=signal.sell_venue, side="sell", qty=filled_qty,
            limit_price=px - slack, is_taker=True, expected_price=signal.sell_price,
            fee_bps=self.venues[signal.sell_venue].fees.taker_bps,
        )

    def report(self) -> dict[str, float]:
        total_rejects = sum(self.rejects.values())
        return {
            "evaluations": float(self.evaluations),
            "signals": float(self.signals),
            "signal_rate": self.signals / max(1, self.evaluations),
            "best_net_edge_bps": self.best_edge_seen_bps if self.best_edge_seen_bps > float("-inf") else 0.0,
            "rejects_total": float(total_rejects),
            **{f"reject_{k}": float(v) for k, v in self.rejects.items()},
        }


_LIVE_CHILD_STATES = frozenset({OrderState.CREATED, OrderState.SENT, OrderState.CANCEL_PENDING, OrderState.AMEND_PENDING, OrderState.ACKNOWLEDGED, OrderState.PARTIAL})
_WITHDRAWABLE_STATES = frozenset({OrderState.ACKNOWLEDGED, OrderState.PARTIAL})       # a resting quote with no cancel in flight (CANCEL_PENDING is already on its way out)


class _VwapTouch:
    """A one-price stand-in for a hedge book: the VWAP the hedge size would get, in the shape `maker_taker_expected_edge_bps` reads (ready, best_bid, best_ask)."""
    ready = True

    def __init__(self, price: float) -> None:
        self.best_bid = self.best_ask = price


class ArbSessionStrategy:
    """The arb strategy as a `TradingSession` strategy (Phase D, D4): `evaluate(books, now_ns) -> Opportunity | None`.

    It wraps `CrossVenueArbStrategy` unchanged. What the backtester kept in float side books is supplied here from the core instead:
      * books      the float mirror of each core book (`float_mirror`, the one conversion, shared with the QueueAwareVenueAdapter), stamped with the core book's own last receive time so the strategy's
                   staleness check still sees the real age
      * inventory  per-venue base and cash from the CORE LEDGER (`ledger.positions`, `ledger.cash_deltas`), not a float inventory the strategy keeps
      * pending    base still to be bought or sold by orders that are not in the ledger yet, and the live maker order count, from the OMS plans
      * states     the per-venue market state, owned and updated by the runtime once per market event (read-only here)
    The signal becomes an `Opportunity`. Float to Decimal goes through the shortest round-trip text, so it is lossless (`float(Decimal(repr(x))) == x`); the only rounding is the instrument's tick (price) and
    step (quantity), applied where the signal is not already on the grid. `last_signal` and `signals` keep the strategy's own signal by opportunity id for the hedge and the parity manifest."""
    strategy_id = "cross_venue_arb"

    def __init__(
        self, strategy: CrossVenueArbStrategy, *, ledger, oms, states: dict[str, Any], instruments, instrument_id: str,
        venue_names: dict[str, str] | None = None, eligibility_policy=None, view_books=None, entry_gate=None,
    ) -> None:
        self.strategy = strategy
        self.eligibility_policy = eligibility_policy       # the session's shared validity/freshness rule: a signal is only made when it passes, and carries its fingerprint to the router
        self.eligibility_blocked = 0
        self.entry_gate = entry_gate          # callable(now_s) -> True blocks the decision (the profile's MANDATORY dead-feed gate, the backtester's own rule); None = no such gate
        self.entry_gate_blocked = 0
        self.view_books = view_books          # a runtime that owns persistent float view books (touch ages, message-atomic repair) passes them; else a mirror of the core books is built per decision
        self.ledger, self.oms, self.states = ledger, oms, states
        if states and getattr(getattr(oms, "hedge_policy", None), "full_book_cost", "off") == "record":      # build instructions of 7 Dec, Step 3c: the OMS's full-book cost row reads the gap class from
            # this runner's own trackers and view books (a read: the tracker is updated on book events only). The key is the core venue name.
            oms.depth_gap_of = lambda venue, side, now_s, books: (lambda feed, views: self.states[feed].gap_depth(views[feed], side, now_s) if feed in self.states and feed in (views or {}) else None)(
                self._feed_name.get(venue), self._floats(books, now_s))
        for feed, core in (venue_names or {v: v.upper() for v in strategy.venue_names}).items():           # the venue's own tick, for the participation limit's price level
            try:
                strategy.participation_ticks[feed] = float(instruments.get(core, instrument_id).tick_size)
            except Exception:
                pass
        if strategy.config.participation_max > 0:               # E3: the per-level public volume is tracked from the first print, not from the first decision
            for st in (states or {}).values():
                st.track_level_volume(strategy.config.participation_window_s)
        self.instruments, self.instrument_id = instruments, instrument_id
        self.venue_names = venue_names or {v: v.upper() for v in strategy.venue_names}        # feed name -> core venue name
        self._feed_name = {core: feed for feed, core in self.venue_names.items()}
        self.hidden_venues: Any = None        # K3B phase 2 step 7 (book_gate_rule valid_pair): set by the session; None = nothing hidden (today)
        self.signals: dict[str, ArbSignal] = {}
        self.last_signal: ArbSignal | None = None
        self._no_requote_until_ns: dict[tuple[str, str], int] = {}                            # owner 16 Nov: (maker feed venue, side) -> no new quote before this time (arb.requote_delay_after_withdraw_s)
        self.requote_blocked_after_withdraw = 0
        self.withdraw_exempt_checks = 0                     # item 6 c: evaluations at which a non-edge closing quote was kept from withdrawal (close_withdraw edge_closes_only)
        self.withdraw_exempt_orders: set[str] = set()      # item 6 c: the distinct orders kept
        self.stale_rule_withdrawals: dict[str, int] = {}     # C4 (owner 22 Nov): quotes the stale-quote rule withdrew, by reason (empty unless arb.stale_quote_rule is on)
        self.withdrawn_by_validity = 0
        self.close_pair_ids: set[str] = set()                                                 # Order 3 B: the opportunities that CLOSE a pair (the session passes close_pair to the OMS for them)
        self.close_pair_signals = 0
        self.grid_snaps = {"price": 0, "quantity": 0}                                         # how often the instrument grid changed a signal value (0 when the strategy already quotes on the grid)
        self._close_unfilled_reported: set[str] = set()
        if strategy.config.close_reservation:
            oms.close_reservation = True                                                         # F05: the OMS reserves per pair for this strategy's closing quotes
        observer = getattr(oms, "observer", None)
        if strategy.config.estimate_at_decision and observer is not None and hasattr(observer, "estimate_fn"):
            observer.estimate_fn = self.estimate_for_plan                                       # W7 7.D: the layer writes the signal's estimate on the primary (maker) intent record

    def estimate_for_plan(self, plan) -> dict | None:
        """W7 7.D: the estimate of the signal behind this plan, with the join keys (the layer's `signal_id` is its own serial, not the strategy's: the opportunity id goes inside)."""
        sig = self.signals.get(getattr(getattr(plan, "opportunity", None), "opportunity_id", None))
        if sig is None or sig.estimate is None:
            return None
        out = {**sig.estimate, "opportunity_id": plan.opportunity.opportunity_id, "strategy_signal_id": sig.signal_id, "decision_ts": sig.ts}
        pol = getattr(self.oms, "hedge_policy", None)
        if pol is not None and getattr(pol, "cost_estimate", "off") == "record":
            # Build instructions of 7 Dec, Step 5c (execution.hedge.cost_estimate record): the hedge-cost estimate of the signal's own hedge venue and size, three predictions kept apart. The
            # static walk is the signal's own (hedge_walk_bps: the hedge venue's VWAP for the size against its touch, before fee); the arrival cost is the fitted table's row (regime "all": the
            # strategy has no regime provider); the impact has no fitted curve yet. Record only: no gate, size or price reads it.
            missing = lambda why: {"missing": why}                                              # noqa: E731
            venue = self.venue_names.get(sig.hedge_venue, sig.hedge_venue)
            walk = sig.estimate.get("hedge_walk_bps")
            got = (pol.cost_table.row_for(Decimal(str(round(sig.qty, 9))), "all", venue, now_s=sig.ts, max_age_s=pol.cost_table_max_age_s) if pol.cost_table is not None
                   else {"arrival_bps": missing("no arrival-cost table is configured"), "confidence": "insufficient"})
            out["hedge_cost"] = {"venue": venue, "size_base": sig.qty, "static_walk_bps": walk if walk is not None else missing("the signal carries no hedge walk (legacy_v0 edge)"), **got,
                                 "impact_bps": missing("no impact curve is read on the hedge path (build instructions Step 12 fits one)"),
                                 "latency_used_s": ({"value": pol.latency_s, "status": "assumed", "delay_basis": pol.cost_table.delay_basis if pol.cost_table is not None else None}
                                                    if pol.latency_s > 0 else missing("execution.hedge.latency_s is not set"))}
        return out

    # -- inputs from the core ------------------------------------------------------------------------------------------------

    def inventory(self) -> InventoryBook:
        inv = InventoryBook()
        inv.ensure(tuple(self.venue_names))
        for feed, core in self.venue_names.items():
            inv.base[feed] = float(self.ledger.positions.get((core, self.instrument_id), Decimal(0)))
            inv.cash[feed] = float(self.ledger.cash_deltas.get(core, Decimal(0)))
        return inv

    def pending_and_live_makers(self) -> tuple[PendingExposure, int]:
        pending, makers = PendingExposure(), 0
        for plan in self.oms.live_plans():
            for child in plan.children:
                if child.state not in _LIVE_CHILD_STATES or child.venue not in self._feed_name:
                    continue
                remaining = float(child.quantity - child.filled_quantity)
                if remaining <= 0:
                    continue
                if child.reduce_only and child.post_only and child.order_role == "PRIMARY":
                    # Order 3 B: a resting CLOSING quote reduces the position it was sized from: it is not new risk, not one of the live opening quotes, and is remembered so the next evaluation does not quote the open size again
                    feed = self._feed_name[child.venue]
                    pending.closing[feed] = pending.closing.get(feed, 0.0) + remaining
                    continue
                pending.add(self._feed_name[child.venue], child.side.value.lower(), remaining)
                makers += int(child.post_only)
        if getattr(getattr(getattr(self, "strategy", None), "config", None), "close_reservation", False):
            # F05: what each maker venue may close now, from the OMS's pairs (outstanding reservations deducted), and the oldest open pair's opening time (the time stop)
            pending.closable, pending.oldest_pair_ts = {}, {}
            legs = self.oms.pair_positions(self.instrument_id)
            for feed, core in self.venue_names.items():
                hedge = next((c for c in self.venue_names.values() if c != core), None)
                if hedge is None:
                    continue
                _, qty = self.oms.closable_quantity(core, hedge, self.instrument_id)
                pending.closable[feed] = float(qty)
                opened = [self.oms.plans[pid].opportunity.observed_ts_ns for pid, row in legs.items() if row.get(core)]
                if opened:
                    pending.oldest_pair_ts[feed] = min(opened) / 1_000_000_000
        return pending, makers

    def report_unfilled_closes(self, now_ns: int) -> None:
        """F05 (d): a closing quote resting longer than close_unfilled_after_s is reported ONCE as CLOSE_UNFILLED (aggregates on the ledger); nothing aggressive is sent and the quote is not touched."""
        limit = self.strategy.config.close_unfilled_after_s
        if limit <= 0:
            return
        for plan in self.oms.live_plans():
            cid = plan.parent_id
            if cid not in self.oms._close_alloc or cid in self._close_unfilled_reported or plan.state.value == "CLOSED":
                continue
            maker = plan.children[0] if plan.children else None
            if maker is None or maker.state not in _LIVE_CHILD_STATES or maker.filled_quantity >= maker.quantity:
                continue
            if now_ns - plan.opportunity.observed_ts_ns > int(limit * 1e9):
                self._close_unfilled_reported.add(cid)
                self.oms.close_stats["unfilled"] = self.oms.close_stats.get("unfilled", 0) + 1
                self.ledger.record("CLOSE_UNFILLED", now_ns, parent_id=cid, venue=maker.venue, side=maker.side.value, quantity=str(maker.quantity), filled=str(maker.filled_quantity),
                                   resting_s=(now_ns - plan.opportunity.observed_ts_ns) / 1e9, limit_s=limit, label="ASSUMED", action="reported only: no aggressive exit")

    def float_books(self, books: dict, now_s: float) -> dict[str, OrderBook] | None:
        out = {}
        for feed, core in self.venue_names.items():
            book = books.get((core, self.instrument_id))
            if book is None or not book.bids or not book.asks:
                return None
            ts = book.last_receive_ts_ns / 1_000_000_000 if book.last_receive_ts_ns else now_s
            out[feed] = float_mirror(feed, self.strategy.pair, book.bids, book.asks, ts)
        return out

    def _floats(self, books: dict, now_s: float) -> dict[str, OrderBook] | None:
        """The float books of one decision: the runtime's persistent view books when it passes them, else a mirror of the core books. B7 (DAT07, OFF by default): with
        cross_venue_skew_clock "exchange_corrected" each venue's own stamp of its last book event is handed to the strategy from the CORE book first, on every path."""
        if getattr(self.strategy.config, "cross_venue_skew_clock", "receive") == "exchange_corrected":
            for feed, core in self.venue_names.items():
                book = books.get((core, self.instrument_id))
                if book is not None:
                    self.strategy.note_exchange_time(feed, (getattr(book, "last_exchange_ts_ns", None) or 0) / 1_000_000_000)
        return self.view_books() if self.view_books is not None else self.float_books(books, now_s)

    def set_venue_clock_offsets(self, offsets_ns: dict[str, int]) -> None:
        """B7: {core venue: local minus venue clock (ns)} from the session's server-time probe, handed to the strategy by feed name."""
        for feed, core in self.venue_names.items():
            if core in offsets_ns:
                self.strategy.set_venue_clock_offset(feed, offsets_ns[core] / 1_000_000_000)

    def quote_targets(self, books: dict, now_ns: int) -> list[dict]:
        """S0, session side: for every resting primary maker quote with no cancel or amend in flight, the price it should sit at NOW (`requote_target`: the edge at the current hedge-venue VWAP for its remaining size, the
        S1 table at adverse_requote_horizon_s) or None when no price clears the edge. The session's controller decides and acts (decide_reprice, request_amend); nothing is sent from here."""
        floats = self._floats(books, now_ns / 1_000_000_000)
        if floats is None:
            return []
        now_s = now_ns / 1_000_000_000
        out = []
        hidden = self._hidden_feeds()
        for plan in self.oms.live_plans():
            for child in plan.children:
                if not child.post_only or child.order_role != "PRIMARY" or child.state not in _WITHDRAWABLE_STATES or child.venue not in self._feed_name:
                    continue
                if self._parent_rules(plan):
                    continue                                                 # owner 6 Dec (Ariel 4.2 / 7.1): a parent's child is priced by the router at its slice, never repriced to the arb edge
                remaining = float(child.quantity - child.filled_quantity)
                if remaining <= 0:
                    continue
                if hidden and (self._feed_name[child.venue] in hidden or self._hedge_feed_of(plan, child) in hidden):
                    continue                                                 # step 7: a quote on, or hedged on, a hidden venue is withdrawn, not repriced
                feed, side = self._feed_name[child.venue], child.side.value.lower()
                named = self._hedge_feed_of(plan, child)                      # K3B phase 2 step 1: the plan's own other leg, not next(v != maker)
                taker = named if named is not None else next(v for v in floats if v != feed)
                target, why = self.strategy.requote_target(feed, side, remaining, floats, now_s, **({"hedge_venue": named} if named is not None else {}))
                hedge_book = floats[taker]
                out.append({"order_id": child.order_id, "parent_id": plan.parent_id, "venue": child.venue, "instrument_id": child.instrument_id, "side": side, "price": float(child.limit_price), "remaining": remaining, "target": target, "why": why,
                            "hedge_px": hedge_book.best_bid if side == "buy" else hedge_book.best_ask, "queue_ahead": 0.0,
                            "validity_checked": bool(self.strategy.config.quote_withdraw)})
        return out

    def quotes_to_withdraw(self, books: dict, now_ns: int) -> list[dict]:
        """Quote validity, session side: the resting maker orders whose edge no longer clears the threshold minus the hysteresis. Empty unless `quote_withdraw` is on. Reads the OMS plans and the view books;
        it cancels nothing itself (the session asks the OMS to withdraw each one). An order that already has a cancel in flight is not offered again."""
        window, _venue = self.strategy.funding_window_state(now_ns / 1_000_000_000)
        if window == "blocked":                                      # owner 14 Nov: the funding window starts: every resting primary quote is withdrawn (not only the ones whose edge fell)
            return [{"order_id": child.order_id, "net_bps": None, "reason": "funding_window"}
                    for plan in self.oms.live_plans() for child in plan.children
                    if child.post_only and child.order_role == "PRIMARY" and child.state in _WITHDRAWABLE_STATES and child.venue in self._feed_name and child.quantity - child.filled_quantity > 0
                    and not self._parent_rules(plan) and not self._withdraw_exempt(plan, child)]
        hidden = self._hidden_feeds()
        gone: list[dict] = []
        if hidden:                                                           # step 7 (owner 2 Dec: withdraw it): a resting quote whose plan's hedge venue is hidden, whether or not quote_withdraw is on
            for plan in self.oms.live_plans():
                for child in plan.children:
                    if (child.post_only and child.order_role == "PRIMARY" and child.state in _WITHDRAWABLE_STATES and child.venue in self._feed_name and child.quantity - child.filled_quantity > 0
                            and self._feed_name[child.venue] not in hidden and self._hedge_feed_of(plan, child) in hidden):
                        gone.append({"order_id": child.order_id, "net_bps": None, "reason": "hedge_venue_hidden"})
        if not self.strategy.config.quote_withdraw:
            return gone
        floats = self._floats(books, now_ns / 1_000_000_000)
        if floats is None:
            return gone
        now_s = now_ns / 1_000_000_000
        out = []
        for plan in self.oms.live_plans():
            for child in plan.children:
                if not child.post_only or child.order_role != "PRIMARY" or child.state not in _WITHDRAWABLE_STATES or child.venue not in self._feed_name:
                    continue
                remaining = float(child.quantity - child.filled_quantity)
                if remaining <= 0:
                    continue
                if hidden and (self._feed_name[child.venue] in hidden or self._hedge_feed_of(plan, child) in hidden):
                    continue                                                 # step 7: already in `gone`, or on a hidden venue (its own orders are cancelled by the feed control)
                if self._parent_rules(plan):
                    continue                                                 # owner 6 Dec: a parent's child is not withdrawn on the arb edge (it keeps the hidden-venue rule above)
                if self._withdraw_exempt(plan, child):
                    continue
                valid, net, why = self.strategy.quote_validity(self._feed_name[child.venue], child.side.value.lower(), float(child.limit_price), remaining, floats, now_s,
                                                                **({"states": self.states} if self.strategy.config.stale_quote_rule != "off" else {}),
                                                                **({"hedge_venue": h} if (h := self._hedge_feed_of(plan, child)) is not None else {}))
                if not valid:
                    q = {"order_id": child.order_id, "net_bps": net, "reason": why, "venue_feed": self._feed_name[child.venue], "side": child.side.value.lower()}
                    if why.startswith("stale_rule:"):                          # C4 remainder (owner 23 Nov batch): the two book ages on a stale-rule withdrawal record; no other reason carries them
                        q["book_ages_ms"] = self._stale_rule_book_ages_ms(self._feed_name[child.venue], floats, now_s, hedge_feed=self._hedge_feed_of(plan, child))
                    out.append(q)
        return gone + out

    def quote_still_valid(self, request, now_ns: int, books: dict) -> str | None:
        """12 Dec C3 (oms.order_gateway): a quote or amend that waited for its connection, just before it is sent: why it should no longer rest, or None. The rules of quotes_to_withdraw."""
        feed = self._feed_name.get(request.venue)
        plan = self.oms.plans.get(request.parent_order_id)
        if feed is None or plan is None or self._parent_rules(plan):
            return None
        child = next((c for c in plan.children if c.order_id == request.order_id), None)
        if child is None or self._withdraw_exempt(plan, child):
            return None
        floats = self._floats(books, now_ns / 1_000_000_000) if self.strategy.config.quote_withdraw else None
        if floats is None:
            return None
        named = self._hedge_feed_of(plan, child)
        valid, _net, why = self.strategy.quote_validity(feed, child.side.value.lower(), float(request.price), float(child.quantity - child.filled_quantity), floats, now_ns / 1_000_000_000,
                                                        **({"states": self.states} if self.strategy.config.stale_quote_rule != "off" else {}), **({"hedge_venue": named} if named is not None else {}))
        return None if valid else f"quote_no_longer_valid:{why}"

    def _hidden_feeds(self) -> frozenset:
        """Step 7: the feed names of the venues the session hides (book_gate_rule valid_pair). Empty when the hook is not set (the switch off)."""
        hook = getattr(self, "hidden_venues", None)              # (a wrapper built without __init__, as some tests do: nothing hidden)
        if hook is None:
            return frozenset()
        return frozenset(self._feed_name[v] for v in hook() if v in self._feed_name)

    def _visible(self, floats: dict) -> dict:
        """Step 7: the float books without the hidden venues. Nothing hidden: the same mapping, unchanged."""
        hidden = self._hidden_feeds()
        if not hidden:
            return floats
        return {feed: book for feed, book in floats.items() if feed not in hidden}

    def _hedge_feed_of(self, plan, child) -> str | None:
        """K3B phase 2 step 1 (owner 2 Dec): the feed name of the hedge venue of a resting maker quote: the plan's OTHER leg (its opportunity's buy and sell venues), not 'the other venue of the books'.
        None when the plan does not name both venues or the other venue has no feed; the callers then make the call they made before step 1 (no hedge_venue argument, the old two-venue lookup), so a
        strategy whose quote_validity / requote_target does not take hedge_venue is called as before."""
        opp = getattr(plan, "opportunity", None)
        buy, sell = getattr(opp, "buy_venue", None), getattr(opp, "sell_venue", None)
        if buy is None or sell is None:
            return None
        return self._feed_name.get(sell if child.venue == buy else buy)

    @staticmethod
    def _stale_rule_book_ages_ms(maker_feed: str, books: dict, now_s: float, hedge_feed: str | None = None) -> dict:
        """C4 remainder: the age of the maker book and of the hedge book (seconds since each book's last update, in ms, 3 decimals) when the stale-quote rule withdrew a quote. None for a book that
        has never updated (OrderBook.age_s is infinite). Observe-only: read from the same view books quote_validity was given."""
        hedge_feed = hedge_feed if hedge_feed is not None else next(v for v in books if v != maker_feed)
        def age(feed: str) -> float | None:
            a = books[feed].age_s(now_s)
            return None if math.isinf(a) else round(a * 1000.0, 3)
        return {"maker": age(maker_feed), "hedge": age(hedge_feed)}

    def _parent_rules(self, plan) -> bool:
        """Owner 6 Dec (SOR open items; Ariel 4.2, 7.1 and 9 "avoid alpha logic inside the SOR"; desk 9): True for a plan that is an increment of an algo parent (OMS.parent_of_plan) while the session runs
        parent child rules (OMS.parent_child_lifetime_ns set: sor.parent.algo.child_rules parent, the default). Such a child is skipped by S0 and by the edge and funding-window withdrawals; it keeps the
        hidden-venue withdrawal. False otherwise (every arb quote, and child_rules strategy), so today's rules apply."""
        oms = self.oms
        return getattr(oms, "parent_child_lifetime_ns", None) is not None and plan.parent_id in getattr(oms, "parent_of_plan", {})

    def _withdraw_exempt(self, plan, child) -> bool:
        """Item 6 c (owner 21 Nov): with close_withdraw edge_closes_only, a resting closing quote sent by a non-edge trigger is not withdrawn (counted). "all" (the default): never exempt, today's rule."""
        if self.strategy.config.close_withdraw == "all":
            return False
        sig = self.signals.get(plan.opportunity.opportunity_id)
        trigger = getattr(sig, "close_trigger", None)
        if trigger is None or trigger == "edge":
            return False
        self.withdraw_exempt_checks += 1
        self.withdraw_exempt_orders.add(child.order_id)
        return True

    def note_quote_withdrawn(self, q: dict, now_ns: int) -> None:
        """The session withdrew a quote for validity (its edge was gone): the same venue and side is not quoted again for arb.requote_delay_after_withdraw_s (owner 16 Nov). Off (0) = nothing is recorded."""
        self.withdrawn_by_validity += 1
        if str(q.get("reason", "")).startswith("stale_rule:"):                    # C4: counted per reason only when the rule is on (no other path writes this prefix)
            self.stale_rule_withdrawals[q["reason"]] = self.stale_rule_withdrawals.get(q["reason"], 0) + 1
        delay = self.strategy.config.requote_delay_after_withdraw_s
        if delay > 0 and q.get("venue_feed") is not None:
            self._no_requote_until_ns[(q["venue_feed"], q["side"])] = now_ns + int(delay * 1_000_000_000)

    # -- the session's call -------------------------------------------------------------------------------------------------

    def on_derivative(self, ticker) -> None:
        """The session routes every derivative tick here (TradingSession.on_derivative): the predicted funding rate of a venue feeds the strategy's expected funding term (arb.funding_expected_holding_s; off by default,
        then nothing is read). The interval is the tick's own (hours), else 8 h; the venue maps from the core name to the feed name."""
        cfg = self.strategy.config
        settlements = getattr(cfg, "funding_horizon", "linear") == "settlements"
        if cfg.funding_expected_holding_s <= 0 and cfg.funding_window_s <= 0 and not settlements:
            return
        feed = next((f for f, core in (self.venue_names or {}).items() if core == ticker.venue), None)
        if feed is None:
            return
        hours = float(ticker.funding_interval_hours) if ticker.funding_interval_hours else 8.0
        rate = float(ticker.funding_rate) if (ticker.funding_rate is not None and (cfg.funding_expected_holding_s > 0 or settlements)) else None
        nxt = ticker.next_funding_ts_ns / 1_000_000_000 if ticker.next_funding_ts_ns else None
        if settlements:                                                       # P6: say whether the interval came from the tick (no 8 h default is ever used for counting settlements)
            self.strategy.observe_funding_rate(feed, rate, hours * 3600.0, ticker.receive_ts_ns / 1_000_000_000, nxt, interval_known=bool(ticker.funding_interval_hours))
        else:
            self.strategy.observe_funding_rate(feed, rate, hours * 3600.0, ticker.receive_ts_ns / 1_000_000_000, nxt)

    def evaluate(self, books: dict, now_ns: int) -> Opportunity | None:
        now_s = now_ns / 1_000_000_000          # int / int is correctly rounded; / 1e9 is not at today's epoch
        fingerprint = ""
        hook = getattr(self, "hidden_venues", None)
        hidden_names = hook() if hook is not None else ()
        if self.eligibility_policy is not None:
            decision = self.eligibility_policy.evaluate(books, now_ns, **({"exclude": tuple(hidden_names)} if hidden_names else {}))
            if not decision.eligible:
                self.eligibility_blocked += 1
                return None
            fingerprint = decision.fingerprint
        if self.entry_gate is not None and self.entry_gate(now_s):
            self.entry_gate_blocked += 1
            return None
        floats = self._floats(books, now_s)
        if floats is None:
            return None
        if hidden_names:                                                     # step 7: the strategy reads only the visible books
            floats = self._visible(floats)
            if len(floats) < 2:
                return None
        if getattr(self.strategy.config, "close_unfilled_after_s", 0) > 0:        # (a test may give a config stand-in without the F05 keys)
            self.report_unfilled_closes(now_ns)
        pending, live_makers = self.pending_and_live_makers()
        signal = self.strategy.evaluate(
            floats, self.states, self.inventory(), now_s, live_maker_orders=live_makers,
            pending=pending if self.strategy.config.count_pending_exposure else None,
        )
        if signal is None:
            return None
        if self._no_requote_until_ns:
            key = (signal.maker_venue, "buy" if signal.maker_venue == signal.buy_venue else "sell")
            if now_ns < self._no_requote_until_ns.get(key, 0):
                self.requote_blocked_after_withdraw += 1
                return None
        opportunity = self.to_opportunity(signal, now_ns, books, fingerprint)
        if signal.close_pair:
            self.close_pair_ids.add(opportunity.opportunity_id)
            self.close_pair_signals += 1
        self.signals[opportunity.opportunity_id] = signal
        self.last_signal = signal
        return opportunity

    # -- signal to Opportunity ----------------------------------------------------------------------------------------------

    @staticmethod
    def _exact(x: float) -> Decimal:
        return Decimal(repr(float(x)))

    def _snap(self, value: Decimal, step: Decimal, kind: str, *, floor: bool = True) -> Decimal:
        if not step or value % step == 0:
            return value
        self.grid_snaps[kind] += 1
        units = value / step
        return (units.to_integral_value(rounding="ROUND_FLOOR" if floor else "ROUND_CEILING")) * step

    def maker_venue_of(self, opportunity_id: str) -> str | None:
        """Phase 3 D3 (owner 25 Nov): the core venue name the strategy priced as the resting venue of this opportunity (its signal's maker venue), for the session's dynamic_role step; None if unknown."""
        signal = self.signals.get(opportunity_id)
        return None if signal is None else self.venue_names.get(signal.maker_venue)

    def to_opportunity(self, signal: ArbSignal, now_ns: int, books: dict | None = None, eligibility_fingerprint: str = "") -> Opportunity:
        buy_core, sell_core = self.venue_names[signal.buy_venue], self.venue_names[signal.sell_venue]
        buy_spec = self.instruments.get(buy_core, self.instrument_id)
        sell_spec = self.instruments.get(sell_core, self.instrument_id)
        quantity = self._snap(self._exact(signal.qty), max(buy_spec.quantity_step, sell_spec.quantity_step), "quantity")
        return Opportunity(
            opportunity_id=stable_id("arb-signal", self.strategy.pair, signal.signal_id, now_ns), strategy_id=self.strategy_id, instrument_id=self.instrument_id,
            observed_ts_ns=now_ns, buy_venue=buy_core, sell_venue=sell_core,
            buy_price=self._snap(self._exact(signal.buy_price), buy_spec.tick_size, "price", floor=True),         # a bid that is off the grid rests lower, never through its limit
            sell_price=self._snap(self._exact(signal.sell_price), sell_spec.tick_size, "price", floor=False),
            quantity=quantity, gross_edge_bps=self._exact(signal.gross_edge_bps), estimated_net_edge_bps=self._exact(signal.net_edge_bps), eligibility_fingerprint=eligibility_fingerprint,
            # the router refuses a plan whose books moved between the decision and the dispatch: it compares these with the books' last applied events
            source_event_ids=() if books is None else (books[(buy_core, self.instrument_id)].last_event_id or "", books[(sell_core, self.instrument_id)].last_event_id or ""),
        )
