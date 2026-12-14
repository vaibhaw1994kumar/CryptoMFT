"""WP3 timing model: separate timelines, a measured host clock offset, a timer wheel and a dead-feed classifier.

Used by CrossVenueArbBacktester under ArbBacktestConfig.timing (profile perp_perp_maker_taker_v1). legacy_v0 never constructs
these objects, so its results are unchanged.

Timelines (each its own sampled distribution, its own RNG stream, per venue; all one-way, in milliseconds):
    entry          strategy decision -> dispatch -> order arrives at the venue
    ack_report     venue processed the order (accept / post-only reject) -> report reaches the strategy
    fill_report    venue matched (part of) the order -> private execution report reaches the strategy (then hedge dispatch)
    cancel         cancel request sent -> venue applies it
    cancel_report  venue applied the cancel -> cancel report reaches the strategy (slot released)
    feed           public market data: venue event time -> our process receives it (records without a local stamp)
Nothing is charged twice: an arrival is `entry`; what the strategy learns later is `ack_report` or `fill_report`; no round trip is
ever used as an arrival time.

Clock: records keep their raw exchange_ts and local_ts. The host-vs-exchange offset is a MEASURED input with an uncertainty
(ClockConfig), never the median of (local - exchange) — that median contains every venue's delivery delay, which must stay in the
data. FixedOffsetAligner exposes the same interface as latency_model.HostClockAligner (ready / observe / is_plausible / to_host /
report) plus to_exchange(), so the feed and the backtester need no special cases.

Timer wheel: deadlines in integer nanoseconds; `due(before_ns)` yields every timer strictly before a market event's time, so
funding settlements, order lifetimes, cancel deadlines, breaker and UNKNOWN timeouts fire at their own times even when no market
event arrives. Equal-time policy (a timer and a market event with the same timestamp):
    "cancel_first"  (legacy_v0): the timer is processed before the event — a cancel effective at T beats a print stamped T.
    "market_first"  (perp_perp_maker_taker_v1 default): the event is applied first — a print stamped T can still fill an order
                    whose cancel is effective at T, because our cancel time is an estimate and the venue's sequence is unknown.

Dead feed: per venue on ABSOLUTE age of the last update: age > max_book_age -> stale (entry blocked, as before);
age > dead_feed_s -> DEAD (counted separately, breaker informed). Both venues stale at once blocks entry on its own, independent
of their relative skew.
"""
from __future__ import annotations

import heapq
import math
import random
from dataclasses import dataclass, field, replace
from typing import Any, Iterator

NS = 1_000_000_000
TIMELINES = ("entry", "ack_report", "fill_report", "cancel", "cancel_report", "feed")
EQUAL_TIME_POLICIES = ("cancel_first", "market_first")


@dataclass(frozen=True)
class TimelineSpec:
    mean_ms: float
    jitter_ms: float = 0.0           # std-dev of the lognormal around the mean; 0 = fixed
    max_ms: float = 2000.0
    source: str = "ASSUMED"          # ASSUMED | CALIBRATED:<where> | MEASURED:<where>
    min_ms: float = 0.0              # a floor on every draw (the draw is still taken, so the stream does not move); 0 = none. A physical lower bound, e.g. cross-region entry

    def __post_init__(self) -> None:
        if not (self.mean_ms >= 0.0) or not (self.jitter_ms >= 0.0) or not (self.max_ms > 0.0):
            raise ValueError(f"TimelineSpec needs mean_ms >= 0, jitter_ms >= 0, max_ms > 0, got {self}")
        if not (0.0 <= self.min_ms <= self.max_ms):
            raise ValueError(f"TimelineSpec needs 0 <= min_ms <= max_ms, got {self}")


@dataclass(frozen=True)
class VenueTimelines:
    entry: TimelineSpec
    ack_report: TimelineSpec
    fill_report: TimelineSpec
    cancel: TimelineSpec
    cancel_report: TimelineSpec
    feed: TimelineSpec

    def get(self, name: str) -> TimelineSpec:
        if name not in TIMELINES:
            raise KeyError(name)
        return getattr(self, name)


@dataclass(frozen=True)
class ClockConfig:
    host_offset_ns: int = 0          # host clock minus exchange clock, measured (ollog clock_sync); sign: positive = host ahead
    uncertainty_ns: int = 0          # half the best server-time round trip at measurement
    plausible_ns: int = 300_000_000  # a recorded local_ts further than this from exchange_ts + offset is a backlogged stamp, not a receive time
    source: str = "ASSUMED"

    def __post_init__(self) -> None:
        if self.uncertainty_ns < 0 or self.plausible_ns <= 0:
            raise ValueError("ClockConfig: uncertainty_ns >= 0 and plausible_ns > 0")


HOST_REQUESTS = ("quote", "amend", "cancel", "hedge", "hedge_asked", "ask")          # the sorts of request of timing.host_queue.request_ms


