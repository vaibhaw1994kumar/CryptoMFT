"""Execution intent: what the strategy wants done, never how (canonical execution layer, phase 0).

The strategy hands the layer one ExecutionIntent per thing it wants; the layer's tactic builds the child orders. Intents
carry no randomness and touch no engine counter, so creating and journaling them cannot change a replay.

Intent states mirror the parent level of the shared order vocabulary (order_state_machine.py):
    accepted -> working -> partially_done -> done        (the normal path)
    working / partially_done -> escalated                (a fallback tactic took over)
    working -> failed | unknown                          (the engine gave up / cannot tell)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Role:
    PRIMARY = "primary"
    HEDGE = "hedge"          # hedge_of(parent intent id) in the journal
    UNWIND = "unwind"
    REBALANCE = "rebalance"
    FLATTEN = "flatten"
    ALL = (PRIMARY, HEDGE, UNWIND, REBALANCE, FLATTEN)


# SOR AND DESK ORDER (owner 5 Dec), part 1: the PURPOSE of a parent order, carried by every child it makes. It sets the child's risk-gate permission (does it reduce risk?) and its rate tier
# (rate_limits.PURPOSE_TIER). "" (every intent today) = no purpose: the role decides, as before. ASSUMED rows: rebalance and triangle count as NEW risk (they can add exposure on one venue);
# client hedge reduces risk (it offsets the desk's position from a client trade).
# Build instructions of 7 Dec, Step 1c: "emergency" = an order of the OMS's own flatten plan (breaker, kill switch, liquidation). It reduces risk, and it is never a parent order's purpose.
PURPOSES = ("entry", "exit", "hedge", "residual", "rebalance", "triangle", "client_hedge", "emergency")
ORDER_RISK_CLASSES = ("increasing", "reducing", "emergency")      # plan gap row 3 (owner 10 Dec; oms.order_identity): the risk class on every order request
PURPOSE_REDUCES_RISK = {"entry": False, "exit": True, "hedge": True, "residual": True, "rebalance": False, "triangle": False, "client_hedge": True, "emergency": True}
# the parent fields (owner 5 Dec, part 1) an intent carries only when it is a parent order or one of its increments; in the journal record only when set
PARENT_FIELDS = ("purpose", "is_parent", "parent_order", "strategy_id", "underlying", "product", "target_usd", "hedge_ratio", "wallets", "cost_band_bps", "child_ceiling",
                 "residual_max_base", "residual_deadline_s", "inventory", "algo")


def purpose_reduces_risk(purpose: str, role_reducing: bool) -> bool:
    """Owner 5 Dec: the purpose decides when it is set; "" = the role decides (today)."""
    if not purpose:
        return role_reducing
    if purpose not in PURPOSE_REDUCES_RISK:
        raise IntentError(f"unknown purpose {purpose!r}")
    return PURPOSE_REDUCES_RISK[purpose]


class IntentState(str, Enum):
    ACCEPTED = "accepted"
    WORKING = "working"
    PARTIALLY_DONE = "partially_done"
    DONE = "done"
    ESCALATED = "escalated"
    FAILED = "failed"
    UNKNOWN = "unknown"


TERMINAL = frozenset({IntentState.DONE, IntentState.FAILED})

_S = IntentState
# The one transition table (docs/strategy_contract.md 4h.1). `move` raises on anything else; nothing writes `state` directly.
TRANSITIONS: dict[IntentState, frozenset] = {
    _S.ACCEPTED: frozenset({_S.WORKING, _S.FAILED}),
    _S.WORKING: frozenset({_S.WORKING, _S.PARTIALLY_DONE, _S.DONE, _S.ESCALATED, _S.FAILED, _S.UNKNOWN}),
    _S.PARTIALLY_DONE: frozenset({_S.WORKING, _S.PARTIALLY_DONE, _S.DONE, _S.ESCALATED, _S.FAILED, _S.UNKNOWN}),
    _S.ESCALATED: frozenset({_S.PARTIALLY_DONE, _S.ESCALATED, _S.DONE, _S.FAILED, _S.UNKNOWN}),
    _S.UNKNOWN: frozenset({_S.WORKING, _S.PARTIALLY_DONE, _S.DONE, _S.ESCALATED, _S.FAILED}),
    _S.DONE: frozenset(),
    _S.FAILED: frozenset(),
}

# urgency maps to the paper's urgency parameter (phase 1 turns it into a number)
URGENCY = ("patient", "normal", "urgent", "emergency")


class IntentError(ValueError):
    """The layer refused an intent or a child order (a risk rule, not an engine error)."""


class RiskRefused(IntentError):
    """The atomic risk check refused a primary intent: nothing was created, journaled or reserved."""


@dataclass
class ExecutionIntent:
    intent_id: str                        # stable and deterministic: <prefix>-<serial>-<suffix>; journaled before any send
    role: str                             # Role.*
    instrument: str
    side: str                             # "buy" | "sell"
    qty: float                            # base quantity
    venues: tuple[str, ...]               # eligible venues, in preference order
    worst_price: float | None             # the price beyond which the intent is not worth doing; mandatory except flatten/unwind
    urgency: str = "normal"
    deadline_ts: float | None = None
    tactic_hint: str = ""
    reason: str = ""
    parent_id: str = ""                   # hedge_of(parent_id)
    parent_filled_qty: float = 0.0        # a hedge exists only for a quantity already filled on the parent
    signal_id: int = 0
    created_ts: float = 0.0
    state: IntentState = IntentState.ACCEPTED
    children: list[int] = field(default_factory=list)     # order ids sent for this intent, in order
    meta: dict = field(default_factory=dict)              # tactic bookkeeping (break-even price, attempts budget); not part of the journal record
    filled_qty: float = 0.0
    dust_included: float = 0.0            # owner 16 Nov (hedge dust carry): the carried dust this hedge takes in (absolute base); in the journal record only when non-zero
    estimate: dict | None = None          # W7 7.D: the pre-trade estimate of the signal (primary maker intent only); in the record only when set
    # SOR AND DESK ORDER (owner 5 Dec), part 1: parent-order fields (PARENT_FIELDS), empty on every intent today. A parent (is_parent) is the desk's order: intent_id = parent id, side + qty = the signed
    # target in native size, venues = the allowed venues, deadline_ts = the expiry, worst_price = the price cap. It sends nothing itself: its increments are ordinary primary intents with parent_order
    # set, each reserving for itself (ReservationBook), and their fills roll up into the parent (ExecutionLayer.note_filled). The OMS sees the increments' plans; the desk sees the parent.
    purpose: str = ""                     # PURPOSES
    is_parent: bool = False
    parent_order: str = ""                # an increment: the parent order it belongs to
    strategy_id: str = ""
    underlying: str = ""                  # e.g. SOL
    product: str = ""                     # the native product: linear_perp | spot
    target_usd: float = 0.0               # the USD amount asked for (qty is the native size)
    hedge_ratio: float = 0.0              # signed hedge per unit filled: -1.0 = one for one on the other side (perp for perp)
    wallets: dict = field(default_factory=dict)          # venue -> wallet / account
    cost_band_bps: float | None = None    # the most the parent may pay over the arrival price, all in
    child_ceiling: float | None = None    # the largest child, native size
    residual_max_base: float | None = None    # the parent's residual limit (unhedged base)
    residual_deadline_s: float | None = None  # the time a residual may stay open before it must be hedged
    inventory: dict | None = None         # inventory or loan dependency: {"kind": "inventory" | "borrow", "venue", "asset", "qty"}
    algo: dict | None = None              # owner 5 Dec part 7 fix (D13, Ariel section 3): the parent's algo name and parameters, e.g. {"name": "twap", "slices": 12, "jitter_seed": 7}; None = no algo

    def move(self, to: IntentState) -> None:
        """The only way a state changes. An illegal transition is a bug in the caller, never silently absorbed."""
        if to not in TRANSITIONS[self.state]:
            raise IntentError(f"intent {self.intent_id}: illegal transition {self.state.value} -> {to.value}")
        self.state = to

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    def __post_init__(self) -> None:
        if self.role not in Role.ALL:
            raise IntentError(f"unknown intent role {self.role!r}")
        if self.side not in ("buy", "sell"):
            raise IntentError(f"intent side must be buy|sell, not {self.side!r}")
        if self.urgency not in URGENCY:
            raise IntentError(f"unknown urgency {self.urgency!r}")
        if not self.qty > 0:
            raise IntentError("intent qty must be positive")
        if self.purpose and self.purpose not in PURPOSES:
            raise IntentError(f"unknown purpose {self.purpose!r}")
        if self.purpose == "emergency" and (self.is_parent or self.parent_order):
            raise IntentError("purpose 'emergency' is the OMS's own flatten order, never a parent order or one of its children")

    def as_record(self) -> dict:
        rec = {"intent_id": self.intent_id, "role": self.role, "instrument": self.instrument, "side": self.side, "qty": self.qty,
                "venues": list(self.venues), "worst_price": self.worst_price, "urgency": self.urgency, "deadline_ts": self.deadline_ts,
                "tactic_hint": self.tactic_hint, "reason": self.reason, "parent_id": self.parent_id,
                "parent_filled_qty": self.parent_filled_qty, "signal_id": self.signal_id, "created_ts": self.created_ts}
        if self.dust_included:
            rec["dust_included"] = self.dust_included
        if self.estimate is not None:
            rec["estimate"] = self.estimate               # W7 7.D: only when the profile asks for it (cost_records.estimate_at_decision); no key at all otherwise
        for k in PARENT_FIELDS:                           # owner 5 Dec part 1: only the parent fields that are set (none on any intent today: the record is unchanged)
            v = getattr(self, k)
            if v not in ("", False, 0.0, None, {}):
                rec[k] = v
        if self.is_parent:
            rec["signed_target"] = self.qty if self.side == "buy" else -self.qty
        return rec
