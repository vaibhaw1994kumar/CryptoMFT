"""WP7 — execution profiles and release identity.

A profile is a YAML file under profiles/ that sets every switch the engine exposes, each one classified:

    MANDATORY      a control that must stay on in a non-legacy profile (causal fills, shared trade volume, in-flight / pending /
                   UNKNOWN exposure, depth-size fix, trade de-duplication, staleness and dead-feed gates, breaker, recovery,
                   ledger bridge, product / fee consistency). Startup REJECTS a profile that disables one, unless the profile
                   is legacy_v0 (the comparison baseline, kept bit-identical).
    CALIBRATED     a number that comes from a measurement (fill model, latencies, failure costs); its source is named.
    LEGACY_COMPAT  a switch that only exists so the old behaviour stays reachable.

Unknown keys are errors. `apply_profile` builds the ArbBacktestConfig; `release_identity` stamps every result with the profile
hash, the code hash (sha256 over the engine sources + git revision + dirty flag), the data manifest hash, the instrument / fee
snapshot versions, the calibration cutoff and the seed, so two results can be told apart by what produced them.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

from crypto_stat_arb.config import ARCHIVED, MANDATORY_BY_KEY, SENSITIVITY_ONLY_LATENCY, check_mandatory as core_check_mandatory, latency_preset_problem, profile_lifecycle

from .config import FEE_PRESETS, LATENCY_PRESETS

from crypto_stat_arb.release import platform_dir  # noqa: E402  R1 (NEW SDK BUILD, 10 Dec): one resolver, checkout or installed wheel

ENGINE_DIR = Path(__file__).resolve().parent
PLATFORM_DIR = platform_dir()                 # the platform checkout / release root (config/, profiles/ live here)
PROFILES_DIR = PLATFORM_DIR / "profiles"


class ProfileError(ValueError):
    pass


# B2 step 8 (owner, 7 Nov 2026): these profiles keep the old accounting modules (funding_settler, margin_model, the fee presets, the backtester's own equity books)
# so their results reproduce byte for byte. Every other profile, v1_4 and every later version, uses only the core accounting.
REFERENCE_PROFILES = frozenset({"legacy_v0", "perp_perp_maker_taker_v1", "perp_perp_maker_taker_v1_1", "perp_perp_maker_taker_v1_2", "perp_perp_maker_taker_v1_3",
                                "spot_perp_basis_v1", "spot_spot_maker_taker_v1"})
CONTROL_PROFILES = frozenset({"perp_perp_maker_taker_v1_1"})          # a reference profile that is the CONTROL of the working comparisons
CORE_ACCOUNTING = {"fee_source": "core", "funding_source": "core", "margin_source": "core", "ledger_source": "core"}


def profile_status(name: str | None) -> str:
    """CONTROL (v1.1), REFERENCE_ONLY (the other reference profiles) or WORKING (everything else: core accounting only)."""
    if name in CONTROL_PROFILES:
        return "CONTROL"
    return "REFERENCE_ONLY" if name in REFERENCE_PROFILES else "WORKING"


def profile_label(name: str | None) -> str:
    """The profile name as every runner prints it: reference profiles carry their status, a working profile is printed as it is."""
    st = profile_status(name)
    return f"{name} [{st}]" if st != "WORKING" else str(name)


def require_core_accounting(cfg, name: str | None = None) -> None:
    """Refuse a non-reference profile (WORKING) that would call an old accounting module: fee presets, funding_settler, margin_model, the backtester's equity books.
    Called at profile load (apply_profile) and again when the backtester starts, so an override or a later edit of the config is caught too."""
    name = name or (getattr(cfg, "release_identity", None) or {}).get("profile")
    if name is None or profile_status(name) != "WORKING":
        return
    bad = {k: getattr(cfg, k, None) for k, want in CORE_ACCOUNTING.items() if getattr(cfg, k, None) != want}
    if bad:
        raise ProfileError(f"profile {name} is a working profile and uses only the core accounting; {bad} would call an old accounting module "
                           f"(the old modules are for the reference profiles {sorted(REFERENCE_PROFILES)} only, they move to discarded/ in Phase F)")


RUNTIMES = ("backtester", "session")


def require_runtime(cfg, name: str | None = None, *, engine: str | None = None) -> None:
    """Phase D (owner 8 Nov): the session runtime (TradingSession behind the QueueAwareVenueAdapter) is for v1_5 and later. A reference profile refuses it, at profile load and again when the
    backtester starts, so an override or a later edit is caught too. Parity is v1_5 against v1_4, so v1_4 itself stays on the backtester's loop by default.
    `engine` (owner 21 Nov, single-candidate item 4b; None = every existing caller, unchanged): the engine the caller is about to run ("backtester" | "session"); a profile whose runtime key
    names another engine is refused, so a command never runs a profile on an engine it was not written for."""
    runtime = getattr(cfg, "runtime", "backtester")
    if runtime not in RUNTIMES:
        raise ProfileError(f"runtime must be one of {RUNTIMES}, got {runtime!r}")
    if engine is not None and runtime != engine:
        raise ProfileError(f"profile {name or (getattr(cfg, 'release_identity', None) or {}).get('profile')} selects runtime {runtime!r}; this command runs the {engine!r} engine")
    name = name or (getattr(cfg, "release_identity", None) or {}).get("profile")
    if runtime == "session" and name is not None and profile_status(name) != "WORKING":
        raise ProfileError(f"profile {name} is a reference profile ({profile_status(name)}) and refuses the session runtime: reference results reproduce on the backtester's own loop only")


# 15 Oct gap order C4 (3 Dec): what the candidate profiles do NOT cover, stated once and written into every session run's manifest (session_manifest.json,
# manifest.requirement_scope). The pinned candidate profile (v1_18) itself is not edited (owner: pinned and unchanged).
REQUIREMENT_SCOPE = {
    "ECO03": "NOT_APPLICABLE: borrow, loans and interest are spot-margin financing; the candidate trades USDT-margined perpetuals on both venues, so nothing is borrowed",
    "ECO04": "NOT_MODELLED: auto-deleveraging and the venues' insurance funds are not simulated (stated as unsupported in the margin model); liquidation tiers are ASSUMED in replay",
    "ECO05": "NOT_EXERCISED: the transfer engine (transfers.py: delay, fee, failure) exists and is tested, but the candidate profile configures no transfer route; no run moves funds",
}


@dataclass(frozen=True)
class Switch:
    key: str                  # dotted path into the profile document (and into ArbBacktestConfig unless `target` says otherwise)
    cls: str                  # MANDATORY | CALIBRATED | LEGACY_COMPAT
    forbidden: tuple = ()     # MANDATORY only: values that count as "disabled" (rejected outside legacy_v0)
    note: str = ""


def _mandatory(key: str) -> Switch:
    """A MANDATORY control: the rule (key, forbidden values, note) lives in the core (`crypto_stat_arb.config.MANDATORY_CONTROLS`), once; this is its row in the switch table."""
    c = MANDATORY_BY_KEY[key]
    return Switch(c.key, "MANDATORY", c.forbidden, c.note)


SWITCHES: tuple[Switch, ...] = (
    Switch("arb.profile", "LEGACY_COMPAT", note="legacy_v0 | perp_perp_maker_taker_v1 | spot_* (edge expressions and gate)"),
    _mandatory("arb.dispatch_mode"),
    _mandatory("valuation"),
    _mandatory("equity_bridge"),
    _mandatory("enforce_book_state"),
    _mandatory("trade_dedupe"),
    _mandatory("delta_uses_book_size"),
    _mandatory("maker.share_trade_volume"),
    _mandatory("maker.dedupe_trade_depth"),
    _mandatory("maker.exchange_time_eligibility"),
    _mandatory("arb.count_pending_exposure"),
    _mandatory("arb.count_unknown_exposure"),
    _mandatory("arb.maker_max_age_s"),
    _mandatory("timing.dead_feed_s"),
    _mandatory("breaker"),
    _mandatory("hedge_faults.response"),
    _mandatory("cancel_time_basis"),
    Switch("timing.equal_time_policy", "LEGACY_COMPAT", note="market_first (v1) | cancel_first (legacy tie rule)"),
    Switch("timing.overrides_ms", "LEGACY_COMPAT", note="8 Dec (user: entry delay sensitivity 1/5/10 ms): {venue: {timeline: {mean_ms, jitter_ms}}} replaces that venue's timeline from the preset, labelled ASSUMED:sensitivity; absent = the preset (every profile); a run setting, never a profile default"),
    Switch("timing.processing_ms", "LEGACY_COMPAT", note="owner 12 Nov / 9 Dec: {strategy, risk, ioc} ms, constants. Absent (every profile but v1_20) = ASSUMED_ZERO. Every order the router sends waits strategy + risk; a taker order (SUBMIT, IOC, not PostOnly: hedge, unwind, flatten, desk child) waits ioc instead when ioc is set. ON in v1_20 (owner 9 Dec: \"yes put measured processing time in v1_20\"), values from the 13c Tokyo-host stage timer; timing.processing_source labels them. Replay only: a paper session lists it as not applied. The --processing-*-ms flags replace the whole setting."),
    Switch("timing.host_queue", "LEGACY_COMPAT", note="Concurrency order 12 Dec, C5: absent (off) in every profile | {service_ms, request_ms, reply_ms per venue, requests on_loop | gateway, order arrival | turns, ties fill_first | market_first, source, host; optional stages, pauses}: the replay's host handles one message at a time: an order leaves after the messages before it (and, on_loop, their requests' replies) are done. Replaces timing.processing_ms while on, and ties replaces session_equal_time_policy. Replay only; CHANGES ORDER TIMING"),
    Switch("timing.host", "LEGACY_COMPAT", note="14 Dec (owner's D6): the label of the host a replay stands for; needed with timing.host_queue, whose own `host` (where its times were measured) must be the same, or the run is refused. Absent in every profile; alone it changes nothing"),
    _mandatory("timing.truth_books"),
    Switch("maker.cancel_model", "CALIBRATED", note="proportional (fill-evidence study 2026-10-30)"),
    Switch("maker.unknown_queue_model", "CALIBRATED", note="depth_aware; floor / distribution pending calibration (WP4)"),
    Switch("maker.vanish_clears_queue", "LEGACY_COMPAT", note="True in v1 (PROVISIONAL)"),
    Switch("maker.fill_evidence", "CALIBRATED", note="confirm_delta 20 ms in v1 (PROVISIONAL)"),
    Switch("maker.level_creator_trade_only", "LEGACY_COMPAT", note="opt-in"),
    Switch("maker.opposite_cross_fills", "CALIBRATED", note="True in v1 (PROVISIONAL): fill in full once the opposite best quote reaches our price (probe cross-check vs hftbacktest 2026-11-03)"),
    Switch("maker.opposite_cross_confirm_ms", "CALIBRATED", note="0 (off) in v1; v1.1 step 8 sets 500: a cross fills only with a reaching print on the same venue within +-500 ms, else it is dropped (EXPLORATORY window)"),
    Switch("maker.opposite_cross_cap_to_print", "CALIBRATED", note="False in v1; v1.1 step 9c sets True: a confirmed cross fills at most the reaching prints' unused volume (EXPLORATORY)"),
    Switch("arb.cross_venue_skew_clock", "LEGACY_COMPAT", note="B7 (15 Oct gap order, DAT07, 3 Dec): receive (default, today) | exchange_corrected = the cross-venue skew rule compares the venues' own stamps moved onto the host clock by the measured offset"),
    Switch("arb.round_quotes_to_tick", "LEGACY_COMPAT", note="False in v1 (off-grid quotes); v1.1 step 9b sets True: bids round down, asks up, onto the declared venue tick"),
    Switch("message_atomic_book", "LEGACY_COMPAT", note="False in v1 / v1.1 (each delta is applied, repaired and evaluated on its own); v1.2 sets True: the deltas of one exchange message are one unit (cross judged at the message end; strategy, touch and maker queue updates run after the whole message)"),
    Switch("arb.join_touch_on_tick_rounding", "LEGACY_COMPAT", note="False in v1 / v1.1 (a quote rounded onto the touch is refused); v1.2 sets True: it joins the back of the touch queue if the edge at the rounded price passes"),
    Switch("hedge_arrival_book", "LEGACY_COMPAT", note="view in v1 (default); v1.1 step 9e sets truth: hedge IOCs execute on the venue-truth book at arrival"),
    _mandatory("arb.net_ceiling_multiple"),
    Switch("arb.p_fail", "CALIBRATED", note="SCENARIO, not calibrated (PLACEHOLDER 0.07; no execution logs exist)"),
    Switch("arb.loss_fail_bps", "CALIBRATED", note="SCENARIO, not calibrated (7.8 from a simulated hedge-failure study, not execution logs)"),
    Switch("arb.expected_hedge_move_bps_bid", "CALIBRATED", note="training-day executed hedge move"),
    Switch("adverse_table", "CALIBRATED", note="absent in every profile up to v1_5 (the single pinned hedge move is used); v1_6 (S1) pins a table fitted on market-data labels of TRAIN days only: expected hedge move by depth reached, volatility and flow, in place of that number in the quote price, the entry rule and the repricing rule"),
    Switch("maker.participation_cap", "CALIBRATED", note="absent in every profile up to v1_9 (default False, bit-identical); True (owner 12 Nov, E3; v1_9 sets it, owner 13 Nov): one budget per public print across every own order and every rule, so the own fills a print causes never exceed its volume; the fills it would have clipped are counted either way (diag participation_cap_would_bind)"),
    Switch("arb.entry_hedge_price", "CALIBRATED", note="touch in every profile up to v1_8 (default, bit-identical: the hedge is priced at the touch in the quote price and the entry edge); v1_9 (owner 13 Nov) sets vwap: both use the VWAP the hedge-venue book gives for the size the quote will have, the same walk quote_validity uses, so entry and quote_validity give the same net edge; expected_hedge_slippage_bps stays 0 by design"),
    Switch("arb.funding_expected_holding_s", "CALIBRATED", note="absent in every profile (0 = off: funding_holding_bps stays the constant, bit-identical); owner 13 Nov (edge calibration item 3): > 0 adds the expected funding cost of holding the pair that long, from the predicted rates of the derivative stream, with arb.funding_credit (ASSUMED floor_zero) and arb.funding_rate_max_age_s (ASSUMED 600). v1_9 (owner 14 Nov) sets 28800 (8 h, ASSUMED, to be replaced by the measured median holding time from the stage-0 logs) with floor_zero"),
    Switch("arb.funding_window_s", "CALIBRATED", note="absent in every profile up to v1_8 (0 = off, bit-identical); v1_9 (owner 14 Nov) 30: no new quote within 30 s before a funding timestamp on either venue, resting quotes withdrawn at the window start, quoting resumes when the derivative stream shows the next settlement (at most arb.funding_window_after_s, ASSUMED 30 s, after the timestamp); a run with no next-funding time labels the window not evaluable (reject funding_window_not_evaluable) and blocks nothing"),
    Switch("arb.participation_max", "CALIBRATED", note="absent in every profile up to v1_8 (0 = off, bit-identical); v1_9 (owner 13 Nov, E3) 0.10 over arb.participation_window_s 60: a new quote's size is capped at that share of the public volume printed at its price level on the maker venue in the window; below the minimum clip the quote is refused (reject participation); hedges are never blocked. ASSUMED, owner to approve"),
    Switch("arb.quote_withdraw", "CALIBRATED", note="absent in every profile up to v1_7; v1_8 (owner 12 Nov) sets true: a resting quote is cancelled when its edge at the current hedge-venue VWAP for its size falls below the entry threshold minus arb.quote_withdraw_hysteresis_bps (ASSUMED 0.5); withdrawal only, no repricing"),
    Switch("do_not_quote", "CALIBRATED", note="absent in EVERY profile file, v1_7 included (corrected 21 Nov, single-candidate PART 2 item 5: this note said v1_7 pins it; the v1_7 file has no do_not_quote block). The rule: a do-not-quote filter fitted on market-data labels of TRAIN days only (ridge of the 50 ms hedge-venue move on quote-time features; skip when the naive edge after fees plus the predicted move is below its threshold), in place of block_on_toxic; loaded by load_do_not_quote when a profile carries the block. EXPLORATORY until simulator validation"),
    Switch("latency_preset", "CALIBRATED", note="ASSUMED until ollog measurements replace it"),
    _mandatory("margin"),
    _mandatory("postonly_reject_model"),
    _mandatory("product_fee_consistency"),
    Switch("book_tape_repair", "LEGACY_COMPAT", note="engine default True (and in v1): the trade tape lowers book levels, which double-depletes when the depth decrease arrives first; v1.1 sets False"),
    Switch("own_impact", "LEGACY_COMPAT", note="legacy (v1): own taker consumption mutates the public book; overlay (v1.1): a shadow overlay cleared at the next public update of that level; refill (owner 15 Nov, off in every profile): the shadow persists through public updates and refills as 1 - exp(-t / impact.own_refill_tau_s)"),
    Switch("equity_curve", "LEGACY_COMPAT", note="owner 3 Dec: false (default: no equity curve) | true = the session replay writes session_equity_curve.jsonl (1 s and per-fill samples when every book is VALID) and session_equity_risk.json (drawdown, daily P&L, Sharpe/Sortino from daily P&L with a minimum of days, 1-minute VaR, exposure, the pair-to-equity bridge); observe-only; session runtime replay only"),
    Switch("equity_curve_exclude_unsafe", "LEGACY_COMPAT", note="owner 3 Dec (the stale-mid finding): false (default, today: every sample with all books VALID stands) | true (needs equity_curve and a feed_health block) = a curve sample taken while a venue holding a position has its book feed UNSAFE in feed health is left out, never filled in; session_equity_risk.json gains unsafe_exclusion (count, reasons, time windows) and says INSUFFICIENT_VALID_DATA, with no curve and no curve metrics, when too few valid samples remain; observe-only; session runtime replay only"),
    Switch("equity_curve_min_valid_samples", "LEGACY_COMPAT", note="owner 3 Dec: 60 (default, ASSUMED) | n >= 2: the minimum valid curve samples under equity_curve_exclude_unsafe; read only when that switch is on"),
    Switch("equity_curve_min_valid_fraction", "LEGACY_COMPAT", note="owner 3 Dec: 0.5 (default, ASSUMED) | share in (0, 1]: the minimum valid share of attempted samples (valid + excluded + book not VALID) under equity_curve_exclude_unsafe; read only when that switch is on"),
    Switch("quote_record", "LEGACY_COMPAT", note="Phase 4 P1 (owner 3 Dec): false (default: no quote record) | true = the session replay writes session_quote_record.jsonl, one row per maker quote: end state (filled, partly filled then ended, cancelled with its reason, expired, rejected, timed out unknown, open at the run's end), time resting, time to first fill, censored (never filled), and the quote venue's mid path after the end at the markout horizons; counts in the manifest. Observe-only; refused on the old engine and in paper"),
    Switch("markout_views", "LEGACY_COMPAT", note="Phase 4 P2 (owner 3 Dec): false (default) | true (needs quote_record) = the session manifest carries markout_views: per venue and markout horizon whether the data resolves it (share of book-message gaps within the horizon, ASSUMED 90% / 50% rule, and the clock basis), the markout of each leg at hedge completion, and the all-quotes view (mid move after every maker quote's end, by end state) beside the fills-only decomposed markouts. Set markout_horizons_s for 0.05 / 0.1 / 0.25 / 0.5 s. Observe-only; refused on the old engine and in paper"),
    Switch("opportunity_report", "LEGACY_COMPAT", note="Phase 4 P5 (owner 3 Dec): false (default) | true (needs quote_record) = the session replay writes session_opportunity_report.jsonl, one row per parent (signal): outcome, quotes, cancels, expiries, rejects by reason, refusal before any quote, the OBSERVED fill probability, capital occupied (quantity x limit price x time resting); the manifest carries the summary and the strategy's evaluation rejects (no parent yet) beside it. Observe-only; refused on the old engine and in paper"),
    Switch("pair_ledger", "LEGACY_COMPAT", note="Phase 4 P4 (owner 3 Dec): false (default) | true = the session replay writes session_pair_ledger.jsonl: one row per entry pair (maker fill + its hedge) with the four fees (close fees OBSERVED when closed, else ESTIMATED at closeout) and funding per venue (each settlement split over the positions held then, by quantity); with close_pairs off NOTHING closes and open pairs are valued at executable closeout (UNKNOWN when the book is stale or thin); with close_pairs on, closing plans and reverse entries close the oldest pairs first by quantity; unwinds, carried dust, unpaired fills and positions not in pairs are their own lines; the manifest reconciles the total to the pair-to-equity bridge exactly. Observe-only; refused on the old engine and in paper"),
    Switch("cost_chain", "LEGACY_COMPAT", note="Phase 4 P3 (owner 3 Dec): false (default) | true = the session command calls metrics.shortfall_split with the run's own chains and writes session_cost_chain.jsonl: one chain per hedge child, quantity weighted to the pair; delay (size basis + market), notification and processing drift (H1 -> H2, the hedge intent created), routing drift (H2 -> H3), execution walk (H3 -> He, was hedge_impact), fee_diff, the quote-price term as amend-driven + the rest, believed allowances without the expected funding, funding actual minus expected; H1..H3 the VWAP for the child's size with the touch beside; the fill's venue and message times; anything not observed ESTIMATED; the sum exact. Since 7 Dec (user: \"Yes, add them\") each row also carries six execution benchmarks beside the chain, not in its sum (metrics.BENCHMARK_TERMS: the cost calculator over every venue but the maker venue at H2, after taker fees; interval and pre-order VWAP of each leg from the public prints) and the manifest a summary. Observe-only; refused on the old engine and in paper"),
    Switch("arb_ticks_from_dataset", "LEGACY_COMPAT", note="owner 3 Dec (the tick-grid finding): false (default, today: the strategy rounds with arb.venue_ticks; v1_18 says 0.001, the March-2024 grid, while 2026 orders go out on 0.01) | true = it rounds with the run's dated grid, the one the core's instruments use, so the edge, the join/improve test and the S1 depth bucket are judged at the sent price; CAN CHANGE DECISIONS; session runtime replay only"),
    Switch("markout_resolve", "LEGACY_COMPAT", note="W12 item 5 (owner 2 Dec): touch_change (default, today: the plain markout tracker resolves at the next touch change of the fill's venue) | exact = at each horizon, on the mids before the next event; observation only; session runtime replay only; v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("markout_fill_price_denominator", "LEGACY_COMPAT", note="B6 (15 Oct gap order, GAP02, 3 Dec): false (default) | true = the decomposed markouts also report captured / adverse / M / net on the FILL-PRICE denominator (the requirements' definition), beside the mid-denominator figures, both labelled; observation only"),
    Switch("markout_mid_max_age_s", "LEGACY_COMPAT", note="W12 item 5: null (default, today) | seconds = the decomposed markouts leave out a row whose mid is older than this (last book message of any kind), counted; observation only; v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("rpi_flag_any_case", "LEGACY_COMPAT", note="W12 item 7: false (default, today: only native 'rpi' marks a print RPI) | true = the recorder's upper-case 'RPI' too; CAN CHANGE FILLS when a recording has RPI prints; session runtime; v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("recorded_truth_books", "LEGACY_COMPAT", note="W12 item 2a (owner 2 Dec): false (default, every profile, bit-identical: a recorded session's taker arrivals and PostOnly checks read the core book as received) | true = the venue-truth books (timing.truth_books) are built from the recorded events at their exchange times; CAN CHANGE FILLS; session runtime only (refused on the backtester runtime and in paper); v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("session_cancel_time_basis", "LEGACY_COMPAT", note="W12 item 2b (owner 2 Dec): false (default: the session runtime removes a cancelled order at the cancel's host arrival) | true = it honours cancel_time_basis; exchange = a cancel takes effect before the first venue event stamped at or after its effective time, as the old engine does; CAN CHANGE FILLS; session runtime only; v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("session_equal_time_policy", "LEGACY_COMPAT", note="W12 item 2c (owner 2 Dec): false (default: the session runtime fires the timers due at an event's time before the event, cancel-first) | true = it honours timing.equal_time_policy; market_first = the event reaches the venue first; CAN CHANGE FILLS; session runtime only; v1_19 ON (sprint 2b re-pin, owner 4 Dec, option A: a paper session accepts it and lists it as not applied)"),
    Switch("session_paper_processing_clock", "LEGACY_COMPAT", note="parity close-out option (b) (owner 4 Dec): false (default, every profile, bit-identical) | true = the replay of a PAPER recording takes the session's now for each event from paper's recorded processed time (paper_timestamps.jsonl EVENT and TRADE rows; an event with no record keeps the latest time so far), so it decides when paper decided; the feeder keeps receive times, as paper's does; refused with session_monotonic_clock and without the paper's timestamps; replay only, CAN CHANGE SIGNALS AND FILLS"),
    Switch("session_monotonic_clock", "LEGACY_COMPAT", note="parity diagnosis (owner order 4 Dec): false (default, every profile, bit-identical: the session's now is each event's receive time, so an event received after a later-stamped event of the other venue sees that venue's book as from the future and is not evaluated) | true = the now is the latest receive time seen (core SimulationClock), as paper's wall clock; regressions counted in config_notes; CAN CHANGE DECISIONS on a recording with cross-venue arrival inversions; session runtime only"),
    Switch("own_take_refresh", "LEGACY_COMPAT", note="the A2 refresh gap (owner 2 Dec): on_read (default, every profile, bit-identical: our withheld takes are re-checked only when a walk or an availability read happens) | on_book_event = the shared feeder re-checks them on every book event, on the book the adapter walks, so a take no longer depends on when the next walk happens; CAN CHANGE FILLS, OFF in v1_18; session runtime only (refused on the backtester runtime and in paper)"),
    Switch("own_take_decisions", "LEGACY_COMPAT", note="OWN-1 (owner 2 Dec): absent/false in every profile (the decisions read public depth, bit-identical) | true = sizing, C3, the edge, the hedge cap and the residual unwind read the books net of the adapters' withheld takes, by the own_take_release rule, read on a copy (the execution and its timing unchanged); a fully taken touch moves the touch; PostOnly, the gate and valuation unchanged; session runtime only; refused with own_impact refill and on the backtester runtime; paper not wired in this build"),
    Switch("own_take_query_marker", "LEGACY_COMPAT", note="OWN-1 fix A (owner 6 Dec): absent in every profile (always = today, bit-identical) | same_book = OWN-1's query applies the snapshot marker test only on the book object the takes' stored marker came from; on another book (the session book read against takes walked on a hedge_arrival_book truth copy) the level tests decide alone; executions unchanged; needs own_take_decisions; session runtime only"),
    Switch("own_take_release", "LEGACY_COMPAT", note="absent in every profile (reflected = today's rule, bit-identical): a published decrease is read as reflecting our withheld take, a vanished level drops it. provably_gone (A2 option 2, owner 1 Dec, a switch, off by default): released only by a trade through the price or a level that empties while a deeper level is shown; a size drop, a trade at the price, a level leaving the window, a snapshot or a resync release nothing; every taker walk records what today's rule would have left (observe only). Execution walk only; session runtime (refused on the backtester runtime)"),
    Switch("own_take_snapshot_release", "LEGACY_COMPAT", note="absent in every profile (true = today's rule, bit-identical): with own taker consumption on (consume_liquidity), a new snapshot or resync of the book releases every take of ours it withholds at once; a historical snapshot never reflects a simulated take, so the size reappears (impact audit B-2). false (owner 29 Nov, a switch, off by default): the takes stay through it under the ordinary rule (a vanished level drops its take, a published decrease is read as reflecting it). Session runtime"),
    Switch("maker.ledger_epoch", "LEGACY_COMPAT", note="off in v1; v1.1 sets True: a snapshot / reset invalidates old netting credit, ambiguous associations are flagged"),
    Switch("execution.primary.reprice", "CALIBRATED", note="none in v1 / v1.1 / v1_2 (a resting quote is never repriced); v1_3 carries the S0 rule with every number null and enabled false: the trader (or the live values) supplies them, nothing is fitted"),
    Switch("placement_book", "LEGACY_COMPAT", note="view in v1 / v1.1 (a passive order joins the strategy's feed-delayed book); v1_2 carries the switch: truth = the venue-truth book at the arrival's exchange time, the book PostOnly is judged on, when it is complete there, otherwise the view book (counted) [OLD ENGINE ONLY (W12 item 2, 2 Dec): the session runtime does not read this key]"),
    Switch("fee_source", "LEGACY_COMPAT", note="presets in v1 / v1.1 / v1_2 / v1_3 / legacy_v0 (the backtester's own FEE_PRESETS); core in v1_4 (B2 step 4): the preset names are tier names of the core FeeSchedule (crypto_stat_arb.fees.FEE_TIERS) and every rate a run uses is that schedule's booked rate"),
    Switch("funding_source", "LEGACY_COMPAT", note="settler in v1 / v1.1 / v1_2 / v1_3 / legacy_v0 (funding_settler, mark = the record's mark price else the book mid, a settlement with no mark books 0 with source none); core in v1_4 (B2 step 5): the core FundingEngine books it, same mark rule, a book-mid mark is flagged FUNDING_MARK_FALLBACK and counted in every result, a settlement with no mark is flagged FUNDING_MARK_MISSING (blocking)"),
    Switch("margin_source", "LEGACY_COMPAT", note="model in v1 / v1.1 / v1_2 / v1_3 / legacy_v0 (margin_model.py decides breach and admission); core in v1_4 (B2 step 6): the core RiskEngine margin path decides (tiers, ledger collateral, cross, A9 fail-closed above the last tier, worst-case admission); above_last_tier is then redundant; transfers, isolated mode and a utilisation limit are refused"),
    Switch("ledger_source", "LEGACY_COMPAT", note="backtester in v1 / v1.1 / v1_2 / v1_3 / legacy_v0 (equity, cash P&L and the equity bridge from the float books); core in v1_4 (B2 step 7): from the core ledger at the common-timestamp marks, with the strict bridge, reconciliation and economics gate of the core (a run stops on a failed bridge or a failed gate unless equity_bridge is warn)"),
    Switch("resync_delay_s", "LEGACY_COMPAT", note="session runtime only (Phase D, owner 8 Nov): seconds trading stays suspended after a book goes invalid with no snapshot in the data, before the venue is resubscribed and resynced from the data's own state. ASSUMED. Ignored by the backtester runtime"),
    Switch("runtime", "LEGACY_COMPAT", note="backtester in every profile up to v1_4 (the backtester's own event loop); session in v1_5 (Phase D): the core TradingSession behind the QueueAwareVenueAdapter, fed by the canonical feed converter. Reference profiles refuse it; parity is v1_5 against v1_4"),
    Switch("trust_local_ts", "CALIBRATED", note="ASSUMED. True on both venues in v1 / v1.1 (a recorded local_ts is the receive time); v1.2 sets False per venue for the March data, whose local stamps are constructed (exchange + exactly 2.000 ms): the latency preset feed delay applies instead, one sample per exchange message"),
    Switch("maker.fill_through_prints", "LEGACY_COMPAT", note="False in v1 / v1.1 (a print through our price only burns queue); v1.2 sets True together with through_print_volume_limited: the order fills when a print goes through its price, limited by the print's volume. True alone (the full version) is refused at startup"),
    Switch("maker.through_print_volume_limited", "LEGACY_COMPAT", note="False in v1 / v1.1; v1.2 True: the through-print fill is limited by the print volume, one budget shared by every order the print went through"),
    Switch("maker.depletion_ledger", "LEGACY_COMPAT", note="False in v1 / v1.1 (a print netted against an earlier depth decrease drains nothing more: book-first leaves the queue ahead further back with size behind us, and trade_after_front uses the whole print); v1.2 sets True: the decrease records the head movement it applied, the print moves the queue only by the rest, and netted pairs with no other proof are counted"),
    Switch("maker.unknown_queue_dist", "CALIBRATED", note="floor in v1 (hand-set 25); v1.1: fitted on strictly earlier days, floor 0, flagged fallback 25 where the fit has no data (unknown_queue_fallback)"),
    Switch("dislocation", "LEGACY_COMPAT", note="absent in every profile up to v1_12; v1_13 (W6, owner decision 5 of 16 Nov) carries the block: dislocation episodes between the two venues' mids (rolling baseline, hysteresis), classed DATA / VENUE_EVENT / TRADEABLE / UNCLASSIFIED and recorded; NOTIFY-ONLY: nothing reads an episode, no action is wired; fail_closed is a definition and cannot be enabled; every threshold ASSUMED"),
    Switch("cost_records", "LEGACY_COMPAT", note="absent in every profile up to v1_13; v1_14 (W7 7.D only, owner 17 Nov) carries `estimate_at_decision: true`: each maker-taker signal row and its primary (maker) intent record gain an `estimate` dict, the pre-trade cost and edge terms the gate used, read from the same variables. It changes no decision; the other W7 keys are not built"),
    Switch("incident_capture", "LEGACY_COMPAT", note="absent in every profile up to v1_11; v1_12 (W2b, owner 17 Nov) carries the block: on a trigger the LIVE recorder cuts the last pre_seconds and the next post_seconds of the recording into its own small recording with a manifest (rule, window, frame counts, hashes, completeness). Read by the live feed service only; a replay never reads it; it changes no decision"),
    Switch("feed_health", "LEGACY_COMPAT", note="absent in every profile up to v1_10; v1_11 (W1, owner 17 Nov) carries the feed-health block: thresholds of the HEALTHY / DEGRADED / UNSAFE state model per (venue, instrument, stream), all ASSUMED; OBSERVATION only: the actions (block_new_quotes_on, withdraw_quotes_on) are none and feed_delayed_ms is null until the owner decides. actions.own_lag also takes no_new_quotes_hedge_venue and withdraw_quotes (concurrency order 12 Dec, C2; in no profile): they read the hedge venue's own lag, need feed_arrival_stamp live and timing.host_queue in a replay. Read by the session runtime only"),
    Switch("oms.residual.max_residual_age_ms", "LEGACY_COMPAT", note="Phase 3 Part 2 (owner 21 Nov, addendum 3): the shared residual clock, default 5,000 ms when absent (every profile; hash unchanged); uses: hedge chain age, plan residual bound, unwind urgency, working-unwind wait, the policy report; refused when longer than the breaker's net_exposure_s"),
    Switch("execution.budgets", "LEGACY_COMPAT", note="Phase 3 Part 2 (owner 21 Nov; key path coordinator 21 Nov): hedge {retries, max_slippage_bps} and emergency {unwind_attempts, max_slippage_bps}; absent (every profile) = off, the old keys rule; on = the fields rule and are written into hedge_faults.max_retries, execution.hedge.max_slip_bps, hedge_faults.unwind_max_attempts, hedge_faults.unwind_band_bps; a disagreement refuses at load; entry block absent. CHANGES BEHAVIOUR once a value differs: OFF in v1_18"),
    Switch("execution.hedge.schedule", "LEGACY_COMPAT", note="Phase 3 Part 3 (owner decision 4): fast (default, also when absent) | capped_chunks | slices; non-fast accepted at load and REFUSED by the session runtime (NOT APPROVED: scheduled slices in the OMS are not built). OFF (fast) in v1_18"),
    Switch("execution.hedge.depth_short_flag", "LEGACY_COMPAT", note="coordinator queue item 2 (owner 3 Dec, Option 2 B02-1): absent/false (default) | true = the size_aware hedge cap on a book of 2+ levels covering less than the hedge size is counted (hedge_cap_depth_short) and its HEDGE_CAP_SIZE_AWARE event says depth_short; record only, the cap is unchanged"),
    Switch("execution.hedge.full_book_cost", "LEGACY_COMPAT", note="build instructions of 7 Dec, Steps 3b to 3d: absent/off (default, every profile) | record = every hedge chain writes one HEDGE_CHAIN_BOOK_COST ledger row: the walk of its size over every venue's book but the maker's (split_taker), inside each venue's cap, read from the book the hedge decision reads (net of our own takes), with each venue's refusal reason (stale, crossed, state, gap class) and NO_VENUE / DEPTH_SHORT with the remainder. Record only: no order, price, size, route or P&L figure reads it (later ledger_event_id values move, as with any added row)"),
    Switch("execution.hedge.cost_estimate", "LEGACY_COMPAT", note="build instructions of 7 Dec, Steps 5c and 5d: absent/off (default, every profile) | record = the hedge chain's HEDGE_CHAIN_BOOK_COST row and the route record carry an estimate block: static_walk_bps, fee_bps, arrival_bps (p50, p75, p95 per hedge venue from execution.hedge.cost_table {path, sha256}, an arrival-cost table read for its arrival rows alone), impact_bps (missing until fitted), latency_used_s and a confidence (fitted, assumed, stale, insufficient; stale after execution.hedge.cost_table_max_age_days, ASSUMED 30). Record only: nothing sizes or routes on it and no limit reads it"),
    Switch("execution.hedge.plan_choice", "LEGACY_COMPAT", note="build instructions of 7 Dec, Step 7: absent/off (default, every profile) | shadow = at every hedge decision the candidate plans (each hedge venue alone, all together, each price cap of execution.hedge.plan.caps_bps, one shot or chunks) are scored J = expected cost + tail x tail cost + residual x unhedged residual + deadline x P(miss) by ems.venue_selector.split_hedge(plans=...) and written, with every rejected candidate and the reason the winner won, on the HEDGE_CHAIN_BOOK_COST ledger row and in the hash-chained route record (routing.mode shadow); nothing that trades reads it | enforce = a TEST profile only (refused at start elsewhere): when the winner is the fixed hedge venue alone in one shot its price cap tightens the hedge child's cap, never loosens it; any other winner falls back to the fixed pair. The plan block's caps, chunks, deadline and weights have no default and are ASSUMED until fitted. Taking only 8 Dec audit gaps: plan.enforce_scope cap (default, as before: enforce only tightens the fixed venue's cap) | plan (enforce only, TEST profiles) = enforce SENDS the winner: one chain per venue piece at the plan's limit, later chunks as scheduled rows; plan.weights.unknown_term_bps (absent = 0, as before) prices an unknown arrival or risk term in J."),
    Switch("execution.hedge.ioc_policy", "LEGACY_COMPAT", note="build instructions of 7 Dec, Step 7d: absent/off (default, every profile) | shadow = each hedge attempt records the limit the latency-aware IOC policy (ems.ioc_policy, through ems.ioc_runtime.IocRuntime) would send, in HEDGE_CAP_IOC_POLICY; the child keeps the cap rule's price | enforce = a TEST profile only: the child's limit is the policy's, on the grid, never looser than the cap rule's; a cap the law says cannot be reached keeps the rule's price. Needs execution.hedge.flicker_model (a fitted flicker law file; none is in the repository on 7 Dec) and v0_bps"),
    Switch("arb.clip_binding_counters", "LEGACY_COMPAT", note="coordinator queue item 3 (owner 3 Dec): false (default) | true = the maker-taker paths count clip_binding (the EMS coverage maker_* sizing fields, false zeros otherwise) without arb.sizing_record; a switch because counting always changes v1_18's coverage file"),
    Switch("oms.residual_events_on_change", "LEGACY_COMPAT", note="ON in v1_20 (owner 9 Dec: \"yes turn both switches on in v1_20\"); coordinator queue item 4 (owner 3 Dec, H04 case B): absent/false (default: a RESIDUAL_* row on every evaluation) | true = a row only when the plan state, residual, unwind attempts or open unwind orders change (repeats counted as residual_events_suppressed)"),
    Switch("oms.okx_postonly_cancel_source", "LEGACY_COMPAT", note="coordinator queue item 5 (owner 3 Dec, B3 wiring of core fb35066): absent/false (default: an OKX post-only cancelled by the venue stays unmapped, fail closed) | true = OKX cancelSource 31 maps to a post-only reject in the private stream router (real-order sessions only)"),
    Switch("operations", "LEGACY_COMPAT", note="2 Jan 2027 (order F22, part 2): paper_markouts true in v1_20 (owner 2 Jan), absent/false in every other profile (a paper session writes no price moves after its fills) | true = worked out at the session's end from its own messages and fills, on the venue's matching time in an order session and on our clock with simulated venues, into session_markouts_decomposed.jsonl and the manifest's markout_decomposed; records only; a replay writes its own and lists the switch as not applied. 31 Dec (order F16b, step 1): skip_ioc_fee_read absent/false in every profile (Binance USD-M: after an IOC order the account's trades are read before the answer is handed back) | true = that read is not sent; nothing in the books uses it; real adapters only, a replay lists it as not applied. 23 Dec (owner's follow-up order, F5): disk_space absent in every profile | {warn_mb, hold_mb, every_s} = the free space of the order journal's volume is recorded at the start and every every_s (DISK_SPACE), a warning below warn_mb and no new risk below hold_mb (hedges, unwinds, cancels and closing quotes go on); values ASSUMED; paper and order sessions only, a replay never reads it. Concurrency order of 12 Dec, C1: hedge_contention_record absent/false in every profile | true = one HEDGE_CONTENTION row per hedge (the hedge venue's lag and queued frames when the cap is computed, the request that ended last) and one ORDER_REQUEST_TIMING row per order request (how long the loop was blocked); record only. P10 / P8 (owner 3 Dec): absent (v1_18, v1_19 and earlier; v1_20 sets persist_stops and operator_control, owner 6 Dec; v1_21 and v1_22 set paper_events_from_recording, v1_20 too since 2 Jan 2027 (owner: 'Yes, turn it on'); v1_20, v1_21 and v1_22 set monitor_session_state and economics_open_basis, owner 7 Dec, v1_22 the latter since 5 Dec) | a block of switches, each OFF unless set: alerts_outbound (false | file = <run_dir>/alerts.jsonl | telegram = the file + the Telegram Bot API, token and chat id from CMFT_TELEGRAM_BOT_TOKEN / CMFT_TELEGRAM_CHAT_ID only), operator_control (the control-file path for the three operator resets), persist_stops (kill switch and breaker latched across a restart; UNWIND_NO_VENUE_ALARM and the HEDGE_ALARM hold restored), monitor_session_state (kill switch, breaker and residual in the live 1 s monitor), lot_residual_alarm_blocks (HEDGE_LOT_RESIDUAL_ALARM holds new risk and clears with the residual), economics_open_basis (the P8 open-basis term in the plan-vs-equity check), okx_account_tiers (owner 3 Dec, decision 2: the OKX account rules from the account tier read at start; a failed read refuses the start), fee_normaliser (close-out item 1: 15 Oct item 4's venue-fee normaliser in the testnet account snapshots; off = every fee a quote fee, as before), economics_plan_tolerance (close-out item 2: plan-vs-equity tolerance 1e-6 + one tick x sum |q|, else the fixed 1 USDT), venue_max_size_from (close-out item 3: a contract-master dump folder; the instrument rows take each venue's max limit and market order size; price bands not set); testnet_three_venues (client proof step 5b, owner 3 Dec: the testnet factory accepts more than two venues and OKX; the session's step 8 start rules and the key check still apply); session_states (8 Dec gaps, batch 5, EMS #8: one named session state, STARTING / RUNNING / NEW_RISK_BLOCKED / FLATTENING / KILLED, a SESSION_STATE row at each change; record only); order_verdict_record (8 Dec gaps, batch 5, EMS #4 and #9: one ORDER_VERDICT row per package the session decided, ALLOW or REFUSE with the stop, and each venue book's sequence, event id, exchange and receive times, age and state, the worst feed-health state and the expected arrival; record only). 8 Dec gaps, batch 6 (Step 13c): hedge_path_timing true = the wall-clock stage hedge_fill_to_submit_ns (a maker fill's hedge chain opening to its first hedge send in the same event) and a count of first sends at a later event, in the latency report; record only; absent = off"),
    Switch("breaker.count_per_maker_order", "LEGACY_COMPAT", note="owner 3 Dec ('yes, use your recommendations for all decisions'; coordinator decision 1): absent/false (today: the breaker counts the first outcome of each hedge CHAIN, so one maker fill in 4 parts can count 4 failures) | true = at most one failure per maker order (parent); a success counts only while nothing was counted for that parent. v1_19: true (owner 3 Dec: 'yes, turn it on in v1_19')"),
    Switch("oms.book_gate_rule", "LEGACY_COMPAT", note="K3B phase 2 step 7 (owner 2 Dec): absent in every profile (every venue's book must be valid, today); valid_pair = an invalid book is hidden from the strategy while at least two books are valid, and a resting quote hedged on a hidden venue is withdrawn; replay only (refused in paper); OFF until a three-venue profile turns it on"),
    Switch("oms.session_limits", "LEGACY_COMPAT", note="arrival_buffer_frames (owner 12 Dec, concurrency additions 2): absent (off) in every profile | N = the live feed's arrival queues hold at most N frames; a full book queue is discarded, counted and the book reloaded (FEED_BACKLOG), a full trade queue makes the reader wait and drops nothing; live feed only, a replay has none. Rest: absent in every profile up to v1_9; v1_10 (owner 16 Nov, Order 3) carries the approved limits: order_rate (A1), daily_loss_stop_usdt_per_sol_of_clip (A2), clock_offset (A3), margin_warning (A4), missing_marks_kill_s (A5), tier_table (A6), verify_account (A8). Read by the session runtime only; each has a counter and a LIMIT_STATE event. Each is a REAL_ORDER_REQUIRED row"),
    Switch("oms.session_limits.loss_stop_abs_usdt", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1f: absent (off) in every profile; {session: USDT, per_venue: {venue: USDT}} (negative figures, no default) adds a loss stop in USDT beside the per-SOL daily stop: session P&L against the session's first evaluation (not taken again at 00:00 UTC) and each venue's cash plus position at its mid; at or below a limit the same latched kill switch (LIMIT_STATE session_loss_stop / venue_loss_stop). Figures ASSUMED until the owner sets them. Set per run or in a TEST profile only"),
    Switch("oms.cancel_on_disconnect", "LEGACY_COMPAT", note="15 Oct item 1 (owner 3 Dec): absent (OFF) in every profile. {window_s, refresh_s, venues, bybit_account_dcp}: a live session arms each venue's cancel on disconnect before its first order (a refusal stops the start), re-arms it every refresh_s (at least three re-arms per window), and trips the kill switch once (keep_risk_reducing) when a venue's last good arm is window_s old. BINANCE countdownCancelAll per symbol; BYBIT DCP (institutional accounts only: refused unless bybit_account_dcp true; the dcp websocket topic is not subscribed by this build, UNVERIFIED); OKX cancel-all-after (UNVERIFIED until a demo drill). Live sessions only: a replay never reads it"),
    Switch("oms.stream_amended_fills", "LEGACY_COMPAT", note="13 Dec (owner: 'fix the amended-quote delay'): absent (off) in every profile (a private-stream fill of an amended quote waits for a venue query) | [BYBIT] = a fill that fits our own record of the quote is booked and hedged first, the venue asked after; BYBIT only, other venues UNVERIFIED and refused; live private streams only (in a replay it only changes what timing.host_queue models)"),
    Switch("oms.order_gateway", "LEGACY_COMPAT", note="Concurrency order 12 Dec, C3: absent/false in every profile (each order request and order query of a real adapter runs on the event loop and blocks it) | true = worker threads make the network calls: per venue one reserved connection for hedges, unwinds, cancels and queries and one for quotes and amends; requests of one order id never overlap; a queued amend is dropped for a newer one or a cancel; a quote that waited is tested again before it is sent; all state changes stay on the loop. Orders-sending sessions only; a replay already delivers answers late; CHANGES ORDER TIMING"),
    Switch("session.private_first", "LEGACY_COMPAT", note="Concurrency order 12 Dec, C4a: absent/false in every profile | true = a private venue message already received is applied before the next market frame: market frames are processed one at a time with two turns of the event loop before each. Paper and live sessions; a replay lists it as not applied; CHANGES PROCESSING ORDER"),
    Switch("oms.hedge_lag_cap", "LEGACY_COMPAT", note="Concurrency order 12 Dec, C4b: absent (off) in every profile | {budget_ms (ASSUMED), table [[lag_ms, bps], ...] (fitted drift quantile), quantile, source} = before a hedge's cap, queued frames of the hedge venue's book are applied (book only) for at most budget_ms, then the cap's allowance is widened by the table's value for the lag left, never past execution.hedge.max_slip_bps; a hedge is never refused or held for it; CHANGES HEDGE PRICES"),
    Switch("oms.persistent_http", "LEGACY_COMPAT", note="15 Oct item 2 (owner 3 Dec): false (default, every profile: a new TLS connection per venue REST call) | true = one kept-alive connection per venue host (testnet.PersistentHttp, certificate verification unchanged); a GET that fails on a reused connection is retried once on a fresh one, a POST is never resent (ConnectionError, settled by a query). Live sessions only"),
    Switch("oms.account_fee_check", "LEGACY_COMPAT", note="absent in every profile up to v1_8; v1_9 (owner 13 Nov) true: a declaration only (a backtest has no account to read): a live or paper session started with this profile reads the account's SOLUSDT maker/taker rates on both venues and refuses to start if they differ from fee_presets. REQUIRED for any profile used with real orders (crypto_stat_arb.config.REAL_ORDER_REQUIRED)"),
    Switch("oms.cancel_owed_resends", "LEGACY_COMPAT", note="owner 23 Nov (cancel race): absent (0, today's behaviour) in every profile | N = a cancel the venue rejected while the order stays resting is re-sent by the OMS up to N times (fresh idempotency key per attempt), then one CANCEL_OWED_UNRESOLVED alarm; N below oms timeouts max_queries; CHANGES CANCELS, OFF until the owner decides"),
    Switch("oms.aggressive_unwind_band_bps", "LEGACY_COMPAT", note="owner 3 Dec (item 2): absent = after the residual clock the AGGRESSIVE unwind is an unbanded MARKET IOC (today) | bps = it stays a LIMIT IOC at the touch -/+ this band (30 = 2 x unwind_band_bps for v1_18, ASSUMED); CAN CHANGE FILLS"),
    Switch("oms.exhausted_flatten", "LEGACY_COMPAT", note="owner 3 Dec (item 3): absent/false = an unwind-exhausted plan stays plan-managed and the kill sends nothing (today) | true = the breaker's net flatten includes its residual, and at the kill the OMS hands it to ONE flatten plan unless the breaker took it; the alarm stays; CAN CHANGE FILLS"),
    Switch("oms.unwind_no_venue_alarm", "LEGACY_COMPAT", note="owner 30 Nov (H04 case B: every unwind venue untradable; R1 + R2 approved, R3 not), built 2 Dec: absent (false, today's behaviour) in every profile | true = after max_residual_age with no tradable unwind venue a persistent UNWIND_NO_VENUE_ALARM (blocks new risk, operator reset, trips the breaker's failed-unwind rule) and, at kill_after, EXPOSURE_OPEN_NOT_FLATTENED with the confirmed and possible exposure; no order is sent"),
    Switch("sor", "LEGACY_COMPAT", note="SOR AND DESK ORDER (owner 5 Dec): absent in every profile (nothing built) | a block: parent (one desk parent order worked by the session: side, target_usd, purpose, duration_s, lookback_s, participation 0.05, entry_min_usd 20000, cost_band_bps, venues), parent_max_residual_base, parent_hedge_deadline_s (one residual ledger per parent), margin (plan 0.5 / pause 0.6 of initial margin incl. pending), venue_budgets (40/30/20/10, ASSUMED), stp (self-trade prevention mode by purpose), liquidation_blocks; desk numbers ASSUMED"),
    Switch("sor.route_checks", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1b: absent (off) in every profile; true = the route inputs evaluate account_confirmed and position_mode_ok (the start-up account verification row; none in a replay), margin_reserved (free margin at the last margin evaluation against the leg's extra initial margin) and pair_owner_ok (the open pairs hold the position a reducing leg closes), and a check with no input REFUSES the venue (not_evaluable_passes empty). In a replay every venue is then refused in the route record; with routing mode shadow the fixed pair still trades. Set per run or in a TEST profile only"),
    Switch("sor.route_health", "LEGACY_COMPAT", note="8 Dec gaps, batch 6 (Implementation Plan EMS #1, venue health inputs): absent (off, every profile: the route inputs carry no health checks and the route record is unchanged) | {ack_ms_max, reject_rate_max, window (default 200), min_answers (default 20), label} = the OMS keeps each venue's last window first answers to a sent order (delay from SENT to the first answer, rejected or not) and the route inputs add ack_delay_ok (the median delay at most ack_ms_max) and reject_rate_ok (the reject share at most reject_rate_max); a failing check refuses the venue (ACK_DELAY_HIGH, REJECT_RATE_HIGH); fewer than min_answers = not judged, passes. Thresholds are the desk's (no default). CAN CHANGE THE ROUTE when routing is enforced; run input, set per run"),
    Switch("sor.parent.child_caps", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1a (the registry row was missed in the 1a commit and is added with Step 5): absent (off) in every profile; {band_usd, printed_window_s} applies the desk's three market caps to each child of the desk parent at dispatch: the largest child in USD, 10% of the volume printed in the window, and the share of the displayed depth inside the cost band; the slice records the cap that bound. Both figures are the desk's (no default). Run input, set per run"),
    Switch("sor.parent.breaker_hold", "LEGACY_COMPAT", note="owner 8 Dec (\"Yes, hold them\"): absent (off) in every profile; true = a PAUSED or TRIPPED circuit breaker (allow_signal, as for a strategy signal) holds the desk parent's new-risk slices (purpose not risk-reducing, ems/intent.PURPOSE_REDUCES_RISK): one PARENT_SLICE row (why BREAKER_HOLD) per slice time held, PARENT_BREAKER_HOLD_END when it allows again; hedges, unwinds and flattens of the parent's fills are not held; after the hold the parent is behind and the gap goes out as a capped IOC (behind_ioc). Needs the breaker. Run input, set per run"),
    Switch("sor.parent.amend", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1g: absent (off) in every profile; {at_s, target_usd} changes the desk parent's target once, at_s seconds after it opened, through ExecutionLayer.retarget: only a REDUCTION is applied (an increase needs a new parent's admission checks and is refused and recorded); the slices not yet due are rescaled to end at the new quantity (PARENT_AMENDED / PARENT_AMEND_REFUSED). Run input, set per run 8 Dec audit gap 1g: increase admit (absent = refuse, as before) runs the start checks of a new parent for the time left (ExecutionLayer.admit_parent_increase: participation on what is left to trade, symbol cap, gross limit and venue room on the increase); an entry parent over a cap is reduced to fit."),
    Switch("sor.parent.algo.profile_sessions", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1g: absent in every profile (a VWAP parent then needs profile_shares, as before); a list of recorded session folders = the session loads the VWAP profile itself at start (venue_selector.volume_profile reads their TRADE rows), records PARENT_PROFILE_LOADED, and declines the parent when the profile holds the parent's own UTC day or a later one (look-ahead). Run input, set per run"),
    Switch("execution.hedge.adaptive_schedule", "LEGACY_COMPAT", note="Optimal-execution order of 11 Dec (owner: \"build the hedge-leg controller too\"; the note's scope of 8 Dec names the switch): absent/off (default, every profile) | shadow = at each maker fill's hedge decision one HEDGE_ADAPTIVE ledger row records the child the controller would send (venue_selector.adaptive_child, outright risk: the 30 s sigma of the hedge venue's mid, eta from the walk of the hedge side of the decision book, lambda = 3 eta0 / (sigma0^2 T0^2)) beside what was sent; nothing sent changes, no row or timer is added | enforce (TEST profiles only, refused at start elsewhere) = the hedge of each maker fill goes out as the controller's children, re-solved every dt_s from what is left, each an ordinary capped IOC chain (cap, retries, unwind, residual clock unchanged); the last decision at or before the hedge deadline = min(residual clock, breaker net-exposure limit, the parent's hedge deadline) less round_trip_s takes everything left; any unknown input, the last of max_pieces, or T* within one interval = everything now (today's single hedge). Not with a 9B schedule (enforce), a hedge split or plan enforce_scope plan. Does not react to the price path"),
    Switch("execution.hedge.adaptive_schedule_settings", "LEGACY_COMPAT", note="11 Dec: given with adaptive_schedule shadow or enforce, and only then. Required: normal_horizon_s (T0), eta0, sigma0, dt_s, round_trip_s, label (who, when, which days). Optional: risk_basis (outright only), kappa_tau_max, change_band, delta, eta_source book | book_fit (with depth_form, N3a only past the displayed book), fixed_inputs, max_pieces. All values ASSUMED until fitted; run input, set per run"),
    Switch("sor.parent.one_leg", "LEGACY_COMPAT", note="Optimal-execution order of 11 Dec (owner: \"One-leg parent orders\"): absent/false (default, every profile: sor.parent.hedge_ratio must be -1.0, a one-leg parent is refused as before) | true = with hedge_ratio 0 and an algo (twap or vwap) the parent buys or sells an outright quantity on its maker venue with no hedge leg: each child goes through OMS.execute(quote_side, one_leg) (one child, no hedge spec, no hedge, no unwind; behind = a PRIMARY IOC at the parent's cap); admission, holds and caps book one leg; a strategy's hedged package is never its increment (PARENT_ONE_LEG); the adaptive controller (risk_basis outright only) reads the execution venue's mid and the side its child takes; PARENT_* rows carry one_leg. Its fills are real net exposure: the breaker, the risk limits and the residual clock of OTHER plans still apply. Router per_slice refused. Run input, set per run"),
    Switch("sor.parent.algo.adaptive", "LEGACY_COMPAT", note="Optimal-execution note of 8 Dec, Step S1: absent/off (default, every profile) | shadow = every PARENT_SLICE row of an algo parent carries `adaptive`: the child the speed controller would send (venue_selector.adaptive_child: kappa = sqrt(lambda sigma^2 / eta), T*, tau = min(T*, time left), x_next = x sinh(k (tau - dt)) / sinh(k tau) with the discrete urgency), its inputs (sigma of the hedge mid or the net gap, eta from the consolidated hedge-side book net of own takes, eta_flow), status and units; nothing sent changes | enforce (TEST profiles only, refused elsewhere at start) = the adaptive child less what works is the slice size before the caps; the last decision before the deadline takes as a capped IOC; a fallback keeps the fixed schedule. Does not react to the price path; no learnt policy"),
    Switch("sor.parent.algo.adaptive_settings", "LEGACY_COMPAT", note="Optimal-execution note of 8 Dec, S1 amendments a to g: given with adaptive shadow or enforce, and only then. Required: risk_basis outright | gap, normal_horizon_s (T0), eta0, sigma0 (lambda = 3 eta0 / (sigma0^2 T0^2), never typed in), label (who, when, which days). Optional: kappa_tau_max, change_band, delta, eta_source book | flow, flow_y {VENUE: {y, delta}}, dt_s, min_notional_usd, max_children, own_refill_tau_s, fixed_inputs (8 Dec, S3 arm fixed kappa: true = sigma0 and eta0 in place of the measured sigma and eta, both still recorded). All values ASSUMED until fitted; run input, set per run. N4 (10 Dec), each absent = today: risk_source settings | measured with risk_table {var_bps2_per_s, half_life_s?, status OBSERVATIONAL, source} (outright: the variance; gap: OU over the time left; gap with no table = urgency zero); eta_source book_fit with depth_form {b, delta, band_bps, qd_max, status, source} (N3a only past the displayed book, never added to the walk); cross_venue {coef_now, coef_10s, coef_60s, source} (record only)"),
    Switch("execution.hedge.adaptive_schedule_settings.eta0_basis", "LEGACY_COMPAT", note="Block G, 11 Dec (G8): {dt_s, venue, side bid | ask | both (the book side walked), quantity_rule, days [YYYY-MM-DD]}: the basis eta0 was measured on (book eta is proportional to dt). Absent: shadow records 'eta0 basis not stated' and enforce is refused. Enforce needs dt_s = the controller's dt_s and venue = the hedge venue (checked at session start); side both (owner 12 Dec: a hedge leg walks either side, so a one-sided basis is refused at start); shadow records any mismatch per decision. Enforce is also refused with delta != 1 or eta_source book_fit (G1e: sinh path, non-linear horizon). Run input, absent in every profile"),
    Switch("sor.parent.algo.adaptive_settings.eta0_basis", "LEGACY_COMPAT", note="Block G, 11 Dec (G8): the same block for the parent controller (pair and one-leg). Own basis: dt = adaptive_settings.dt_s or the slice interval; venue = the hedge venue(s) (one-leg: the execution venue); side = the book side walked (pair buy: bid; one-leg buy: ask). Absent or different: enforce refused at start, shadow records the check on every slice. Enforce also refused with delta != 1 or eta_source book_fit (G1e). G5: a pair parent's risk_basis must be gap, a one-leg parent's outright (refused otherwise, any mode). Run input, absent in every profile"),
    Switch("execution.hedge.adaptive_schedule_settings.sigma0_basis", "LEGACY_COMPAT", note="Owner 12 Dec (Block G follow-up): outright | gap, the risk sigma0 measured. A hedge leg carries outright risk: absent or gap = enforce refused at start, shadow records the check on every row. Run input, absent in every profile"),
    Switch("sor.parent.algo.adaptive_settings.path", "LEGACY_COMPAT", note="Block G, 12 Dec (G1d): absent (default, every profile) = the sinh path over min(T*, time left) | exact = the exact path at delta <= 1 over the time left (venue_selector.exact_path_rate), no T* cut; the book eta is read as the curve's cost at the average rate (ASSUMED). Lifts the G1e refusal for delta != 1, not for book_fit. Refused with kappa_tau_max, change_band, eta_source other than book, liquidity_timing or delay_drift use. Not a hedge-leg key (G1c: under the threshold there). Run input"),
    Switch("sor.parent.algo.adaptive_settings.sigma0_basis", "LEGACY_COMPAT", note="Owner 12 Dec (Block G follow-up): outright | gap, the risk sigma0 measured; must equal risk_basis (pair parent gap, one-leg parent outright). Absent or different: enforce refused at start, shadow records the check on every slice. Run input, absent in every profile"),
    Switch("sor.parent.algo.liquidity_timing", "LEGACY_COMPAT", note="N4b (10 Dec; Almgren 2012): absent (default, every profile) | {g, m_min, m_max, half_life_s, jump_band, label[, eta_normal]} = the adaptive child times m = clamp((eta_normal / eta)^g, m_min, m_max) (venue_selector.liquidity_multiplier; eta_normal = eta0 unless given); m = 1 on the last decision, when the time left is not longer than the depth's reversion half-life (N3d), or when sigma and eta both rose by more than jump_band; later slices re-solve from what is left. Needs adaptive shadow or enforce (enforce: TEST profiles only). g, m_min, m_max ASSUMED"),
    Switch("sor.parent.algo.arrival_depth", "LEGACY_COMPAT", note="N4c (10 Dec): absent (default) | {ratio in (0, 1], label} = the adaptive controller's book walk (book_eta) scales every displayed quantity by the arrival-to-decision depth ratio (N3e, L2 depth persistence; not order survival). Needs adaptive shadow or enforce"),
    Switch("sor.parent.algo.delay_drift", "LEGACY_COMPAT", note="N4d (10 Dec): absent/off (default) | {mode record | use, rate_bps_per_s, window_s, bps_at_delay, delay_ms, label} = record: the expected waiting drift of the slice (rate x dt) and the per-fill delay drift at delay_ms (N3b sub-100 ms cut) in the adaptive record; use: the rate enters adaptive_child as a linear holding cost (front-loads). The rate must name its window (N3b is concave). Needs adaptive shadow or enforce"),
    Switch("sor.parent.new_risk_hold", "LEGACY_COMPAT", note="8 Dec gaps, batch 5 (Implementation Plan EMS #5): absent/false (every profile: a parent slice passes the new-quote stops) | true = every stop that blocks a new quote (flattening, breaker, missing margin price, dust bound, feed health, recorder lag, private stream, the session stops) holds a new-risk parent's slice, PARENT_SLICE why NEW_RISK_HOLD:<stop>; hedges, unwinds and risk-reducing parents never held. CHANGES WHAT IS SENT when a stop is on"),
    Switch("sor.parent.algo.child_tactic", "LEGACY_COMPAT", note="Optimal-execution note of 8 Dec, S3 arm chunks: absent/rest (default, every profile: on schedule rests post-only, behind takes) | ioc = every child of the parent is sent as the behind path's price-capped IOC (IOC_CAPPED at the parent's cap, depth-capped as behind). Changes what is sent: TEST profiles only (refused at start elsewhere)"),
    Switch("hedge_faults.duplicate_report_prob", "LEGACY_COMPAT", note="8 Dec (audit 2.3), simulated venue only: absent/0 (every profile) | p = each fill report is sent twice with probability p (the OMS must book it once). Fault-arm input, never a profile setting"),
    Switch("hedge_faults.cancel_race_prob", "LEGACY_COMPAT", note="8 Dec (audit 2.3), simulated venue only: absent/0 (every profile) | p = a cancel is held cancel_race_s (default 0.5 s) with probability p; an order that fills or ends first gets REJECTED 'cancel target is not open'. Fault-arm input"),
    Switch("hedge_faults.amend_reject_prob", "LEGACY_COMPAT", note="8 Dec (audit 2.3), simulated venue only: absent/0 (every profile) | p = an amend (replace) is rejected with probability p and the old order stays. Fault-arm input"),
    Switch("hedge_faults.outages", "LEGACY_COMPAT", note="absent/() in every profile: static windows [{venue, start_ts, end_ts, kind}] (host clock, s) in which orders to that venue do not work; the YAML / --set list form is parsed to hedge_faults.Outage since 8 Dec (audit 2.3: rule-placed windows, step2_tokyo/disconnect_windows_rule_8dec.json). Fault-arm input"),
    Switch("oms.unwind_maker_venue_first", "LEGACY_COMPAT", note="REMAINING ORDER 4 Dec, Part 1.1 (owner): absent (false: the configured venue order) in v1_19 and earlier; true in v1_20 (owner 6 Dec), v1_21 and v1_22 | true = an ENTRY plan's unwind tries its maker venue (the position) first (a closing plan keeps the configured order and completes the close reduce-only, owner 4 Dec 21:30); the other venue only if the maker venue cannot unwind (no tradable book, below its minimum, order refused), then with UNWIND_ON_FLAT_VENUE_ALARM (a record, no hold); an unfilled maker-venue unwind is retried there; reduce-only flag unchanged (F05 b)"),
    Switch("oms.restart_adopt_resting_orders", "LEGACY_COMPAT", note="restart fix, Step 2.4 finding 2 (owner 10 Dec \"fix the three restart defects\"): absent/false in every profile (today) | true = after a restart the recovered parent children are parent children again (OMS.parent_of_plan: the parent child life, no S0 reprice) and every recovered post-only order the venue still holds is adopted with its resting life re-armed from its ORIGINAL ack (else send) time; a life already over is cancelled at the restart (RESTART_ORDER_ADOPTED per order); acts only where the restart reconciliation runs: a replay with --restart-at, or a testnet paper session restarted from its plan store (an INTERNAL_PAPER restart never reaches it); CAN CHANGE FILLS after a restart; NOT to be turned on before the parent resume (finding 1): adopted orders fill outside the new parent's count"),
    Switch("oms.restart_never_placed_after_s", "LEGACY_COMPAT", note="restart fix, Step 2.4 finding 3 (owner 10 Dec): absent in every profile (today: the recovered order is queried at once and its plan's restart problem never clears) | seconds > 0 = a recovered order never acknowledged is queried no earlier than its send time plus this wait; unknown to the venue then = RESTART_ORDER_NEVER_PLACED (terminal, zero fill), its plan leaves the restart gate and the gate opens if nothing else holds it; acts only where the restart reconciliation runs: a replay with --restart-at, or a testnet paper session restarted from its plan store; NOT to be turned on before the parent resume (finding 1): an opened gate lets the parent redo its full target"),
    Switch("oms.unwind_leave_closable", "LEGACY_COMPAT", note="ON in v1_20 (owner 9 Dec: \"yes turn both switches on in v1_20\"); Step 8b finding (30 Oct w2 under enforce: a 0.01 SOL remainder below every venue minimum latched the kill switch) and the owner's option (a), 7 Dec 2026: absent (false: today) in every profile | true = an unwind that would leave a remainder no other unwind venue can close is lowered one lot at a time until it can (UNWIND_ROUNDED_TO_CLOSABLE), or skipped on this venue (remainder_not_closable) so the next venue takes it all; flatten plans unchanged; CAN CHANGE FILLS"),
    Switch("oms.hedge_clock_venue_time", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1e: absent (false: the hedge chain's deadline clock and the plan's residual clock start when the maker fill is received) in every profile; true = they start at the venue's execution time of the maker fill when the order update carries one earlier than its receipt, and HEDGE_CHAIN_OPENED gains clock_basis, clock_start_ts_ns and notification_delay_ns. Can change decisions (a hedge is late sooner by the notification delay). Set per run or in a TEST profile only"),
    Switch("oms.order_purpose", "LEGACY_COMPAT", note="Build instructions of 7 Dec, Step 1c: absent (false: only a parent order's children carry a purpose) in every profile; true = every order the OMS sends carries a purpose from its kind: entry, exit (a closing quote), hedge, residual (an unwind), emergency (a flatten plan's order). The label follows the order's risk flags, so no request changes rate tier; request records gain `purpose`. Set per run or in a TEST profile only"),
    Switch("oms.maker_ack_deadline", "LEGACY_COMPAT", note="off in every profile up to v1_8 (a sent PostOnly quote with no answer stays SENT, unwatched); v1_9 (owner 13 Nov) ON: it is watched from the send and, unanswered, queried, TIMED_OUT, kill switch. REQUIRED for any profile used with real orders (crypto_stat_arb.config.REAL_ORDER_REQUIRED)"),
    Switch("arb.close_reservation", "LEGACY_COMPAT", note="F05 (owner 20 Nov): false (default, every profile; v1_16 writes it false) | true = closing quotes sized from the OMS's per-pair closable quantity, reserved until they end, reduce-only by the venue position; needs close_pairs"),
    Switch("arb.close_triggers", "LEGACY_COMPAT", note="F05 (owner 20 Nov): [edge] (default) | any of edge, time_stop, funding, inventory_limit, margin_limit, end_of_session; a non-edge trigger rests the closing quote at the maker touch (ASSUMED); needs close_pairs"),
    Switch("arb.max_pair_hold_s", "LEGACY_COMPAT", note="F05: the time_stop trigger's pair age, ASSUMED; 0 = off"),
    Switch("arb.funding_close_lead_s", "LEGACY_COMPAT", note="F05: the funding trigger fires within funding_window_s + this before a funding time, ASSUMED; 0 = the window alone"),
    Switch("arb.end_of_session_utc_s", "LEGACY_COMPAT", note="F05: the end_of_session trigger's UTC second of day, ASSUMED; -1 = off"),
    Switch("arb.close_unfilled_after_s", "LEGACY_COMPAT", note="F05: a closing quote resting longer is reported once as CLOSE_UNFILLED (no aggressive exit), ASSUMED; 0 = off"),
    Switch("oms.pair_positions", "LEGACY_COMPAT", note="14 Dec (owner: 'build the pair_positions fix'): absent = recompute (every profile: the open pairs are added up from the fills of every plan of the session at every read, slower with the session's age) | incremental = kept up to date, only touched plans are added up again (same answers) | check = both, compared, a difference stops the run. Read only with arb.close_reservation on"),
    Switch("oms.running_totals", "LEGACY_COMPAT", note="14 Dec (owner's D0: a session must not get slower with its age): absent = recompute (every profile: the ledger's account sums and event counts, the risk check's exposure and the search for unfinished plans read every event and every plan of the session at every use) | incremental = kept up to date, only new events and touched plans are read (same answers) | check = both, compared, a difference stops the run"),
    Switch("oms.fill_one_save", "LEGACY_COMPAT", note="ON in v1_20 (owner 17 Dec: 'Turn it on'); built 16 Dec (owner: 'Yes, saves first'; hedge path proposal 1): absent = false (every other profile: each row of the plan store goes to the disk in its own step, seven before a hedge leaves) | true = a report with a fill writes its rows and its hedge's in one step before the hedge is sent, and the rest in one at its end; same rows, same order, a failed save stops the send. No effect without a plan store (a replay has one only with --restart-at)"),
    Switch("oms.message_one_save", "LEGACY_COMPAT", note="F10B, 23 Dec: absent (off) in every profile (each row of the plan store is its own step to the disk, except oms.fill_one_save's) | [market, venue] = the rows one message of the session's loop makes are written in one step, and before every hand-over of a request; market: a book, a trade, a timer tick; venue: a request's reply, a private stream message. The same rows in the same order; no decision reads it"),
    Switch("oms.hedge_records_after_send", "LEGACY_COMPAT", note="Order F16a, 31 Dec: absent/false in every profile (a hedge's cost record, its shadow route record and the rows to the session files are written before it is handed over) | true = after, from the same inputs; the cost record keeps its place with plan_choice, ioc_policy, oms.hedge_lag_cap or a decision book net of our own takes; an error in a record no longer stops the hedge (HEDGE_RECORD_FAILED). In a replay it changes the place of rows, no order"),
    Switch("oms.hedge_lane_early", "LEGACY_COMPAT", note="F10C step one, 23 Dec: absent/false in every profile (a reply is handled before its lane takes the next request) | true (read only with oms.order_gateway) = the oldest waiting hedge of another plan leaves as soon as the reply reaches the loop"),
    Switch("oms.unsent_orders_final", "LEGACY_COMPAT", note="ON in v1_20 (owner 16 Dec: 'Yes, turn it on'); built 16 Dec (owner: 'Yes, build it next'): absent = false (every other profile: the orders of an arbitrage plan refused before anything was sent stay CREATED and count as live quotes, so one refused opening quote stops the session's quoting, also after a restart) | true = they end REJECTED with the reason 'not sent: ...', as a market-making plan's do since 17 Nov; also for such closed plans loaded from the journal. Never an order that was or may have been sent. Changes decisions after a refusal"),
    Switch("oms.journal_outage_limit_s", "LEGACY_COMPAT", note="23 Dec (owner's follow-up order, F4b): absent (every profile) = when the order journal can't be written, the resting maker quotes stay (each cancel the system asks for is sent at once, a hedge waits) | a number of seconds = an outage longer than this cancels every resting maker quote and raises JOURNAL_OUTAGE_ALARM with the open exposure and its age, again every minute until the disk is back or an operator acts. The value is ASSUMED and the owner's. No effect without a plan store (a replay)"),
    Switch("arb.close_withdraw", "LEGACY_COMPAT", note="item 6 c (owner 21 Nov): all (default, every profile; today's rule) | edge_closes_only = a closing quote sent by a non-edge trigger is not withdrawn by quote validity or the funding-window blanket withdrawal (needs close_reservation); CHANGES BEHAVIOUR, OFF in v1_18 (time_stop stays off)"),
    Switch("arb.entry_hedge_depth_check", "LEGACY_COMPAT", note="Phase 3 C3 (owner 23 Nov batch): off (default, every profile) | refuse_short = an entry whose hedge does not fit inside the hedge cap bound (execution.hedge.max_slip_bps past the touch, copied into arb.entry_hedge_depth_cap_bps) on the recorded hedge book is refused (hedge_depth_short_at_cap); a book that ends inside the cap is depth UNKNOWN, counted and admitted | refuse_short_and_unknown = unknown refused too; CHANGES ENTRIES, OFF in v1_18"),
    Switch("arb.entry_size_rule", "LEGACY_COMPAT", note="Step 4 (owner 2 Dec, Option 2): walk_band (default, every profile: 0.5 x the depth within max_walk_bps of the touch) | hedge_cap = min(visible depth, depth_utilisation x the depth within the hedge cap bound entry_hedge_depth_cap_bps (max_slip_bps, 15 ASSUMED) placed on the price grid); own unrefilled takes NOT netted (own_unrefilled_netted false); needs entry_hedge_depth_check refuse_short or refuse_short_and_unknown; CHANGES SIZES, OFF in v1_18"),
    Switch("arb.respect_route_map", "LEGACY_COMPAT", note="EMS and routing order 4 Dec, decision 1 (owner: yes): false (default) | true = with execution.routing.hedge_venue_of set, a maker venue in the map is evaluated only against its mapped hedge venue and a maker venue not in the map is not quoted (opening and closing quotes); left-out pairs counted (strategy_counters.pairs_skipped_off_map); same edge rule, sizing and placement; two venues (no map) unchanged; CHANGES WHICH PAIRS ARE QUOTED with three venues, OFF up to v1_19"),
    Switch("arb.edge_size", "LEGACY_COMPAT", note="Step 4 2b (owner 2 Dec): pre_participation (default, every profile: the edge walked at the size before the participation cut) | final = at the size the quote will have; CHANGES QUOTE PRICES, OFF in v1_18"),
    Switch("arb.sizing_record", "LEGACY_COMPAT", note="Step 4 P3 (owner 2 Dec: a switch, so v1_18 output stays byte-identical): false (default) | true = each maker-taker signal carries `sizing` (every cap, the binding one with ties, rule, bound, own_unrefilled_netted) and clip_binding counts maker-taker sizes (the coverage table's maker_* sizing fields; maker_sized_by_participation); observation only"),
    Switch("arb.entry_hedge_depth_cap_bps", "LEGACY_COMPAT", note="Phase 3 C3: absent (copied from execution.hedge.max_slip_bps when entry_hedge_depth_check is on) | an explicit bound in bps; read only with the check on"),
    Switch("arb.stale_quote_rule", "LEGACY_COMPAT", note="Phase 3 C4 (owner 22 Nov): off (default, every profile; today's rule: an unmeasurable edge keeps the quote) | entry_checks = a resting quote is also withdrawn when an entry check would refuse it now (either book not tradeable, cross-venue skew, hedge touch stale, hedge depth short, no hedge price; the entry's own thresholds, no hysteresis; needs quote_withdraw); CHANGES CANCELS, OFF in v1_18"),
    Switch("arb.close_pairs", "LEGACY_COMPAT", note="absent (off) in every profile, v1_10 included (owner 16 Nov, Order 3 B): reduce_only_quote = while a pair is open, also quote the opposite maker side for at most the open size by the same edge formula in the reducing direction, hedge reduce-only; a SEPARATE switch for the owner's approval, measured on and off"),
    Switch("arb.requote_delay_after_withdraw_s", "CALIBRATED", note="absent (0 = off, bit-identical) in every profile up to v1_9; v1_10 (owner 16 Nov) 1.0 ASSUMED: a quote withdrawn by validity is not placed again on the same venue and side for this long; counted (requote_blocked_after_withdraw)"),
    Switch("margin.mark_stamp", "LEGACY_COMPAT", note="restamp in every profile up to v1_9 (LEGACY: a mark is stamped with the time the evaluation saw it, so it lives 9-10 s against the 5 s limit); v1_10 (owner 16 Nov) own_timestamp: a mark older than 5 s by its OWN timestamp pauses, nothing is re-stamped"),
    Switch("trace_rejects", "LEGACY_COMPAT", note="absent (false) in every profile: W2a (owner 17 Nov) made the session replay's reject trace a profile key (it was an attribute a run wrapper set on the config). true writes session_reject_trace.jsonl, one row per evaluation that ended in a reject; observation only, nothing reads it back"),
    Switch("seed", "LEGACY_COMPAT", note="owner 16 Nov: the run seed (latency draws, queue) is a profile key from v1_10 on, with the current default 7 (outputs unchanged); every session manifest records the effective seeds, frozen profiles included"),
    Switch("hedge_faults.seed", "LEGACY_COMPAT", note="owner 16 Nov: the hedge-fault seed is a profile key from v1_10 on, default 11 (outputs unchanged); recorded in the manifest"),
    Switch("hedge_faults.dust_carry", "LEGACY_COMPAT", note="absent (off) in every profile up to v1_9; v1_10 (owner 16 Nov) next_hedge: a hedge chunk below the hedge venue's minimum is carried in one signed balance per venue and added to the next hedge, instead of being refused and left open. REQUIRED for any profile used with real orders"),
    Switch("hedge_faults.dust_alarm_after_s", "LEGACY_COMPAT", note="ASSUMED 60 s (owner 16 Nov): carried dust older than this raises HEDGE_DUST_ALARM once; read only with dust_carry on"),
    Switch("hedge_faults.dust_max_notional_usdt", "LEGACY_COMPAT", note="F06 (owner 20 Nov) aggregate dust bound, USDT per direction over every venue and instrument (same instrument netted across venues); absent = no bound (every profile before v1_16); v1_16: 50 ASSUMED placeholder; needs dust_carry next_hedge"),
    Switch("hedge_faults.late_fill_after_close", "LEGACY_COMPAT", note="F06 c (owner 20 Nov): refuse (default, every profile before v1_16: a fill reported for an order of a closed plan is refused and raised) | reopen (v1_16: booked, the plan reopens and the ordinary hedge runs)"),
    Switch("hedge_faults.dust_bound_rule", "LEGACY_COMPAT", note="Phase 2 F06 change (owner 20 Nov): latch (default, v1_16: the age bound stops quoting too) | aggregate (v1_17: the age bound is an alarm only; only the aggregate notional bound stops new risk; a quote whose hedge reduces the carried dust still goes out; carried dust at the end is an operator open item); needs dust_carry next_hedge"),
    Switch("hedge_faults.dust_max_age_s", "LEGACY_COMPAT", note="F06 (owner 20 Nov) carried dust older than this reaches the dust bound too; absent = no age bound; v1_16: 300 ASSUMED placeholder; needs dust_carry next_hedge"),
    Switch("hedge_faults.silent_carry_bound", "LEGACY_COMPAT", note="position_size in every profile up to v1_8 (a residual under the position size is carried with no action); v1_9 (owner 13 Nov) below_one_lot: a failed hedge unwinds whatever its size, only a sub-lot remainder is carried. REQUIRED for any profile used with real orders"),
    Switch("execution.routing.mode", "LEGACY_COMPAT", note="Phase 3 B4 (owner 21 Nov): fixed (absent, every profile) | shadow = one route record per passive primary and hedge decision (eligibility and cost of every (rest, hedge) pair; the fixed route trades, best is COUNTERFACTUAL); observe-only. dynamic_role (MAKER_MODEL_NOT_PERP_CALIBRATED) and split refused until Part D"),
    Switch("execution.price_cap_required", "CALIBRATED", note="execution layer: every non-unwind intent carries a worst price and every child stays inside it; true in both profiles (today's behaviour), CALIBRATED until the cap decision (brief step 11) is made"),
    _mandatory("execution.one_hedge_child"),
    _mandatory("execution.risk_reservation"),
    # Single-candidate order, PART 2 item 5 (owner 21 Nov): the on/off and mode fields of the profile's nested blocks that were accepted but not registered (PART 1 d). Registering them changes no
    # value and no output (the switch table is not written into any run); every other field of those blocks is a numeric parameter and carries a label in PARAMETER_LABELS.
    Switch("arb.mode", "LEGACY_COMPAT", note="maker_taker in every perp profile (taker_taker is the older taker-only mode)"),
    Switch("arb.block_on_toxic", "CALIBRATED", note="OFF BY DECISION from v1_7 (owner 10 Nov): the toxic gate did not pass the two HOLDOUT day blocks (decision_status.block_on_toxic)"),
    Switch("arb.max_net_base_hard", "LEGACY_COMPAT", note="null (no hard net cap beyond the net ceiling) in every profile; UNDECIDED"),
    Switch("arb.max_gross_long_base", "LEGACY_COMPAT", note="null (no gross long cap) in every profile; UNDECIDED"),
    Switch("arb.max_gross_short_base", "LEGACY_COMPAT", note="null (no gross short cap) in every profile; UNDECIDED"),
    Switch("arb.mark_inventory_venue", "LEGACY_COMPAT", note="null (inventory marked per venue) in every profile; UNDECIDED"),
    Switch("arb.maker_count_inflight", "LEGACY_COMPAT", note="true (default): an in-flight maker order counts against the live-order limit"),
    Switch("arb.maker_passive_side", "LEGACY_COMPAT", note="bid in every perp profile: the side the maker quote rests on first"),
    Switch("arb.estimate_at_decision", "LEGACY_COMPAT", note="set through cost_records.estimate_at_decision (W7 7.D, v1_14 on): the pre-trade estimate on each signal row; changes no decision"),
    Switch("arb.do_not_quote", "CALIBRATED", note="the loaded filter object of the do_not_quote block (None in every profile: no file carries the block)"),
    Switch("arb.funding_credit", "CALIBRATED", note="floor_zero (owner 14 Nov, ASSUMED): a predicted funding credit is not counted as edge"),
    Switch("arb.funding_horizon", "LEGACY_COMPAT", note="Phase 4 P6 (owner 3 Dec): linear (default, today: funding_expected_holding_s x the predicted rate per second, 8 h interval when the tick has none) | settlements = the expected funding cost counts each venue's OWN settlements inside arb.planned_holding_s from its own interval and next funding time; funding_expected_holding_s is then not read; a missing interval or next time is NOT_EVALUABLE (counted funding_horizon_not_evaluable, constant only, never an 8 h default)"),
    Switch("arb.planned_holding_s", "CALIBRATED", note="Phase 4 P6 (owner 3 Dec): ASSUMED planned holding time of a pair (seconds), read only with arb.funding_horizon settlements (which needs it > 0); 0 (off) in every profile"),
    Switch("arb.funding_counterfactual", "LEGACY_COMPAT", note="Phase 4 P7 (owner 3 Dec): false (default) | true = record (never act on) every evaluation the funding rules refused: by the funding term (the net edge, or the quote limit, without it above the constant would have passed) and by the funding window (edge not computed: the window refuses first); the session replay writes session_funding_counterfactual.jsonl with the signals the term only shrank (from their estimates), labelled COUNTERFACTUAL. The decision is unchanged"),
    Switch("maker.unknown_queue_fit", "CALIBRATED", note="per-day fit file from strictly earlier days, supplied by the runner (empty in the profile on purpose)"),
    Switch("maker.dedupe_time_basis", "LEGACY_COMPAT", note="exchange (default): trade de-duplication on exchange time"),
    Switch("maker.snapshot_trade_explain", "LEGACY_COMPAT", note="true (default): a snapshot shrink explained by prints is not double counted"),
    Switch("maker.queue_model", "LEGACY_COMPAT", note="scalar (default) in every profile; the cohort alternatives are UNDECIDED"),
    Switch("maker.cohort_age", "LEGACY_COMPAT", note="uniform (default); read only by the cohort queue model; UNDECIDED"),
    Switch("maker.queue_empty_threshold", "LEGACY_COMPAT", note="absolute (default); UNDECIDED"),
    Switch("maker.exclude_rpi_trades", "LEGACY_COMPAT", note="false (item 4, owner 20 Nov: built, off by default, its resolved value is in every run record); UNDECIDED"),
    Switch("maker.captured_depth_action", "LEGACY_COMPAT", note="flag (item 5, owner 20 Nov: counted only) | refuse (OFF BY DECISION: flag first, refuse later)"),
    Switch("maker.fill_lot_floor", "LEGACY_COMPAT", note="false (default); true in v1_20 only (owner 7 Dec: \"Yes, with a re-measure\"; built OFF the same day): true floors each simulated maker fill to the venue's lot (the proportional cancel model's fractional queue ahead otherwise gives off-lot fills such as 4.177818 on a 0.1 step); the sub-lot part of the print stays unfilled"),
    Switch("maker.postonly_amend_cross", "LEGACY_COMPAT", note="cancel_order from v1_15 (owner 18 Nov): an amend that would cross is answered as the venue does, by cancelling the order"),
    Switch("maker.postonly_amend_cross_by_venue", "LEGACY_COMPAT", note="build instructions of 7 Dec, Step 9e: absent (default, every profile) = one amend rule for every venue (maker.postonly_amend_cross) | a mapping venue -> reject_keep or cancel_order = that venue's own rule (7 Dec conformance table: the OKX demo kept a post-only order live after an amend to a crossing price). The order stays at its OLD price; resting at the crossing price is NOT modelled. Simulated venue only (replay and paper)"),
    Switch("venue_state.depth_quality", "LEGACY_COMPAT", note="false: a REPLAY setting (run_day --depth-quality, observation only); Part 3 item 2 (owner 2 Dec): when a profile sets it, the core config carries it and a paper or live session builds the tracker and its feed gap hook as the replay does; UNDECIDED as a candidate key"),
    Switch("venue_state.dq_scan_cache", "LEGACY_COMPAT", note="HOLE RULE COST (owner 5 Dec): absent/false in every profile (a fresh gap scan on every call, as before) | true = the depth-quality tracker reuses the last scan of a side ONLY when venue + book update id + own-take state (+ the median tracker version and the venue tick) are equal, never by age; changes no record and no decision (proof on the 3 Dec accepted day); hits / misses in the manifest's config_notes.dq_scan_cache_counts; OFF until the owner says"),
    Switch("venue_state.ofi_window_s", "LEGACY_COMPAT", note="build instructions of 7 Dec, Step 5a: absent/0 in every profile (nothing computed or stored) | seconds > 0 = the venue-state tracker keeps the order-flow imbalance at the best quotes (signed changes of the best bid and ask sizes, Cont / Kukanov / Stoikov) over that window, read with signed_volume_within(now, window_s, source='book'); None when unknown, never zero. APPROXIMATE (the feed's own update rate). Observation only: no decision reads it"),
    Switch("arb.hole_policy", "LEGACY_COMPAT", note="Part 3 (owner 2 Dec): off (default, every profile) | size_to_gap = a hole at least hole_persistence_s old inside the size the quote needs cuts it to depth_utilisation x the depth before the hole (below min_clip_notional: withheld, hole_inside_size); younger holes and holes beyond the size or the band are counted only; a gap in a feed fault and the edge of a truncated capture are never holes; needs venue_state.depth_quality; CHANGES SIZES, OFF in v1_18"),
    Switch("arb.hole_persistence_s", "LEGACY_COMPAT", note="Part 3 H02: 1.0 s (ASSUMED, owner 2 Dec); read only with hole_policy size_to_gap"),
    Switch("agent_flow.seed", "LEGACY_COMPAT", note="null; read only with agent_flow.enabled"),
    Switch("agent_flow.enabled", "LEGACY_COMPAT", note="false in every profile: the background agent model is off; UNDECIDED"),
    Switch("ack_latency.source", "CALIBRATED", note="empirical (default): PostOnly ack latency drawn from the lifecycle calibration file (MEASURED_TESTNET_FROM_MAC)"),
    Switch("ack_latency.calibration_path", "CALIBRATED", note="the default calibration file (config/lifecycle_calibration_perp_bybit.json); the profile's calibration block names it"),
    Switch("ack_latency.period", "CALIBRATED", note="all (default): every calibration period"),
    Switch("session_economics", "LEGACY_COMPAT", note="false (default, every profile but the candidate); true in v1_18 (owner 21 Nov, single-candidate item 5): the session replay writes the core economics files and the economics gate's verdict"),
    Switch("causal_intervals", "LEGACY_COMPAT", note="false (default); true in v1_18 (Phase 3 A1, owner 21 Nov: observe-only switches ON in v1_18): causal_intervals.json, per-chain intervals from the router trace; changes no order"),
    Switch("latency_report", "LEGACY_COMPAT", note="false (default); true in v1_18 (item 6 b, owner 21 Nov: observe-only switches ON in v1_18): the replay writes latency_report.json, the core's latency report (wall-clock stage timings omitted), the file paper writes; changes no order"),
)
MANDATORY = {s.key: s for s in SWITCHES if s.cls == "MANDATORY"}

# Owner 21 Nov (item 5, the pilot): the recorded decision for the eight switches PART 1 listed as UNDECIDED. No value changes: every one keeps its value in every profile.
SWITCH_DECISIONS: dict[str, tuple[str, str]] = {
    "do_not_quote": ("OFF_BY_DECISION", "owner 21 Nov, pilot: no profile pins a do-not-quote filter"),
    "trace_rejects": ("OFF_BY_DECISION", "owner 21 Nov, pilot: the per-evaluation reject trace stays a diagnostic, off"),
    "maker.level_creator_trade_only": ("OFF_BY_DECISION", "owner 21 Nov, pilot"),
    "arb.end_of_session_utc_s": ("OFF_BY_DECISION", "owner 21 Nov, pilot: -1, the end_of_session close trigger off"),
    "arb.max_pair_hold_s": ("INERT", "owner 21 Nov: stays inert (read only by the time_stop trigger, which is off)"),
    "arb.funding_close_lead_s": ("INERT", "owner 21 Nov: stays inert (read only by the funding close trigger, which is off)"),
    "arb.p_fail": ("SCENARIO_NOT_CALIBRATED", "owner 21 Nov: a scenario number; no execution logs exist"),
    "arb.loss_fail_bps": ("SCENARIO_NOT_CALIBRATED", "owner 21 Nov: a scenario number from a simulated study, not execution logs"),
}

# Single-candidate order, PART 2 item 5 (owner 21 Nov): every numeric parameter of the profile's nested blocks (the fields that are not a registered switch) carries a label:
#   ASSUMED (a starting or default value, no measurement), MEASURED (fitted or read from data or venue rules), APPROVED (the owner approved the value in an order).
# Guard test A fails on a field that is neither a registered switch nor labelled here. Labels only: no value is read from here and no output changes.
PARAMETER_LABELS: dict[str, tuple[str, str]] = {
    'arb.route_map': ('APPROVED', 'owner 4 Dec decision 1; not a profile key: execution.routing.hedge_venue_of in the strategy venue names, filled only under arb.respect_route_map (4 Dec)'),
    'arb.min_net_edge_bps': ('ASSUMED', '1.0 bp entry threshold: ASSUMED (no fitted value)'),
    'arb.safety_buffer_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.quote_withdraw_hysteresis_bps': ('ASSUMED', "1.5: ASSUMED (wider than v1_8's 0.5 so the S0 stickiness band sits inside it)"),
    'arb.max_book_age_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_touch_age_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_spread_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.toxic_trade_sign': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.toxic_depth_collapse': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_clip_base': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_clip_notional': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_walk_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.min_clip_notional': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.depth_utilisation': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_position_base': ('ASSUMED', 'the clip and net ceiling: a run setting (--size; 1 SOL in the rehearsals)'),
    'arb.max_venue_imbalance_base': ('APPROVED', '2.0 SOL gross per venue: owner 13 Nov production limits approved (no data basis; run_day --gross may set another for a run)'),
    'arb.fill_headroom_base': ('APPROVED', "0.25: the assistant's starting value, 'now approved' (v1_18 limits block; decision_status still says DECISION_PENDING_CALIBRATION)"),
    'arb.max_common_staleness_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.maker_max_live_orders': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.expected_hedge_move_bps_ask': ('MEASURED', 'set per run from MARKET DATA on the TRAIN days (v1.1 step 9a; hedge_move_calibration pinned by sha256)'),
    'arb.adverse_table': ('MEASURED', 'fitted on market-data labels of TRAIN days only, pinned by sha256 (S1); EXPLORATORY'),
    'arb.adverse_horizon_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.adverse_requote_horizon_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.expected_hedge_slippage_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.funding_holding_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.funding_rate_max_age_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.participation_window_s': ('ASSUMED', '60 s: ASSUMED, owner to approve (E3, 13 Nov)'),
    'arb.funding_window_after_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.min_resignal_gap_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.min_fill_prob': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.fill_gate_horizon_s': ('ASSUMED', "5: the runners' value; inert while min_fill_prob is 0"),
    'arb.fill_gate_queue_floor': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_adverse_prob': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_ttf_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'arb.max_cross_venue_skew_s': ('ASSUMED', '0.2 s: the ArbConfig default'),
    'arb.venue_ticks': ('MEASURED', "the venues' price grids (0.001 on both for the dated data)"),
    'arb.maker_venues': ('APPROVED', '[bybit]: the strategy contract (Bybit maker, Binance taker)'),
    'maker.trade_fill_share': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.delta_fill_share': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.snapshot_fill_share': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.queue_stress_multiplier': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.fill_horizons_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.min_queue_ahead': ('ASSUMED', '25: LEGACY floor, superseded by the fitted unknown-queue model'),
    'maker.unknown_queue_fallback': ('ASSUMED', '25: hand-set fallback where the per-day fit has no data (counted)'),
    'maker.unknown_queue_floor': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.unknown_queue_median': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.unknown_queue_sigma': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.unknown_queue_seed': ('ASSUMED', 'the unknown-queue draw seed (default 7)'),
    'maker.dedupe_window_s': ('APPROVED', '0.15 s for mar2024 (dataset_settings): TRAIN-day matching study, owner-approved 7 Nov'),
    'maker.cancel_power_n': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.evidence_window_ms': ('APPROVED', '50 ms for mar2024 (dataset_settings): same study, owner-approved 7 Nov'),
    'maker.evidence_fill_fraction': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.cohort_hazard_theta': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.cohort_unknown_age_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.queue_empty_lot': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'maker.queue_empty_frac': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.flow_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.depth_baseline_alpha': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.vol_alpha': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.burst_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.lambda_update_interval_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_top_levels': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_flicker_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_match_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_flicker_min_volume': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_stretch_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_level_size': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_scan_levels': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_feed_fault_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_thin_ratio': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_min_ticks': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_min_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_within_bps': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_gap_eval_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_median_every_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_median_eta': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_median_min_samples': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_survival_levels': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_survival_window_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_survival_min_samples': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_baseline_tau_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_baseline_every_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'venue_state.dq_spike_z': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'agent_flow.taker_rate_per_s': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'agent_flow.typical_size_usdt': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'agent_flow.buy_fraction': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'agent_flow.size_cv': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'ack_latency.fixed_ms': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'ack_latency.scale': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'ack_latency.max_ms': ('ASSUMED', "the engine default or the profile's starting value; no measurement or approval recorded"),
    'ack_latency.seed': ('ASSUMED', 'the ack-latency draw seed (default 5)'),
}
PARAMETER_LABEL_VALUES = ("ASSUMED", "MEASURED", "APPROVED")


def _get(doc: dict, dotted: str, default=None):
    cur: Any = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def load_profile(path: str | Path) -> dict:
    import yaml
    p = Path(path)
    if not p.exists() and (PROFILES_DIR / f"{path}.yaml").exists():
        p = PROFILES_DIR / f"{path}.yaml"
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or "name" not in doc:
        raise ProfileError(f"{p}: a profile is a mapping with a 'name'")
    doc["_path"] = str(p)
    doc["_sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
    return doc


def effective_settings_sha256(doc: dict) -> str:
    """Owner 21 Nov (single-candidate item 4a): the hash of the settings a run actually used: the profile document AFTER every run override, canonical JSON, without the loader's own keys
    (`_path`, `_sha256`, `_overrides`, `_case_label`). The profile FILE hash (`profile_sha256`) stays the hash of the file on disk; this one differs whenever an override changed anything."""
    body = {k: v for k, v in doc.items() if not str(k).startswith("_")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def parse_override_value(raw: str):
    """A `--set a.b=value` value: JSON for numbers, lists, mappings, true / false / null; anything else is a string (the rule run_day.py used since 16 Nov)."""
    if len(raw) == 64 and all(c in "0123456789abcdef" for c in raw):
        return raw                                   # owner 3 Dec (walk-forward): a sha256 digest stays a string (it starts with a digit most of the time)
    return json.loads(raw) if raw[:1] in "0123456789-[{" or raw in ("true", "false", "null") else raw


def apply_overrides(doc: dict, overrides, case_label: str | None = None) -> dict:
    """Owner 21 Nov (single-candidate item 4): the one place a run override (`a.b=value`, repeatable) edits a loaded profile document. The profile file is never edited. A run with any override
    must carry a case label (a run with overrides can never pass for a plain run); the overrides and the label are kept on the document (`_overrides`, `_case_label`) and land in release_identity and
    the run record together with the effective-settings hash. Returns the same document."""
    overrides = list(overrides or ())
    if overrides and not (isinstance(case_label, str) and case_label.strip()):
        raise ProfileError(f"profile {doc.get('name')}: a run with overrides ({overrides}) needs a case label (--case LABEL)")
    for item in overrides:
        path, sep, raw_value = str(item).partition("=")
        if not sep or not path:
            raise ProfileError(f"an override is a.b=value, got {item!r}")
        node = doc
        for part in path.split(".")[:-1]:
            node = node.setdefault(part, {})
        node[path.split(".")[-1]] = parse_override_value(raw_value)
    doc["_overrides"] = overrides
    doc["_case_label"] = case_label.strip() if isinstance(case_label, str) and case_label.strip() else None
    return doc


def check_mandatory(doc: dict) -> list[str]:
    """Which MANDATORY controls the profile disables (the rule is the core's: `crypto_stat_arb.config.check_mandatory`). Empty for a valid non-legacy profile; legacy_v0 is exempt (and says so)."""
    return core_check_mandatory(doc)


NESTED = {"arb": "ArbConfig", "maker": "MakerConfig", "venue_state": "VenueStateConfig", "agent_flow": "AgentFlowConfig",
          "ack_latency": "AckLatencyConfig"}


def _build(cls, data: dict, *, where: str, nested: dict[str, type] | None = None):
    """Instantiate a dataclass from a mapping; nested mappings become the dataclasses named in `nested`; unknown keys are errors."""
    names = {f.name for f in fields(cls)}
    unknown = sorted(set(data) - names)
    if unknown:
        raise ProfileError(f"{where}: unknown field(s) {unknown}")
    kw = {}
    for k, v in data.items():
        if isinstance(v, dict) and nested and k in nested:
            kw[k] = _build(nested[k], v, where=f"{where}.{k}")
        else:
            kw[k] = v
    return cls(**kw)


def apply_profile(doc: dict, dataset: str | None = None, **overrides):
    """ArbBacktestConfig from a loaded profile. `overrides` are run-specific fields (pair, dates, data_root, output_dir, …).
    `dataset` names the data the run reads ("mar2024", "jan2022"): the profile's `dataset_settings[dataset]` (owner 7 Nov: e.g. March Bybit's trade/depth windows) is merged over the profile
    for that dataset only; a profile without an entry for it, and every run that passes no dataset, is unchanged. What was applied is recorded in release_identity."""
    from .arb_strategy import ArbConfig
    from .backtester import ArbBacktestConfig
    from .background_agent_model import AgentFlowConfig
    from .circuit_breaker import CircuitBreakerConfig
    from .fill_engine import MakerConfig
    from .postonly import AckLatencyConfig
    from .venue_state import VenueStateConfig
    from crypto_stat_arb.simulation.impact import ImpactConfig
    from crypto_stat_arb.ems.venue_selector import SplitConfig
    from .hedge_faults import HedgeFaultConfig
    from .margin_model import MarginModelConfig, MarginTier, VenueMargin
    from .timing import ClockConfig, TimingConfig

    bad = check_mandatory(doc)
    if bad:
        raise ProfileError(f"profile {doc.get('name')}: " + "; ".join(bad))
    from crypto_stat_arb.config import BudgetBlockError, apply_budget_blocks
    try:
        doc_as_written, (doc, _budget_report) = doc, apply_budget_blocks(doc)          # Phase 3 Part 2: blocks off = unchanged; on = each field written into its old key (one source of truth); a disagreement refuses here
    except BudgetBlockError as e:
        raise ProfileError(str(e)) from e
    body = {k: v for k, v in doc.items() if not k.startswith("_") and k not in ("name", "description", "classification", "decision_status",
                                                                               "product_fee_consistency", "timing", "breaker", "margin",
                                                                               "fee_presets", "calibration", "execution", "hedge_move_calibration", "adverse_table", "do_not_quote", "dataset_settings", "oms", "feed_health", "sor", "incident_capture", "dislocation", "cost_records", "operations", "session")}
    ds_applied = None
    ds_cfg = ((doc.get("dataset_settings") or {}).get(dataset) if dataset else None)
    if ds_cfg:
        body = {**body, **{k: ({**(body.get(k) or {}), **v} if isinstance(v, dict) and isinstance(body.get(k) or {}, dict) else v) for k, v in ds_cfg.items()}}
        ds_applied = {"dataset": dataset, "applied": ds_cfg}
    cfg_kw: dict[str, Any] = dict(body)
    cfg_kw["product_fee_consistency"] = bool(doc.get("product_fee_consistency", True))
    for k, v in (doc.get("fee_presets") or {}).items():
        cfg_kw[f"{k}_fee_preset"] = v
    timing_preset = None
    t = doc.get("timing")
    if t:
        t = dict(t)
        preset = timing_preset = t.pop("from_latency_preset", None) or doc.get("latency_preset")
        clock = t.pop("clock", None)
        if clock:
            t["clock"] = ClockConfig(**clock)
        floors = (t.pop("floors_ms", None) or {}).get(preset)        # ASSUMED floors per preset: they name the cross-region venue of THAT preset, so another preset gets none
        timing_over = t.pop("overrides_ms", None)                     # 8 Dec (user: "run the entry delay sensitivity at 1, 5 and 10 ms"): {venue: {timeline: {mean_ms, jitter_ms}}}; absent = the preset
        from crypto_stat_arb.simulation.latency_model import PRESET_SOURCES
        cfg_kw["timing"] = TimingConfig.from_latency_preset(LATENCY_PRESETS[preset], floors_ms=floors, **({"sources": PRESET_SOURCES[preset]} if preset in PRESET_SOURCES else {}), **t)
        if timing_over is not None:                                   # a labelled sensitivity: one venue's timeline mean (and jitter) replaced; every other timeline and the draw streams as the preset
            from dataclasses import replace as _replace
            from crypto_stat_arb.simulation.timing import TIMELINES as _TL
            tc = cfg_kw["timing"]
            if not isinstance(timing_over, dict) or not timing_over:
                raise ProfileError("timing.overrides_ms must be {venue: {timeline: {mean_ms, jitter_ms}}}")
            vs = dict(tc.venues)
            for v, tls in timing_over.items():
                if v not in vs or not isinstance(tls, dict) or not tls:
                    raise ProfileError(f"timing.overrides_ms: unknown venue {v!r} (the preset has {sorted(vs)}) or no timeline")
                for name, spec in tls.items():
                    if name not in _TL or not isinstance(spec, dict) or not spec or set(spec) - {"mean_ms", "jitter_ms"}:
                        raise ProfileError(f"timing.overrides_ms.{v}.{name}: a timeline of {list(_TL)} with only mean_ms and jitter_ms")
                    vs[v] = _replace(vs[v], **{name: _replace(vs[v].get(name), **{k: float(x) for k, x in spec.items()}, source="ASSUMED:sensitivity timing.overrides_ms")})
            cfg_kw["timing"] = _replace(tc, venues=vs)
    b = doc.get("breaker")
    if b:
        cfg_kw["circuit_breaker"] = CircuitBreakerConfig(**b)
    m = doc.get("margin")
    if m:
        venues = {}
        for v, spec in (m.get("venues") or {}).items():
            spec = dict(spec)
            tiers = tuple(MarginTier(**x) for x in spec.pop("tiers"))
            venues[v] = VenueMargin(tiers=tiers, **spec)
        rest = {k: v for k, v in m.items() if k not in ("venues", "mark_stamp")}      # mark_stamp is the session runtime's rule (core MarginConfig), not the backtester's margin model
        cfg_kw["margin"] = MarginModelConfig(venues=venues, **rest)
    ex = doc.get("execution")
    if ex is not None:
        from .execution import ExecutionConfig, ExecutionConfigError
        try:
            cfg_kw["execution"] = ExecutionConfig(**ex)
        except (ExecutionConfigError, TypeError) as e:
            raise ProfileError(f"profile {doc.get('name')}: execution block: {e}") from e
        if cfg_kw["execution"].pairing == "none":
            raise ProfileError(f"profile {doc.get('name')}: execution.pairing none is a market-making quote (no hedge leg), never an arb profile's pairing: this is an arb profile")
    hf = cfg_kw.pop("hedge_faults", None)
    if isinstance(hf, dict) and ("disconnects" in hf or "reject_prob_by_venue" in hf or "outages" in hf):     # coordinator 4 Dec (STRESSED): the YAML forms of the tuple fields (no profile carries them today);
        from crypto_stat_arb.simulation.hedge_faults import DisconnectSpec, Outage                       # outages since 8 Dec (audit 2.3: rule-placed static windows, {venue, start_ts, end_ts[, kind]})
        rv = hf.get("reject_prob_by_venue") or ()
        hf = {**hf, "disconnects": tuple(d if isinstance(d, DisconnectSpec) else DisconnectSpec(**d) for d in (hf.get("disconnects") or ())),
              "reject_prob_by_venue": tuple((str(v), float(p)) for v, p in (rv.items() if isinstance(rv, dict) else rv)),
              "outages": tuple(o if isinstance(o, Outage) else Outage(**o) for o in (hf.get("outages") or ()))}
    if isinstance(hf, dict):
        cfg_kw["hedge_faults"] = HedgeFaultConfig(**{k: v for k, v in hf.items() if k not in ("silent_carry_bound", "dust_carry", "dust_alarm_after_s", "dust_max_notional_usdt", "dust_max_age_s", "late_fill_after_close", "dust_bound_rule")})      # the session runtime's residual bound (core config); the backtester's own loop has no such rule
    cal = doc.get("calibration")
    if cal:
        path = resolve_calibration(doc, cal)
        al = dict(cfg_kw.get("ack_latency") or {})
        cfg_kw["ack_latency"] = AckLatencyConfig(source="empirical", calibration_path=str(path), period=cal.get("period", "all"),
                                                 **{k: v for k, v in al.items() if k not in ("source", "calibration_path", "period")})
    cr = doc.get("cost_records") or {}
    unknown_cr = set(cr) - {"estimate_at_decision"}
    if unknown_cr:
        raise ProfileError(f"profile {doc.get('name')}: cost_records keys not built (W7: only estimate_at_decision): {sorted(unknown_cr)}")
    if cr.get("estimate_at_decision"):
        cfg_kw["arb"] = {**(cfg_kw.get("arb") or {}), "estimate_at_decision": True}     # W7 7.D: carried to the strategy config; the strategy writes the estimate, nothing reads it
    arb_kw = cfg_kw.get("arb") or {}
    if arb_kw.get("entry_hedge_depth_check", "off") != "off" and "entry_hedge_depth_cap_bps" not in arb_kw:
        # Phase 3 C3 (owner 23 Nov batch): the entry depth check uses the hedge cap's own bound past the touch (one source of truth: execution.hedge.max_slip_bps)
        slip = ((doc.get("execution") or {}).get("hedge") or {}).get("max_slip_bps")
        if slip is None:
            raise ProfileError(f"profile {doc.get('name')}: arb.entry_hedge_depth_check needs execution.hedge.max_slip_bps (the cap bound it checks against) or arb.entry_hedge_depth_cap_bps")
        cfg_kw["arb"] = {**arb_kw, "entry_hedge_depth_cap_bps": float(slip)}
    if arb_kw.get("entry_size_rule", "walk_band") == "hedge_cap" and arb_kw.get("entry_hedge_depth_check", "off") == "off":       # Step 4 (owner 2 Dec): refused before any data is read
        raise ProfileError(f"profile {doc.get('name')}: arb.entry_size_rule hedge_cap needs arb.entry_hedge_depth_check refuse_short or refuse_short_and_unknown (C3)")
    if "route_map" in arb_kw:                                                   # 4 Dec: the strategy's map is execution.routing.hedge_venue_of, one source; never typed twice
        raise ProfileError(f"profile {doc.get('name')}: arb.route_map is not a profile key; set execution.routing.hedge_venue_of and arb.respect_route_map")
    if arb_kw.get("hole_policy", "off") != "off" and not (doc.get("venue_state") or {}).get("depth_quality"):        # Part 3 (owner 2 Dec): refused before any data is read
        raise ProfileError(f"profile {doc.get('name')}: arb.hole_policy {arb_kw.get('hole_policy')} needs venue_state.depth_quality true (the hole evidence is the depth-quality tracker's)")
    cfg_kw.update(overrides)
    sensitivity = cfg_kw.pop("latency_sensitivity", None)
    check_latency_preset(doc, cfg_kw.get("latency_preset"), timing_preset, sensitivity)
    cfg = _build(ArbBacktestConfig, cfg_kw, where=f"profile {doc.get('name')}",
                 nested={"arb": ArbConfig, "maker": MakerConfig, "venue_state": VenueStateConfig, "agent_flow": AgentFlowConfig,
                         "ack_latency": AckLatencyConfig, "impact": ImpactConfig, "split": SplitConfig})
    if cfg.arb.respect_route_map:                                               # EMS and routing order 4 Dec, decision 1: the strategy reads the route map (venue names as the strategy's)
        route = ((doc.get("execution") or {}).get("routing") or {}).get("hedge_venue_of") or {}
        cfg.arb.route_map = {str(m).lower(): str(h).lower() for m, h in route.items()}
    hm = doc.get("hedge_move_calibration")
    if hm:
        cfg.arb.expected_hedge_move_bps_bid, cfg.arb.expected_hedge_move_bps_ask, hm_info = load_hedge_move_calibration(doc, hm, cfg.start_date)
    at = doc.get("adverse_table")
    if at:
        cfg.arb.adverse_table, at_info = load_adverse_table(doc, at, cfg.start_date)
        cfg.arb.adverse_horizon_s = float(at.get("horizon_s", 1.0))
        cfg.arb.adverse_requote_horizon_s = float(at["requote_horizon_s"]) if at.get("requote_horizon_s") is not None else None
    dq = doc.get("do_not_quote")
    if dq:
        cfg.arb.do_not_quote, dq_info = load_do_not_quote(doc, dq, cfg.start_date)
    require_core_accounting(cfg, doc.get("name"))
    require_runtime(cfg, doc.get("name"))
    cfg.release_identity = release_identity(cfg, doc_as_written)          # the identity of the profile AS WRITTEN (a budget block on is a different effective setting, even with equal values)
    if ds_applied:
        cfg.release_identity["dataset_settings"] = ds_applied
    cfg.release_identity["latency_sensitivity"] = sensitivity
    if hm:
        cfg.release_identity["hedge_move_calibration"] = hm_info
    if at:
        cfg.release_identity["adverse_table"] = {**at_info, "horizon_s": cfg.arb.adverse_horizon_s, "requote_horizon_s": cfg.arb.adverse_requote_horizon_s}
    if dq:
        cfg.release_identity["do_not_quote"] = dq_info
    if doc.get("impact"):                         # owner 29 Nov (impact audit): a profile's impact block is checked at load, as --impact is (no profile sets one today)
        from crypto_stat_arb.simulation.impact import refuse_unsafe_impact
        refuse_unsafe_impact(cfg.impact, runtime=str(getattr(cfg, "runtime", "backtester")), source="profile")     # Part D (owner 1 Dec): a profile may not set level 3
    return cfg


def load_adverse_table(doc: dict, at: dict, run_start: str):
    """S1: the AdverseTable a profile pins: a data file whose sha256 the profile records, fitted on TRAIN days that all end before the run starts, from market-data labels only.
    Refuses a missing file, bytes that no longer match the recorded hash, a file with no days or with a day on or after the run's start date, one not marked as fitted on market-data labels, and a horizon it does not hold."""
    from crypto_stat_arb.strategies.edge import AdverseTable
    p = Path(at["file"])
    path = p if p.is_absolute() else PLATFORM_DIR / p
    if not path.exists():
        raise ProfileError(f"profile {doc.get('name')}: adverse_table file {path} does not exist")
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if got != at.get("sha256"):
        raise ProfileError(f"profile {doc.get('name')}: adverse_table {path.name} has sha256 {got}, the profile pins {at.get('sha256')} (file edited after it was pinned)")
    table = AdverseTable.load(path)
    days = (table.fitted_on or {}).get("days") or []
    if not days or any(str(x) >= str(run_start) for x in days):
        raise ProfileError(f"profile {doc.get('name')}: adverse_table {path.name} must be fitted on TRAIN days strictly before the run start {run_start}; it lists {days}")
    if (table.fitted_on or {}).get("source") != "MARKET_DATA_LABELS":
        raise ProfileError(f"profile {doc.get('name')}: adverse_table {path.name} is not marked as fitted on market-data labels (fitted_on.source); a table fitted on strategy fills is refused")
    for key in ("horizon_s", "requote_horizon_s"):
        h = at.get(key, 1.0 if key == "horizon_s" else None)
        if h is not None and f"{float(h):g}" not in {f"{x:g}" for x in table.horizons_s}:
            raise ProfileError(f"profile {doc.get('name')}: adverse_table {key} {h} is not in the table's horizons {table.horizons_s}")
    return table, {"file": str(path), "sha256": got, "days": days, "dims": list(table.dims), "shrink_k": table.shrink_k, "events": table.fitted_on.get("events"), "version": table.version}


def load_do_not_quote(doc: dict, dq: dict, run_start: str):
    """S3: the DoNotQuoteFilter a profile pins: a data file whose sha256 the profile records, fitted on TRAIN days that all end before the run starts, from market-data labels only, with the feature names the code computes.
    Refuses a missing file, bytes that no longer match the recorded hash, a file with no days or with a day on or after the run's start date, one not marked as fitted on market-data labels, and a feature list that is not the code's."""
    from crypto_stat_arb.strategies.edge import QUOTE_FEATURE_NAMES, DoNotQuoteFilter
    p = Path(dq["file"])
    path = p if p.is_absolute() else PLATFORM_DIR / p
    if not path.exists():
        raise ProfileError(f"profile {doc.get('name')}: do_not_quote file {path} does not exist")
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if got != dq.get("sha256"):
        raise ProfileError(f"profile {doc.get('name')}: do_not_quote {path.name} has sha256 {got}, the profile pins {dq.get('sha256')} (file edited after it was pinned)")
    flt = DoNotQuoteFilter.load(path)
    days = (flt.fitted_on or {}).get("days") or []
    if not days or any(str(x) >= str(run_start) for x in days):
        raise ProfileError(f"profile {doc.get('name')}: do_not_quote {path.name} must be fitted on TRAIN days strictly before the run start {run_start}; it lists {days}")
    if (flt.fitted_on or {}).get("source") != "MARKET_DATA_LABELS":
        raise ProfileError(f"profile {doc.get('name')}: do_not_quote {path.name} is not marked as fitted on market-data labels (fitted_on.source); a filter fitted on strategy fills is refused")
    if tuple(flt.names) != tuple(QUOTE_FEATURE_NAMES):
        raise ProfileError(f"profile {doc.get('name')}: do_not_quote {path.name} lists features {flt.names}, the code computes {QUOTE_FEATURE_NAMES}")
    return flt, {"file": str(path), "sha256": got, "days": days, "horizon_s": flt.horizon_s, "threshold_bps": flt.threshold_bps, "events": (flt.fitted_on or {}).get("events"), "version": flt.version}


def load_hedge_move_calibration(doc: dict, hm: dict, run_start: str) -> tuple[float, float, dict]:
    """The expected hedge move (bps, bid and ask) a profile pins: a data file whose sha256 the profile records, estimated on TRAIN days that all end before the run starts.
    Refuses a missing file, a file whose bytes no longer match the recorded hash, and a file with no days or with a day on or after the run's start date."""
    p = Path(hm["file"])
    path = p if p.is_absolute() else PLATFORM_DIR / p
    if not path.exists():
        raise ProfileError(f"profile {doc.get('name')}: hedge_move_calibration file {path} does not exist")
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if got != hm.get("sha256"):
        raise ProfileError(f"profile {doc.get('name')}: hedge_move_calibration {path.name} has sha256 {got}, the profile pins {hm.get('sha256')} (file edited after it was pinned)")
    d = json.loads(path.read_text())
    days = d.get("days") or []
    if not days or any(str(x) >= str(run_start) for x in days):
        raise ProfileError(f"profile {doc.get('name')}: hedge_move_calibration {path.name} must come from TRAIN days strictly before the run start {run_start}; it lists {days}")
    mv = d["expected_hedge_move_bps"]
    return float(mv["bid"]), float(mv["ask"]), {"file": str(path), "sha256": got, "days": days, "horizon_s": d.get("horizon_s"),
                                                "n": {k: (d.get("stats", {}).get(k) or {}).get("n") for k in ("bid", "ask")},
                                                "method": d.get("method")}


# Latency presets that cannot exist in production (config.py: nobody is co-located with both venues). A non-legacy profile refuses
# them unless the run is declared a sensitivity run: apply_profile(..., latency_sensitivity="<why>"), recorded in release_identity.


def check_latency_preset(doc: dict, latency_preset, timing_preset, sensitivity) -> None:
    problem = latency_preset_problem(doc, latency_preset, timing_preset, sensitivity)       # the rule is the core's
    if problem:
        raise ProfileError(f"profile {doc.get('name')}: {problem}")


def _sha_files(paths) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(str(Path(p).name).encode())
        h.update(Path(p).read_bytes())
    return h.hexdigest()


# Phase A: engine code that moved into the core still belongs to the release identity. The directories are new core packages; the files are single moved modules.
CORE_DIR = ENGINE_DIR.parent / "crypto_stat_arb"
CORE_MOVED_DIRS = ("strategies", "simulation", "ems")
CORE_MOVED_FILES: tuple[str, ...] = ("order_state_machine.py", "circuit_breaker.py", "valuation.py")


def code_hash() -> dict:
    files = [p for p in ENGINE_DIR.glob("*.py")] + [p for p in (ENGINE_DIR / "execution").rglob("*.py")]
    files += [p for d in CORE_MOVED_DIRS if (CORE_DIR / d).is_dir() for p in sorted((CORE_DIR / d).rglob("*.py"))]
    files += [CORE_DIR / f for f in CORE_MOVED_FILES if (CORE_DIR / f).is_file()]
    root = ENGINE_DIR.parents[2]
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", str(ENGINE_DIR)], cwd=root, capture_output=True, text=True, timeout=10).stdout.strip())
    except Exception:  # pragma: no cover
        rev, dirty = "unknown", True
    return {"sha256_sources": _sha_files(files), "n_files": len(files), "git_rev": rev or "unknown", "git_dirty": dirty}


def data_manifest_hash(data_root: str | Path, pair: str, venues, start_date: str, end_date: str) -> dict:
    """Hash of the manifests under data/manifests when present, plus a listing hash (name + size) of the day directories used."""
    root = Path(data_root)
    manifests = sorted((root / "manifests").glob("*.json")) if (root / "manifests").is_dir() else []
    listing = hashlib.sha256()
    n = 0
    from .event_loader import _day_range, venue_root
    for v in venues:
        vr = venue_root(root, v)
        for day in _day_range(start_date, end_date):
            for stream in ("book_snapshots", "book_events", "trades"):
                d = vr / stream / f"pair={pair}" / f"date={day}"
                if d.is_dir():
                    for f in sorted(d.glob("*.jsonl.gz")):
                        listing.update(f"{v}/{stream}/{day}/{f.name}:{f.stat().st_size}".encode())
                        n += 1
    return {"manifests_sha256": _sha_files(manifests) if manifests else None, "manifest_files": [m.name for m in manifests],
            "day_listing_sha256": listing.hexdigest(), "files_listed": n}


def read_calibration(path) -> dict:
    return json.loads(Path(path).read_text())


def resolve_calibration(doc: dict, cal: dict) -> Path:
    """Path of the lifecycle calibration file a profile names, after checking it measured the profile's product.

    A perp profile refuses a file whose `product` is not 'perp' (the spot calibration config/lifecycle_calibration_bybit.json has no
    `product` key and is read as spot), and a spot profile refuses a perp file. The file's content hash must also match its own recorded hash."""
    p = Path(cal["file"])
    path = p if p.is_absolute() else PLATFORM_DIR / p
    if not path.exists():
        raise ProfileError(f"profile {doc.get('name')}: calibration file {path} does not exist")
    c = read_calibration(path)
    got = c.get("product", "spot")
    want = doc.get("product", "perp")
    if got != want:
        raise ProfileError(f"profile {doc.get('name')} (product {want}) refuses calibration {path.name}: it measured product {got!r}")
    if cal.get("venue") and c.get("venue") != cal["venue"]:
        raise ProfileError(f"profile {doc.get('name')}: calibration {path.name} is for venue {c.get('venue')!r}, profile asks for {cal['venue']!r}")
    body = {k: v for k, v in c.items() if k != "meta"}
    if (c.get("meta") or {}).get("content_sha256") != hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest():
        raise ProfileError(f"calibration {path.name}: content hash does not match its recorded content_sha256 (file edited after it was written)")
    return path


def _git_state(repo: Path) -> dict:
    """Phase B freeze: the commit a repository is at and whether tracked files differ from it (untracked files are not counted). Never raises: a repository that cannot be read says so."""
    import subprocess

    def run(*a: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, timeout=20, check=True).stdout.strip()
    try:
        dirty = [ln for ln in run("status", "--porcelain", "--untracked-files=no").splitlines() if ln.strip()]
        return {"repo": str(repo), "branch": run("rev-parse", "--abbrev-ref", "HEAD"), "commit": run("rev-parse", "HEAD"), "dirty": bool(dirty), "tracked_files_changed": len(dirty)}
    except Exception as e:  # pragma: no cover - depends on the checkout
        return {"repo": str(repo), "error": type(e).__name__}


def apply_session_fault_preset(profile: dict, name: str, *, day: str) -> tuple[dict, dict]:
    """Coordinator 4 Dec (STRESSED): `batch_backtest session --hedge-faults stressed`. The perp stressed preset's faults (core fault_presets.perp_session_block, inputs from config/
    lifecycle_calibration_perp_*.json and config/fast_move_thresholds.json) merged over the profile's hedge_faults block (its response policy stays). Returns (a new profile, the sources).
    Applied before --set, so a --set hedge_faults.X still wins (e.g. the day's fast_move_bps where none is filed)."""
    import copy
    from crypto_stat_arb.simulation.fault_presets import perp_session_block
    root = PLATFORM_DIR / "config"
    hf = dict(profile.get("hedge_faults") or {})
    block, sources = perp_session_block(name, seed=int(hf.get("seed", 11)), maker_calibration=root / "lifecycle_calibration_perp_bybit.json",
                                        hedge_calibration=root / "lifecycle_calibration_perp_binance.json", fast_move_path=root / "fast_move_thresholds.json", day=day)
    out = copy.deepcopy(profile)
    out["hedge_faults"] = {**hf, **block}
    return out, sources


def release_identity(cfg, doc: dict | None = None) -> dict:
    root = ENGINE_DIR.parents[2]
    fee_snapshot = hashlib.sha256(json.dumps({k: (v.maker_bps, v.taker_bps) for k, v in sorted(FEE_PRESETS.items())}).encode()).hexdigest()
    fee_schedule = None
    if getattr(cfg, "fee_source", "presets") == "core":                 # B2 step 4: the rows the run booked, labels included; the presets dict is not what this run used
        from .config import core_fee_specs
        _, rows = core_fee_specs(cfg.pair, cfg.bybit_fee_preset, cfg.binance_fee_preset, getattr(cfg, "okx_fee_preset", None) if "okx" in tuple(getattr(cfg, "venues", ())) else None)   # OKX rows only in a three-venue run
        fee_schedule = {"source": "core crypto_stat_arb.fees.FEE_TIERS", "rows": rows, "rows_sha256": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()}
    cm = root / "data" / "contract_master"
    cm_files = sorted(cm.glob("*")) if cm.is_dir() else []
    calib = PLATFORM_DIR / "config" / "lifecycle_calibration_bybit.json"
    pcal = (doc or {}).get("calibration")
    calib_info = None
    if pcal:
        calib = resolve_calibration(doc, pcal)
        cj = read_calibration(calib)
        calib_info = {"file": str(calib), "file_sha256": hashlib.sha256(calib.read_bytes()).hexdigest(),
                      "content_sha256": (cj.get("meta") or {}).get("content_sha256"), "product": cj.get("product", "spot"),
                      "venue": cj.get("venue"), "schema": cj.get("schema"), "networks_with_data": (cj.get("provenance") or {}).get("networks_with_data")}
    cutoff = None
    if calib.exists():
        try:
            c = json.loads(calib.read_text())
            cutoff = (c.get("meta") or {}).get("generated_utc")      # the calibration post-dates the Jan-2022 replay data
        except Exception:  # pragma: no cover
            cutoff = "unreadable"
    life = profile_lifecycle((doc or {}).get("name")) if doc else None
    return {"profile": (doc or {}).get("name"), "profile_status": profile_status((doc or {}).get("name")) if doc else None, "profile_sha256": (doc or {}).get("_sha256"), "profile_path": (doc or {}).get("_path"),
            # owner 21 Nov (single-candidate items 2 and 4a): the lifecycle (an ARCHIVED profile's results say ARCHIVED_PROFILE), the effective-settings hash (overrides included), the overrides and the case label
            "profile_lifecycle": life, **({"lifecycle_flag": "ARCHIVED_PROFILE"} if life == ARCHIVED else {}),
            "effective_settings_sha256": effective_settings_sha256(doc) if doc else None, "overrides": list((doc or {}).get("_overrides") or []), "case_label": (doc or {}).get("_case_label"),
            "decision_status": (doc or {}).get("decision_status"),
            "code": code_hash(),
            "data": data_manifest_hash(cfg.data_root, cfg.pair, cfg.venues, cfg.start_date, cfg.end_date),
            "fee_snapshot_sha256": fee_snapshot, "fee_schedule": fee_schedule, "funding_source": getattr(cfg, "funding_source", "settler"), "margin_source": getattr(cfg, "margin_source", "model"), "ledger_source": getattr(cfg, "ledger_source", "backtester"), "runtime": getattr(cfg, "runtime", "backtester"), **({"resync_delay_s": cfg.resync_delay_s, "resync_delay_label": "ASSUMED"} if getattr(cfg, "runtime", "backtester") == "session" else {}), "funding_modelled": bool(getattr(cfg, "funding_rate_dir", None)), "fee_presets": {"bybit": cfg.bybit_fee_preset, "binance": cfg.binance_fee_preset},
            "instrument_master_sha256": _sha_files(cm_files) if cm_files else None,
            "calibration_file": str(calib) if calib.exists() else None, "calibration_cutoff": cutoff, "calibration": calib_info,
            "git": {"outer": _git_state(root), "core": _git_state(CORE_DIR)},
            "seed": cfg.seed, "latency_preset": cfg.latency_preset,
            "execution": ({"config": cfg.execution.as_dict(), "config_sha256": cfg.execution.sha256()} if getattr(cfg, "execution", None) is not None else None)}


# W12 item 2 (owner 2 Dec): profile keys the SESSION runtime (batch_backtest session, paper) does not read; they act only on the old engine (backtester.py, the reference profiles). A test checks the
# session path names none of them. Wiring one in is a change of its own, behind a switch.
SESSION_RUNTIME_IGNORES: dict[str, str] = {
    "valuation": "the old engine's end-of-run marking; the session values with the core ledger",
    "equity_bridge": "the old engine's ledger-identity check; the session reconciles through the core (economic_reconciliation.json)",
    "entry_guard": "the old engine's entry guard",
    "placement_book": "which book a passive order joins on the old engine; the session's adapter joins the view book",
    "data_manifest": "the old engine's input manifest check",
    "calibration": "the old engine's fill-model calibration (the batch pair path)",
    "postonly_reject_model": "the old engine's PostOnly reject model; the session's adapter checks the book at arrival",
    "hedge_arrival_book": "the old engine's choice of book for a hedge arrival; the session's adapter walks the venue-truth book whenever one exists (recorded runs: only with recorded_truth_books), else the core book as received",
}

# W12 (design session finding 3, 3 Dec): keys the session runtime READS but that have no effect there.
SESSION_RUNTIME_NO_EFFECT: dict[str, str] = {
    "own_impact": "overlay / refill set the view books' own_overlay flag, but on the session path nothing writes that overlay (only the old engine's TakerExecutor does); the session acts on our own takes through the adapters' withheld takes",
}

def switch_table(doc: dict) -> list[dict]:
    """Every switch with its classification and the value this profile sets (None = engine default)."""
    rows = []
    for sw in SWITCHES:
        rows.append({"switch": sw.key, "class": sw.cls, "value": _get(doc, sw.key, doc.get(sw.key.split(".")[0]) if "." not in sw.key else None),
                     "note": sw.note})
    return rows