@dataclass(frozen=True)
class TimingConfig:
    venues: dict[str, VenueTimelines]
    clock: ClockConfig = ClockConfig()
    equal_time_policy: str = "market_first"
    dead_feed_s: float = 5.0
    max_book_age_s: float | None = None     # None: the strategy's max_book_age_s is the stale threshold
    seed: int = 11
    timer_wheel: bool = True
    truth_books: bool = True
    # Owner 12 Nov (EMS note section 6): the decision and risk processing time of the router's two stages "strategy" and "risk", in ms. Empty (default) = both zero, ASSUMED_ZERO as before, nothing changes. A
    # constant per stage (a sensitivity setting, not a distribution); it applies to every order the router sends, the quote decision path and the hedge path (fill notification -> hedge request) alike.
    processing_ms: dict = field(default_factory=dict)
    # Owner 9 Dec ("yes put measured processing time in v1_20"): processing_ms may also set "ioc", the processing time of a TAKER order (SUBMIT, IOC, not PostOnly: the hedge, the unwind, the
    # flatten, a desk child). Such an order gets "ioc" IN PLACE OF strategy + risk; every other order (a quote submit, a cancel, a replace) keeps strategy + risk. No "ioc" = as before.
    # processing_source: the label the latency report prints for these values (empty = the 12 Nov label, "ASSUMED sensitivity value").
    processing_source: str = ""
    # 12 Dec C5 (timing.host_queue, OFF): the host handles one message at a time. {} = off. Keys (all required): service_ms {book, trade, derivative, report, timer: ms}: handling one message that
    # sends no order; request_ms {quote, amend, cancel, hedge, hedge_asked, ask (a question to the venue): rows of [before, after] ms}: what one request of that sort costs, its own time apart: from the start of its message (or the
    # request before it; hedge_asked: from the answer to the question that went before) to the request, and the rest of it (state saved, records written). Each row is one measured message and is drawn
    # as a whole: a slow message is slow in both (14 Dec, the owner's D4; before, two separate lists by the kind of message); reply_ms {venue: {SUBMIT, REPLACE, CANCEL, QUERY, QUERY_FILL: ms}}: how long one request
    # takes (QUERY_FILL, 14 Dec: the question that finds a fill, which also reads the trade list: two round trips against one); requests on_loop (the host is held for the reply, today's live code) | gateway (oms.order_gateway); order arrival
    # (strictly first come) | turns (as the live loop with arrival stamps: each stream hands over after each frame, so a fill report waits for the frame in hand and two rounds, not for a backlog); ties fill_first | market_first; source. A time is a number or a list of quantiles at
    # equal probability steps (drawn by interpolation, own seeded stream). Replaces processing_ms while on. Rules: TimelinesLatencyModel.host_message.
    # 14 Dec, requests gateway: service_ms also needs reply_hedge, reply_quote, reply_amend and reply_cancel: handling the answer to such a request, which the loop does before the lane sends its next;
    # and reply_turn: the time of the streams' messages that the loop, already busy, still takes up before an answer (the answer joins the end of the callbacks that wait).
    # 14 Dec, optional `stages`: rows {quotes_from, quotes_to, service_ms, request_ms}, from 0 and without gaps: the two lists while the session has sent that many quotes (they then take
    # the place of the ones above; past the last row it holds, and the report counts those quotes). Handling an order grows with the session (the account state is read again from the whole ledger).
    # 14 Dec, optional `pauses`: rows [seconds since the session's first order request, ms], rising: the long memory clean-ups of the measured run, which stop everything on the host. They are events of
    # their own, at the age they had there, and their time is not in the other lists.
    host_queue: dict = field(default_factory=dict)
    # 14 Dec (owner's D6): the host this run stands for, by label. host_queue carries the label of the host its times were measured on (`host`); a run that names no host, or another one, is refused.
    host: str = ""
    # W12 batch 2 item B (owner 2 Dec): the report delay of an ACCEPTED order's ack and of an IOC filled at arrival. "zero" (default, today: ASSUMED_ZERO, owner question Q-T1) or the venue timeline
    # to draw it from ("ack_report", "fill_report"). Session runtime only (the old engine has no such delay and refuses a non-zero setting). Reported only when set.
    accepted_ack_delay: str = "zero"
    ioc_fill_report_delay: str = "zero"

    def __post_init__(self) -> None:
        if self.accepted_ack_delay not in ("zero", "ack_report"):
            raise ValueError(f"accepted_ack_delay must be zero or ack_report, got {self.accepted_ack_delay!r}")
        if self.ioc_fill_report_delay not in ("zero", "fill_report"):
            raise ValueError(f"ioc_fill_report_delay must be zero or fill_report, got {self.ioc_fill_report_delay!r}")
        if self.host_queue:
            self._check_host_queue(self.host_queue, set(self.venues))
            measured = self.host_queue["host"]
            if not isinstance(measured, str) or not measured.strip() or measured != self.host:
                raise ValueError(f"timing.host_queue holds times measured on host {measured!r} and this run names {self.host!r} (timing.host): handling times are only used for the host they were measured on")
        bad = sorted(set(self.processing_ms) - {"strategy", "risk", "ioc"})
        if bad or any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 for v in self.processing_ms.values()):
            raise ValueError(f"processing_ms takes strategy, risk and/or ioc, each a number of ms >= 0 (got {self.processing_ms!r})")
        if not isinstance(self.processing_source, str):
            raise ValueError(f"processing_source must be text, got {self.processing_source!r}")
        if self.equal_time_policy not in EQUAL_TIME_POLICIES:
            raise ValueError(f"equal_time_policy must be one of {EQUAL_TIME_POLICIES}")
        if not (self.dead_feed_s > 0.0):
            raise ValueError("dead_feed_s must be > 0")
        if not self.venues:
            raise ValueError("TimingConfig needs at least one venue")

    @staticmethod
    def _check_host_queue(hq: dict, venues: set) -> None:
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x < float("inf")
        time_ok = lambda x: num(x) or (isinstance(x, (list, tuple)) and len(x) >= 2 and all(num(v) for v in x) and list(x) == sorted(x))
        if not isinstance(hq, dict) or set(hq) - {"stages", "pauses"} != {"service_ms", "request_ms", "reply_ms", "requests", "order", "ties", "source", "host"}:
            raise ValueError("timing.host_queue needs exactly service_ms, request_ms, reply_ms, requests, order, ties, source, host")
        if hq["order"] not in ("arrival", "turns"):
            raise ValueError("timing.host_queue.order must be arrival or turns")
        if hq["requests"] not in ("on_loop", "gateway") or hq["ties"] not in ("fill_first", "market_first") or not str(hq["source"]).strip():
            raise ValueError("timing.host_queue: requests on_loop | gateway, ties fill_first | market_first, and a source")
        kinds = {"book", "trade", "derivative", "report", "timer"} | ({"reply_hedge", "reply_quote", "reply_amend", "reply_cancel", "reply_turn"} if hq["requests"] == "gateway" else set())
        rows_ok = lambda x: isinstance(x, (list, tuple)) and len(x) > 0 and all(isinstance(row, (list, tuple)) and len(row) == 2 and all(num(v) for v in row) for row in x)
        stages, end = hq.get("stages", []), 0
        if "stages" in hq and (not isinstance(stages, (list, tuple)) or not stages):
            raise ValueError("timing.host_queue.stages needs at least one row")
        for row in stages:
            if not isinstance(row, dict) or set(row) != {"quotes_from", "quotes_to", "service_ms", "request_ms"} or type(row["quotes_from"]) is not int or type(row["quotes_to"]) is not int or not row["quotes_from"] == end < row["quotes_to"]:
                raise ValueError("timing.host_queue.stages: rows of quotes_from, quotes_to, service_ms, request_ms, from 0 quotes and without gaps")
            end = row["quotes_to"]
        for block in (hq, *stages):
            if not isinstance(block["service_ms"], dict) or set(block["service_ms"]) != kinds or not all(time_ok(v) for v in block["service_ms"].values()):
                raise ValueError(f"timing.host_queue.service_ms needs {sorted(kinds)}, each ms >= 0 or a rising list of quantiles")
            if not isinstance(block["request_ms"], dict) or set(block["request_ms"]) != set(HOST_REQUESTS) or not all(rows_ok(v) for v in block["request_ms"].values()):
                raise ValueError(f"timing.host_queue.request_ms needs {sorted(HOST_REQUESTS)}, each a list of [before, after] rows in ms >= 0")
        pauses = hq.get("pauses", [])
        if not rows_ok(pauses or [[0, 0]]) or [row[0] for row in pauses] != sorted(row[0] for row in pauses):
            raise ValueError("timing.host_queue.pauses: rows of [seconds since the first order request, ms], rising")
        if not isinstance(hq["reply_ms"], dict) or {str(v).lower() for v in hq["reply_ms"]} != {str(v).lower() for v in venues}:
            raise ValueError(f"timing.host_queue.reply_ms needs one block per venue of the run: {sorted(venues)}")
        for v, row in hq["reply_ms"].items():
            if not isinstance(row, dict) or set(row) != {"SUBMIT", "REPLACE", "CANCEL", "QUERY", "QUERY_FILL"} or not all(time_ok(x) for x in row.values()):
                raise ValueError(f"timing.host_queue.reply_ms.{v} needs SUBMIT, REPLACE, CANCEL, QUERY and QUERY_FILL")

    @classmethod
    def from_latency_preset(cls, specs: dict[str, Any], floors_ms: dict[str, dict[str, float]] | None = None, sources: dict[str, str] | None = None, **kw) -> "TimingConfig":
        """Start from the legacy per-venue preset (feed_ms / entry_ms / cancel_ms / jitter_ms): entry and cancel keep their
        numbers, feed keeps its number, and the three report timelines start at the feed delay (the legacy engine used the feed
        delay as the report delay). Every timeline is its own stream from here on; the numbers are ASSUMED until calibrated.
        floors_ms {venue: {timeline: ms}}: a floor (min_ms) on that timeline, labelled ASSUMED; draws below it are raised to it."""
        venues = {}
        src = {"feed": "ASSUMED:latency_preset", "entry": "ASSUMED:latency_preset", "cancel": "ASSUMED:latency_preset", **(sources or {})}     # W12 item A: a preset may label its timelines
        for v, s in specs.items():
            feed = TimelineSpec(s.feed_ms, s.jitter_ms, source=src["feed"])
            venues[v] = VenueTimelines(entry=TimelineSpec(s.entry_ms, s.jitter_ms, source=src["entry"]), ack_report=feed,
                                       fill_report=feed, cancel=TimelineSpec(s.cancel_ms, s.jitter_ms, source=src["cancel"]),
                                       cancel_report=feed, feed=feed)
        for v, tl in (floors_ms or {}).items():
            vt = venues[v]
            for name, ms in tl.items():
                venues[v] = vt = replace(vt, **{name: replace(vt.get(name), min_ms=float(ms), source="ASSUMED:floor_ms")})
        return cls(venues=venues, **kw)

    def describe(self) -> dict:
        return {"clock": {"host_offset_ns": self.clock.host_offset_ns, "uncertainty_ns": self.clock.uncertainty_ns, "source": self.clock.source},
                "equal_time_policy": self.equal_time_policy, "dead_feed_s": self.dead_feed_s, "timer_wheel": self.timer_wheel,
                "truth_books": self.truth_books, "seed": self.seed,
                **({"processing_ms": dict(self.processing_ms)} if self.processing_ms else {}),
                **({"processing_source": self.processing_source} if self.processing_source else {}),
                **({"host_queue": dict(self.host_queue)} if self.host_queue else {}),
                **({"host": self.host} if self.host else {}),
                **({"accepted_ack_delay": self.accepted_ack_delay} if self.accepted_ack_delay != "zero" else {}),
                **({"ioc_fill_report_delay": self.ioc_fill_report_delay} if self.ioc_fill_report_delay != "zero" else {}),
                "venues": {v: {n: {"mean_ms": t.get(n).mean_ms, "jitter_ms": t.get(n).jitter_ms, "source": t.get(n).source,
                                   **({"min_ms": t.get(n).min_ms} if t.get(n).min_ms else {})} for n in TIMELINES}
                           for v, t in self.venues.items()}}


class _Sampler:
    """Lognormal around the mean with the given std-dev, capped; a fixed delay when jitter is 0. Own RNG stream."""

    def __init__(self, spec: TimelineSpec, seed: int):
        self.spec = spec
        self._rng = random.Random(seed)
        m, s = spec.mean_ms, spec.jitter_ms
        if m > 0 and s > 0:
            var = math.log(1.0 + (s * s) / (m * m))
            self._mu, self._sigma = math.log(m) - var / 2.0, math.sqrt(var)
        else:
            self._mu = self._sigma = None

    def sample_ms(self) -> float:
        if self._mu is None:
            return max(self.spec.min_ms, self.spec.mean_ms)
        return max(self.spec.min_ms, min(self.spec.max_ms, self._rng.lognormvariate(self._mu, self._sigma)))

    def sample_ns(self) -> int:
        return int(round(self.sample_ms() * 1_000_000))

    def sample(self) -> float:
        """Seconds; the surface latency_model.VenueLatency expects of its feed sampler."""
        return self.sample_ns() / NS


class Timelines:
    """Runtime samplers: one independent RNG stream per (venue, timeline), seeded from the config so a switch on one timeline
    never moves another's draws."""

    def __init__(self, cfg: TimingConfig):
        self.cfg = cfg
        self._s: dict[tuple[str, str], _Sampler] = {}
        for vi, (v, tl) in enumerate(sorted(cfg.venues.items())):
            for ti, name in enumerate(TIMELINES):
                self._s[(v, name)] = _Sampler(tl.get(name), cfg.seed * 1000 + vi * 100 + ti)
        self.draws: dict[tuple[str, str], int] = {k: 0 for k in self._s}

    def sampler(self, venue: str, name: str) -> _Sampler:
        return self._s[(venue, name)]

    def sample_ns(self, venue: str, name: str) -> int:
        self.draws[(venue, name)] += 1
        return self._s[(venue, name)].sample_ns()

    def sample_s(self, venue: str, name: str) -> float:
        return self.sample_ns(venue, name) / NS

    def report(self) -> dict:
        return {f"{v}.{n}": {"mean_ms": self._s[(v, n)].spec.mean_ms, "jitter_ms": self._s[(v, n)].spec.jitter_ms, "draws": self.draws[(v, n)],
                             "source": self._s[(v, n)].spec.source} for (v, n) in sorted(self._s)}


class TimelinesLatencyModel:
    """The core router's latency model backed by the SAME `Timelines` the backtester draws from (the profile's timing block: latency preset, the 35 ms floors, jitter, one RNG stream per
    venue and timeline), so both runtimes give an order the same entry, cancel and report delays. The router's stage names map as the backtester uses its timelines:
      entry -> entry (send to arrival, every leg)          cancel -> cancel (cancel request to effect)
      submit_reject -> ack_report (a PostOnly reject notice)    cancel_report -> cancel_report
      resting fills: known at max(print received, exchange time + fill_report) (`resting_fill_delivery_ns`, `_on_fill`'s rule)
      submit_ack of an accepted order, fill of an IOC at arrival, strategy, risk, market_data: 0. The backtester has no such delay (an accepted order is not reported, an IOC fill is
      known at arrival, the decision is the send): recorded as owner question Q-T1 in report C48; a non-zero value would be a change to BOTH runtimes."""
    source = "timelines:profile"
    _MAP = {"entry": "entry", "cancel": "cancel", "submit_reject": "ack_report", "cancel_report": "cancel_report"}

    def __init__(self, timelines: "Timelines") -> None:
        self.timelines = timelines
        self.zero_stages: dict[str, int] = {}
        self.processing_stages: dict[str, int] = {}     # stages that carried the configured processing time (processing_ms), counted per draw
        cfg = timelines.cfg
        self._report_delay = {k: v for k, v in (("submit_ack", getattr(cfg, "accepted_ack_delay", "zero")), ("fill", getattr(cfg, "ioc_fill_report_delay", "zero"))) if v != "zero"}   # W12 item B
        self.report_delay_draws: dict[str, int] = {}
        hq = getattr(cfg, "host_queue", None) or {}
        self.host: dict | None = None                     # 12 Dec C5: None = off (nothing below is read)
        if hq:
            self.host = {"cfg": {**hq, "reply_ms": {str(v).lower(): row for v, row in hq["reply_ms"].items()}}, "rng": random.Random(cfg.seed * 1000 + 777), "free_ns": 0, "arrival_ns": 0, "message": None, "lanes": {},
                         "reply_end": {}, "cancel_out": {}, "waits": {}, "hedges": [], "jobs": [], "handled": {}, "busy_ns": 0, "quotes": 0, "replies": [],
                         "began_ns": None, "pauses": [(int(s * 1e9), int(ms * 1e6)) for s, ms in hq.get("pauses", ())], "paused": [0, 0]}
        self.latency_scale = 1.0          # coordinator 4 Dec (STRESSED): hedge_faults.latency_scale, set by the replay only under hedge-fault injection; multiplies the entry and cancel draws (the backtester's rule)

    @property
    def seed(self) -> int:
        """The timing block's seed: the session artifact writer (`write_session_artifacts`) reports `latency_model.seed` for every latency model (found by the D7d live check: it crashed here)."""
        return self.timelines.cfg.seed

    def draw(self, venue: str, stage: str) -> int:
        name = self._MAP.get(stage) or self._report_delay.get(stage)
        if name is None:
            self.zero_stages[stage] = self.zero_stages.get(stage, 0) + 1
            return 0
        if stage in self._report_delay:
            self.report_delay_draws[stage] = self.report_delay_draws.get(stage, 0) + 1
        ns = self.timelines.sample_ns(venue.lower(), name)           # timelines are keyed by the feed's lower-case venue name
        if self.latency_scale != 1.0 and stage in ("entry", "cancel"):
            ns = int(round(ns * self.latency_scale))                  # drawn first, so the draw stream is the same at every scale
        return ns

    # ---- 12 Dec C5 (timing.host_queue, OFF): the host as one queue --------------------------------------------------------------------------------------------------------------------------------
    # A message (a market frame, a venue report, a timer) is taken up when the one before it is done: start = max(arrival, free). Each order request leaves after its own time before it (request_ms); with requests
    # on_loop every request then holds the host for its reply, so everything behind it waits. The replay keeps each message at its arrival time (a first-in first-out queue changes no message's
    # view of the book: what arrived before it was applied before it) and adds the host's wait to the orders the message sends.
    def _host_draw(self, value) -> int:
        if isinstance(value, (int, float)):
            return int(value * 1e6)
        at = self.host["rng"].random() * (len(value) - 1)
        i = min(int(at), len(value) - 2)
        return int((value[i] + (value[i + 1] - value[i]) * (at - i)) * 1e6)

    def _host_row(self, sort: str) -> tuple[int, int]:
        """One measured message that made a request of this sort: the time before it and the time after it, together."""
        rows = self.host["message"]["lists"]["request_ms"][sort]
        before, after = rows[int(self.host["rng"].random() * len(rows))]
        return int(before * 1e6), int(after * 1e6)

    def _host_lists(self) -> dict:
        """The handling times that hold now: the configuration's own, or with `stages` the row of the number of quotes the session has sent."""
        cfg = self.host["cfg"]
        return next((row for row in cfg["stages"] if self.host["quotes"] < row["quotes_to"]), cfg["stages"][-1]) if cfg.get("stages") else cfg

    HOST_ROUNDS = 2                                        # order turns: the socket is read in one turn of the loop, its task runs in the next

    def _host_start(self, arrival: int, stream: str, rounds: int = HOST_ROUNDS) -> int:
        """When the host takes up a message that arrives now. `jobs`: the messages not finished at its arrival, [start, end, stream, arrival], in the order they are done."""
        h = self.host
        h["jobs"] = [j for j in h["jobs"] if j[1] > arrival]
        if h["cfg"]["order"] == "arrival" or not h["jobs"]:
            return max(arrival, h["free_ns"])
        hand, waiting = h["jobs"][0], h["jobs"][1:]
        left = dict.fromkeys({j[2] for j in waiting}, rounds + (sum(j[2] == stream for j in waiting) if stream != "reply" else 0))            # its own stream's earlier messages are all done first, and so are as many of the others
        start = hand[1]
        for j in waiting:
            if j[2] == stream == "reply":                                  # answers wait in the order they came
                start += j[1] - j[0]
            elif left[j[2]] > 0:
                left[j[2]] -= 1
                start += j[1] - j[0]
        return start

    def host_message(self, kind: str, arrival_ns: int, stream: str = "") -> None:
        """The host turns to a new message. The one in hand is finished first: its service time, or for one that sent an order the time up to its last request (and its reply on the loop) and the rest."""
        h = self.host
        self._host_finish()
        arrival = h["arrival_ns"] = max(int(arrival_ns), h["arrival_ns"])          # an event stamped out of order arrives, for the queue, at the latest time seen
        while h["pauses"] and h["began_ns"] is not None and h["began_ns"] + h["pauses"][0][0] <= arrival:          # a memory clean-up: after the message in hand, before everything that waits
            age, took = h["pauses"].pop(0)
            start = self._host_start(h["began_ns"] + age, "pause", rounds=0)
            self._host_job(start, start + took, "pause", h["began_ns"] + age)
            h["paused"] = [h["paused"][0] + 1, h["paused"][1] + took]
        self._host_replies(arrival)
        start = self._host_start(arrival, stream or kind)
        mine = [j[0] for j in h["jobs"] if j[2] == (stream or kind)]
        before = lambda b: b["arrival_ns"] < start and any(at > b["arrival_ns"] for at in mine)            # it comes while this message waits behind another of its own stream: one turn, and the answer goes first
        while any(before(b) for b in h["replies"]):
            self._host_replies(min(b["arrival_ns"] for b in h["replies"] if before(b)))
            start = self._host_start(arrival, stream or kind)
        h["message"] = {"kind": kind, "stream": stream or kind, "arrival_ns": arrival, "start_ns": start, "cursor_ns": start, "wait_ns": 0, "after_ns": 0, "sent": False, "query": False, "asked": False, "fill": False, "lists": self._host_lists()}
        h["handled"][kind] = h["handled"].get(kind, 0) + 1
        wait = h["waits"].setdefault(kind, [0, 0, 0])
        wait[0] += start - arrival
        wait[1] = max(wait[1], start - arrival)
        wait[2] += start > arrival

    def _host_finish(self) -> None:
        h, m = self.host, self.host["message"]
        if m is None:
            return
        end = m["cursor_ns"] + (m["after_ns"] if m["sent"] else self._host_draw(m["lists"]["service_ms"][m["kind"]]))
        if m.get("ask_after"):
            venue, question = m["ask_after"]
            before, after = self._host_row("ask")
            reply = self._host_draw(h["cfg"]["reply_ms"][venue][question])
            if h["cfg"]["requests"] == "on_loop":
                end += before + reply + after
            else:
                self._host_lane((venue, "reserved"), end + before, end + before, reply, None)
                end += before + after
        self._host_job(m["start_ns"], end, m["stream"], m["arrival_ns"])
        h["message"] = None

    def _host_job(self, start: int, end: int, stream: str, arrival: int) -> None:
        h, took = self.host, end - start
        if h["cfg"]["order"] == "turns":
            at = next((i for i, j in enumerate(h["jobs"]) if j[0] >= start), len(h["jobs"]))
            for j in h["jobs"][at:]:                                       # it went before these: they are done that much later
                j[0], j[1] = j[0] + took, j[1] + took
            h["jobs"].insert(at, [start, end, stream, arrival])
            end = max(h["free_ns"], h["jobs"][-1][1])
        h["free_ns"] = end
        h["busy_ns"] += took

    def _host_lane(self, lane: tuple, ready: int, message_ends: int, reply: int, answer: str | None) -> int:
        """14 Dec, requests through the gateway: when a request of `lane`, ready at `ready`, leaves. The lane's answer is handled on the loop before the lane takes its next request: after the message in
        hand (`message_ends`) and one turn of the other streams, whose messages may not have come yet: reply_turn, measured. `answer`: which of service_ms's reply kinds it is (an answered hedge is booked, a quote's is only noted); None: handling it is part of the message that asked (its hedge goes out then)."""
        h = self.host
        for back in [b for b in h["replies"] if b["lane"] == lane]:
            message_ends = max(back["arrival_ns"], message_ends) + self._host_draw(self._host_lists()["service_ms"]["reply_turn"]) + back["took_ns"]
            ready = max(ready, message_ends)
        leaves = max(ready, h["lanes"].get(lane, 0))
        h["lanes"][lane] = leaves + reply
        if answer is not None:
            h["replies"].append({"lane": lane, "arrival_ns": leaves + reply, "took_ns": self._host_draw(self._host_lists()["service_ms"][answer])})
        return leaves

    def _host_replies(self, now: int) -> None:
        """The answers that came back by `now`: each is a job of the host after the one in hand when it came and one more message of each stream that waits."""
        h = self.host
        for back in sorted((b for b in h["replies"] if b["arrival_ns"] <= now), key=lambda b: b["arrival_ns"]):
            h["replies"].remove(back)
            at = back["arrival_ns"]
            start = self._host_start(at, "reply", rounds=1)
            end = start + back["took_ns"]
            self._host_job(start, end, "reply", at)
            h["lanes"][back["lane"]] = max(h["lanes"].get(back["lane"], 0), end)
            h["handled"]["reply"] = h["handled"].get("reply", 0) + 1

    def host_now(self) -> int:
        """Host time inside the message in hand (with no message: when the host is free)."""
        m = self.host["message"]
        return self.host["free_ns"] if m is None else m["cursor_ns"]

    def host_fill_report(self, venue: str, plan: str, amended: bool, hedge_first: bool = False) -> None:
        """A maker fill's report is in hand. Where the live code does not apply it but asks the venue first (an amended quote: always; with requests on_loop also a fill that arrived while the
        quote's own cancel held the host, which then comes back rejected), the query's time is added before the hedge. `hedge_first` (13 Dec, oms.stream_amended_fills): the live code hedges this
        amended quote's fill at once, and the query goes out when the message is done."""
        h, m = self.host, self.host["message"]
        m["fill"] = True
        if amended and hedge_first:
            amended, m["ask_after"] = False, (venue.lower(), "QUERY_FILL")
        out = h["cancel_out"].get(plan)
        own_cancel = h["cfg"]["requests"] == "on_loop" and out is not None and out[0] <= m["arrival_ns"] < out[1]
        if not (amended or own_cancel):
            return
        m["query"] = m["asked"] = True
        m["cursor_ns"] += self._host_draw(m["lists"]["service_ms"]["report"]) + self._host_row("ask")[0]          # 14 Dec: live, the report is handled first and the question goes out after it
        asked = max(m["cursor_ns"], h["reply_end"].get(plan, 0))
        if h["cfg"]["requests"] == "on_loop":
            m["cursor_ns"] += self._host_draw(h["cfg"]["reply_ms"][venue.lower()]["QUERY_FILL"])
        else:
            reply = self._host_draw(h["cfg"]["reply_ms"][venue.lower()]["QUERY_FILL"])
            answered = self._host_lane((venue.lower(), "reserved"), asked, m["cursor_ns"], reply, None) + reply
            m["wait_ns"] = answered - m["cursor_ns"]

    def host_amend_confirmed(self, venue: str) -> None:
        """14 Dec: the venue's report that an amend is done is in hand. Live it owes the venue one question (private_stream, amend_lineage), which finds no fill; it goes out when the message is done."""
        self.host["message"].setdefault("ask_after", (venue.lower(), "QUERY"))

    def _host_send_ns(self, request, now_ns: int) -> int:
        """When this request leaves the host, as a delay after `now_ns`."""
        h = self.host
        if h["message"] is None or now_ns > h["message"]["arrival_ns"] + 1000:          # (the OMS moves its own time on by single ns inside one message)
            self.host_message("timer", now_ns)                         # a deadline that fired after the message in hand came: the host's next job
        m, cfg = h["message"], h["cfg"]
        venue, action, plan = request.venue.lower(), str(request.action), request.parent_order_id
        hedge = action == "SUBMIT" and not request.post_only
        before, after = self._host_row({"CANCEL": "cancel", "REPLACE": "amend"}.get(action, "quote" if not hedge else "hedge_asked" if m["asked"] else "hedge"))
        m["cursor_ns"] += m["after_ns"] + before                         # the rest of the request before it in this message, then its own time
        m["after_ns"], m["sent"], m["asked"] = after, True, m["asked"] and not hedge
        reply = self._host_draw(cfg["reply_ms"][venue][action])
        leaves = m["cursor_ns"] + m["wait_ns"]
        if cfg["requests"] == "on_loop":
            m["cursor_ns"] += reply
        else:
            urgent = action == "CANCEL" or not request.post_only
            lane = (venue, "reserved" if urgent else "quote")
            leaves = self._host_lane(lane, leaves, m["cursor_ns"] + m["after_ns"], reply, {"CANCEL": "reply_cancel", "REPLACE": "reply_amend"}.get(action, "reply_quote" if request.post_only else "reply_hedge"))
        h["quotes"] += request.post_only and action == "SUBMIT"
        h["began_ns"] = leaves if h["began_ns"] is None else h["began_ns"]
        if request.post_only or action == "CANCEL":
            h["reply_end"][plan] = leaves + reply
        if action == "CANCEL":
            h["cancel_out"][plan] = (leaves, leaves + reply)
        if hedge and m["fill"]:
            m["fill"] = False                                           # one row per fill: its first hedge order
            h["hedges"].append({"fill_ns": m["arrival_ns"], "submit_ns": leaves, "waited_ns": m["start_ns"] - m["arrival_ns"], "query": m["query"], "venue": venue})
        return max(0, leaves - now_ns)

    def host_report(self) -> dict:
        h = self.host
        pct = lambda v, p: None if not v else round(v[min(len(v) - 1, int(len(v) * p))] / 1e6, 3)
        groups = {"all": h["hedges"], "asked the venue first": [x for x in h["hedges"] if x["query"]], "direct, host free": [x for x in h["hedges"] if not x["query"] and not x["waited_ns"]],
                  "direct, host busy": [x for x in h["hedges"] if not x["query"] and x["waited_ns"]]}
        out = {"source": h["cfg"]["source"], "requests": h["cfg"]["requests"], "order": h["cfg"]["order"], "ties": h["cfg"]["ties"], "messages": dict(sorted(h["handled"].items())),
               "wait_ms": {k: {"mean": round(v[0] / 1e6 / max(1, h["handled"][k]), 4), "max": round(v[1] / 1e6, 3), "waited": v[2]} for k, v in sorted(h["waits"].items())}, "fill_to_submit_ms": {}}
        for k, rows in groups.items():
            v = sorted(x["submit_ns"] - x["fill_ns"] for x in rows)
            out["fill_to_submit_ms"][k] = {"n": len(v), "p50": pct(v, .5), "p95": pct(v, .95), "p99": pct(v, .99), "max": None if not v else round(v[-1] / 1e6, 3)}
        if h["cfg"].get("stages"):
            out["stages"] = {"quotes_to": [row["quotes_to"] for row in h["cfg"]["stages"]], "quotes_sent": h["quotes"], "quotes_past_the_last_stage": max(0, h["quotes"] - h["cfg"]["stages"][-1]["quotes_to"])}
        if "pauses" in h["cfg"]:
            out["pauses"] = {"held_the_host": h["paused"][0], "ms": round(h["paused"][1] / 1e6, 3), "not_reached": len(h["pauses"])}
        out["host_busy_s"] = round(h["busy_ns"] / 1e9, 3)
        out["hedges"] = [[x["fill_ns"], x["submit_ns"] - x["fill_ns"], x["waited_ns"], int(x["query"])] for x in h["hedges"]]          # [fill report's arrival, to submit, the wait in it, venue asked first], ns
        return out

    def processing_ns(self, request=None, now_ns: int | None = None) -> int:
        """C5 (timing.host_queue on): the time until this request leaves the host (the wait, the handling, the requests before it), in place of the constants below."""
        if self.host is not None and request is not None and now_ns is not None:
            return self._host_send_ns(request, now_ns)
        return self._processing_constant_ns(request)

    def _processing_constant_ns(self, request=None) -> int:
        """Owner 12 Nov: the decision plus risk processing time (TimingConfig.processing_ms, both default 0) the router adds to every order it sends (quote, cancel and hedge alike), on top of the entry or cancel delay.
        Owner 9 Dec: with processing_ms["ioc"] set, a taker order (SUBMIT, IOC, not PostOnly) gets that value instead of strategy + risk."""
        pm = self.timelines.cfg.processing_ms
        if "ioc" in pm and request is not None and str(request.action) == "SUBMIT" and str(request.time_in_force) == "IOC" and not request.post_only:
            kind, ms = "ioc", float(pm["ioc"])
        else:
            kind, ms = "strategy+risk", sum(float(v) for k, v in pm.items() if k != "ioc")
        if ms > 0.0:
            self.processing_stages[kind] = self.processing_stages.get(kind, 0) + 1
        return int(round(ms * 1e6))

    def resting_fill_delivery_ns(self, venue: str, received_ns: int, exchange_ns: int) -> int:
        return max(received_ns, exchange_ns + self.timelines.sample_ns(venue.lower(), "fill_report"))

    def observe(self, venue: str, stage: str, latency_ns: int) -> None:
        return None

    def expected_ns(self, venue: str, stage: str) -> int:
        name = self._MAP.get(stage)
        return 0 if name is None else int(self.timelines.sampler(venue.lower(), name).spec.mean_ms * 1e6)

    def to_dict(self) -> dict:
        return {"source": self.source, "stage_map": dict(self._MAP), **({"latency_scale": self.latency_scale, "latency_scale_stages": ["entry", "cancel"]} if self.latency_scale != 1.0 else {}), "zero_stages": dict(self.zero_stages), "zero_stages_label": "ASSUMED_ZERO (owner 8 Nov: realistic values come later as a new profile version, once measured)",
                **({"processing_ms": dict(self.timelines.cfg.processing_ms), "processing_draws": dict(self.processing_stages), "processing_label": self.timelines.cfg.processing_source or "ASSUMED sensitivity value (owner 12 Nov), a constant per stage"} if self.timelines.cfg.processing_ms else {}),
                **({"host_queue": self.host_report()} if self.host is not None else {}),
                **({"report_delays": {"accepted_ack_delay": self.timelines.cfg.accepted_ack_delay, "ioc_fill_report_delay": self.timelines.cfg.ioc_fill_report_delay, "draws": dict(self.report_delay_draws),
                                      "label": "W12 item B: drawn from the venue's timeline (no longer ASSUMED_ZERO)"}} if self._report_delay else {})}

    def report(self) -> dict:
        return {**self.to_dict(), "timelines": self.timelines.report()}


class TruthBooks:
    """Venue-truth books at an order's ARRIVAL (WP3, moved here from the backtester so the session path runs the same rule). Per venue: the book as the exchange held it at an exchange time x,
    built from events the feed has delivered or will deliver inside a look-ahead window (receive order equals exchange order within a venue; counted when not). A taker arrival executes against it;
    the strategy only ever reads the receive-time view. `apply(ev, book)` is the data source's own reader of one raw event (research files here, so it lives with the data loader, not in the
    core); everything else is the rule: hold events ahead, catch the truth book up to x, test completeness, fall back to the view when the truth book is not ready, count it all in `stats`."""

    def __init__(self, books: dict, apply, *, message_atomic: bool, aligner_of, stats) -> None:
        from collections import deque
        self.books, self._apply, self.message_atomic, self._aligner_of, self.stats = books, apply, message_atomic, aligner_of, stats
        self.ahead: dict = {v: deque() for v in books}
        self.ahead_mode = False

    def with_lookahead(self, feed, window_s: float):
        """Yield the feed in receive order while holding a window of later events per venue (`ahead`), so an arrival at exchange time x can see venue events that the exchange had already
        processed but the collector had not yet delivered."""
        from collections import deque
        self.ahead_mode = True
        buf: deque = deque()
        for ev in iter(feed):
            buf.append(ev)
            self.ahead[ev.venue].append(ev)
            while buf and buf[-1].receive_ts - buf[0].receive_ts >= window_s:
                yield buf.popleft()
        while buf:
            yield buf.popleft()

    def ingest(self, ev) -> None:
        self.ahead_mode = True
        self.ahead[ev.venue].append(ev)

    def catch_up(self, venue: str, x_exchange: float | None, ref_host_ts: float | None = None) -> None:
        """Apply to the venue-truth book every held event of `venue` stamped at or before exchange time x. ref_host_ts: the host time of whatever is being evaluated (an arrival's release time);
        events received after it are counted as applied before receipt: the look-ahead the truth layer exists for."""
        q, tb = self.ahead[venue], self.books[venue]
        while q:
            ev = q[0]
            ets = getattr(ev, "exchange_ts", None)
            if x_exchange is not None and ets is not None and ets > x_exchange:
                break
            q.popleft()
            if ets is not None and ets < tb.last_update_ts:
                self.stats["truth_events_out_of_exchange_order"] += 1
            self._apply(ev, tb)
            if ref_host_ts is not None and ev.receive_ts > ref_host_ts:
                self.stats["truth_events_applied_before_receipt"] += 1
        if self.message_atomic:
            tb.end_message()                                # every held event of a message shares its exchange time, so a message is never split here

    def sync_event(self, ev) -> None:
        """Called for every event the strategy view applies: the truth book must be at least as far along."""
        if self.ahead_mode:
            self.catch_up(ev.venue, getattr(ev, "exchange_ts", None), ev.receive_ts)
            q = self.ahead[ev.venue]
            if q and q[0] is ev:                           # exchange_ts missing or out of order: apply it now anyway
                q.popleft()
                self._apply(ev, self.books[ev.venue])
                if self.message_atomic:
                    self.books[ev.venue].end_message()
        else:
            self._apply(ev, self.books[ev.venue])
            if self.message_atomic:
                self.books[ev.venue].end_message()

    def exchange_time(self, release_ts: float) -> float:
        aligner = self._aligner_of()
        return aligner.to_exchange(release_ts) if aligner.ready else release_ts

    def complete_at(self, venue: str, release_ts: float) -> bool:
        """True when the truth book of the venue is known to be complete at the arrival's exchange time: the catch-up has run and an event stamped after that time is already held (so nothing
        stamped before it is still to come)."""
        x = self.exchange_time(release_ts)
        self.catch_up(venue, x, release_ts)
        q, tb = self.ahead[venue], self.books[venue]
        return tb.ready and bool(q) and (getattr(q[0], "exchange_ts", None) or 0.0) > x

    def at_arrival(self, venue: str, release_ts: float, view):
        """The book a taker arrival executes against: the venue-truth book at the arrival's exchange time, else the strategy view (counted)."""
        self.catch_up(venue, self.exchange_time(release_ts), release_ts)
        tb = self.books[venue]
        if not tb.ready:
            self.stats["truth_book_not_ready_at_arrival"] += 1
            return view
        self.stats["truth_arrivals"] += 1
        if view.ready and view.mid > 0:
            d = abs(tb.mid - view.mid) / view.mid * 1e4
            self.stats["truth_vs_view_mid_bps_sum"] += d
            if d > self.stats.get("truth_vs_view_mid_bps_max", 0.0):
                self.stats["truth_vs_view_mid_bps_max"] = d
        return tb


class FixedOffsetAligner:
    """Host-clock aligner with a MEASURED offset. Same surface as latency_model.HostClockAligner. observe() only classifies a
    recorded local_ts as a plausible receive time (within plausible_ns of exchange_ts + offset) and never changes the offset;
    rejected stamps are backlogged collector writes, counted and projected from exchange time by the feed as before."""

    def __init__(self, clock: ClockConfig):
        self.clock = clock
        self.offset_s = clock.host_offset_ns / NS
        self.samples = 0
        self.rejected = 0
        self.warmup_records = 0
        self.reseeds = 0
        self.negative_samples = 0

    @property
    def ready(self) -> bool:
        return True

    def is_plausible(self, exchange_ts: float, local_ts: float) -> bool:
        return abs((local_ts - exchange_ts) - self.offset_s) * NS <= self.clock.plausible_ns

    def observe(self, exchange_ts: float, local_ts: float) -> bool:
        if not self.is_plausible(exchange_ts, local_ts):
            self.rejected += 1
            return False
        self.samples += 1
        if local_ts - exchange_ts < 0:
            self.negative_samples += 1
        return True

    def to_host(self, exchange_ts: float) -> float:
        return exchange_ts + self.offset_s

    def to_exchange(self, host_ts: float) -> float:
        return host_ts - self.offset_s

    def report(self) -> dict[str, float]:
        return {"host_minus_exchange_ms": self.offset_s * 1000.0, "uncertainty_ms": self.clock.uncertainty_ns / 1e6, "source": self.clock.source,
                "accepted_samples": float(self.samples), "rejected_backlogged": float(self.rejected), "warmup_records": 0.0, "reseeds": 0.0,
                "negative_raw_drift_share": self.negative_samples / max(1, self.samples)}


@dataclass(order=True)
class _Timer:
    deadline_ns: int
    seq: int
    kind: str = field(compare=False)
    payload: Any = field(compare=False, default=None)
    cancelled: bool = field(compare=False, default=False)


class TimerWheel:
    """Deadlines in integer ns. `due(before_ns)` yields timers with deadline < before_ns in deadline order (FIFO within a
    deadline); `due_at(ts_ns)` yields those with deadline == ts_ns, so the run loop can apply the equal-time policy explicitly."""

    def __init__(self):
        self._heap: list[_Timer] = []
        self._seq = 0
        self.fired = 0
        self.scheduled = 0

    def schedule(self, deadline_ns: int, kind: str, payload: Any = None) -> _Timer:
        if not isinstance(deadline_ns, int):
            raise TypeError("deadline_ns must be an int (nanoseconds)")
        self._seq += 1
        t = _Timer(deadline_ns, self._seq, kind, payload)
        heapq.heappush(self._heap, t)
        self.scheduled += 1
        return t

    def cancel(self, timer: _Timer) -> None:
        timer.cancelled = True

    def peek_ns(self) -> int | None:
        while self._heap and self._heap[0].cancelled:
            heapq.heappop(self._heap)
        return self._heap[0].deadline_ns if self._heap else None

    def _pop_while(self, pred) -> Iterator[_Timer]:
        while True:
            nxt = self.peek_ns()
            if nxt is None or not pred(nxt):
                return
            t = heapq.heappop(self._heap)
            self.fired += 1
            yield t

    def due(self, before_ns: int) -> Iterator[_Timer]:
        return self._pop_while(lambda d: d < before_ns)

    def due_at(self, ts_ns: int) -> Iterator[_Timer]:
        return self._pop_while(lambda d: d == ts_ns)

    def __len__(self) -> int:
        return sum(1 for t in self._heap if not t.cancelled)


def feed_state(age_s: float, max_book_age_s: float, dead_feed_s: float) -> str:
    """valid | stale | dead on the absolute age of a venue's last update (inf when it never updated)."""
    if age_s > dead_feed_s:
        return "dead"
    if age_s > max_book_age_s:
        return "stale"
    return "valid"


def dead_feed_blocks(ages_s: dict, max_age_s: float, dead_feed_s: float, state_by_venue: dict, stats) -> bool:
    """WP3 dead-feed gate on ABSOLUTE age per venue (moved here from the backtester so the session path runs the same rule): a dead venue, or every venue stale at once, blocks entry. Counts every
    state transition per venue and every block in `stats`; `state_by_venue` is the caller's memory of each venue's last state."""
    states = {v: feed_state(age, max_age_s, dead_feed_s) for v, age in ages_s.items()}
    for v, st in states.items():
        if st != state_by_venue.get(v):
            stats[f"feed_{st}_transitions_{v}"] += 1
            state_by_venue[v] = st
    if any(st == "dead" for st in states.values()):
        stats["signals_blocked_by_dead_feed"] += 1
        return True
    if all(st != "valid" for st in states.values()):
        stats["entry_blocked_both_stale"] += 1
        return True
    return False


def s_to_ns(seconds: float) -> int:
    return int(round(seconds * NS))
