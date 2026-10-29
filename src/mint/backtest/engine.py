"""Event-study backtest of the live setup rules.

Causality
  * Indicators are rolling/recursive, so values at bar t use bars <= t only.
  * Swing pivots need k bars after the pivot to be confirmed; `causal_pivots` masks pivots not yet confirmed at t,
    which makes the input identical to running the live code on history truncated at t (tested).
  * Signals are produced by the SAME function the live system uses: setups.evaluate(ind[:t+1], ...).
  * Default entry is the NEXT session's open; levels come from the plan computed at t's close.
  * R multiples are P&L / planned risk (signal close - stop), i.e. how the position would have been sized.

Exit rules (per bar, after entry)
  * open <= stop -> exit at the open (gap through stop: loss can exceed 1R)
  * open >= target -> exit at the open
  * low <= stop and high >= target on the same bar -> counted as STOP (intrabar order unknown; conservative)
  * low <= stop -> exit at stop;  high >= target -> exit at target
  * otherwise exit at the close of the `max_hold`-th bar (time exit); trades still open at the end of the data are
    'censored' and excluded from statistics.
Costs: Indian delivery charges + slippage from risk.CostModel on both legs.

Baselines (regime-matched controls, same bracket geometry)
  * random_same_date:  for every signal, K random OTHER instruments entered on the same date with the same
    stop distance in ATR units and the same reward/risk multiple.
  * uptrend_same_date: as above, restricted to instruments in an uptrend on that date.
  If the setup has an edge, signal trades should beat these, not just be positive.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Callable

import numpy as np
import pandas as pd

from mint.analytics import setups
from mint.analytics.risk import CostModel
from mint.analytics.technicals import compute_indicators, swing_points
from mint.core.models import SetupStatus
from mint.data import quality

PIVOT_K = 3
CLOSED = ("target", "stop", "gap_target", "gap_stop", "time")


@dataclass
class BacktestParams:
    index: str
    max_hold: int = 40
    entry: str = "next_open"            # next_open | signal_close
    baseline_samples: int = 5
    seed: int = 7
    split_fractions: tuple[float, float] = (0.6, 0.8)   # train end, validation end (share of calendar span)
    start: str | None = None
    end: str | None = None
    setups_cfg: dict = field(default_factory=dict)
    risk_cfg: dict = field(default_factory=dict)


# ---------------------------------------------------------------- causal helpers
def causal_pivots(piv_full: pd.DataFrame, t: int, k: int = PIVOT_K) -> pd.DataFrame:
    """Pivots as they were knowable at bar t (rows 0..t; the last k rows cannot be confirmed yet)."""
    p = piv_full.iloc[: t + 1].copy()
    if len(p) > 0:
        p.iloc[-min(k, len(p)):] = False
    return p


def candidate_mask(ind: pd.DataFrame, cfg: dict) -> np.ndarray:
    """Cheap vectorised NECESSARY conditions for any setup; the exact rule runs only on these bars.
    Must never exclude a bar the full rule would accept (tested against brute force)."""
    b, p = cfg["breakout"], cfg["pullback"]
    base_high = ind["high"].rolling(b["base_length"], min_periods=b["base_length"]).max().shift(1)
    brk = (ind["close"] > base_high) & (ind["vol_ratio"] >= b["min_volume_ratio"]) & (ind["close"] > ind["sma50"])
    pb = ((ind["close"] > ind["sma200"]) & (ind["sma50"] > ind["sma200"]) & ind["rsi14"].between(p["rsi_min"], p["rsi_max"])
          & (ind["close"] > ind["close"].shift(1)))
    ready = ind["sma200"].notna() & ind["atr14"].notna() & (np.arange(len(ind)) >= setups.MIN_BARS - 1)
    return (ready & (brk | pb)).to_numpy()


def detect_signals(ind: pd.DataFrame, setup_cfg: dict, risk_cfg: dict) -> dict[int, object]:
    """bar index -> TradePlan for every bar where the live rules find a setup (any status but no_setup)."""
    piv_full = swing_points(ind, k=PIVOT_K)
    out = {}
    for t in np.flatnonzero(candidate_mask(ind, setup_cfg)):
        plan = setups.evaluate(ind.iloc[: t + 1], setup_cfg, risk_cfg, piv=causal_pivots(piv_full, t))
        if plan.status in (SetupStatus.QUALIFYING, SetupStatus.BELOW_THRESHOLD):
            out[int(t)] = plan
    return out


# ---------------------------------------------------------------- trade simulation
def simulate_trade(o: np.ndarray, h: np.ndarray, l: np.ndarray, c: np.ndarray, t: int, stop: float, target: float,
                   max_hold: int, costs: CostModel, entry_mode: str = "next_open", planned_risk: float | None = None) -> dict:
    """R is measured against `planned_risk` (signal close - stop): the position is sized when the plan is made.
    Normalising by risk at the actual fill would explode when the next open lands just above the stop."""
    n = len(c)
    planned_risk = float(c[t] - stop) if planned_risk is None else float(planned_risk)
    if planned_risk <= 0:
        raise ValueError("planned risk must be positive")
    if entry_mode == "next_open":
        e_i = t + 1
        if e_i >= n:
            return {"exit_reason": "censored", "entry_index": None}
        entry = float(o[e_i])
        if entry <= stop:
            return {"exit_reason": "skipped_gap_below_stop", "entry_index": e_i, "entry": entry}
        if entry >= target:
            return {"exit_reason": "skipped_gap_above_target", "entry_index": e_i, "entry": entry}
        first_scan, check_open_from = e_i, e_i + 1
    elif entry_mode == "signal_close":
        e_i, entry = t, float(c[t])
        first_scan, check_open_from = t + 1, t + 1
    else:
        raise ValueError(f"unknown entry mode {entry_mode}")
    last = e_i + max_hold - (1 if entry_mode == "next_open" else 0)
    exit_i, exit_px, reason = None, None, None
    for j in range(first_scan, min(last, n - 1) + 1):
        if j >= check_open_from:
            if o[j] <= stop:
                exit_i, exit_px, reason = j, float(o[j]), "gap_stop"
                break
            if o[j] >= target:
                exit_i, exit_px, reason = j, float(o[j]), "gap_target"
                break
        if l[j] <= stop:  # includes the same-bar tie with the target: conservative
            exit_i, exit_px, reason = j, float(stop), "stop"
            break
        if h[j] >= target:
            exit_i, exit_px, reason = j, float(target), "target"
            break
    if reason is None:
        if last <= n - 1:
            exit_i, exit_px, reason = last, float(c[last]), "time"
        else:
            return {"exit_reason": "censored", "entry_index": e_i, "entry": entry}
    entry_cost = costs.side_cost(entry, "buy") + costs.slip(entry)
    exit_cost = costs.side_cost(exit_px, "sell") + costs.slip(exit_px)
    pnl = exit_px - entry - entry_cost - exit_cost
    return {"exit_reason": reason, "entry_index": e_i, "entry": entry, "exit_index": exit_i, "exit_price": exit_px,
            "r_net": pnl / planned_risk, "ret_net_pct": pnl / entry * 100, "bars_held": exit_i - e_i + 1}


# ---------------------------------------------------------------- per-instrument preparation
@dataclass
class Prepared:
    instrument_id: str
    ind: pd.DataFrame
    dates: np.ndarray
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    atr: np.ndarray
    valid: np.ndarray
    uptrend: np.ndarray
    jump_cum: np.ndarray
    signals: dict


def prepare(instrument_id: str, bars: pd.DataFrame, actions: pd.DataFrame | None, cfg_setups: dict,
            cfg_risk: dict) -> Prepared:
    bars, _ = quality.drop_placeholder_bars(bars)
    df = bars.copy()
    df.index = pd.to_datetime(df["date"])
    ind = compute_indicators(df[["open", "high", "low", "close", "volume"]].astype(float))
    slope = ind["sma200"] - ind["sma200"].shift(20)
    uptrend = ((ind["close"] > ind["sma50"]) & (ind["sma50"] > ind["sma200"]) & (slope > 0)).to_numpy()
    valid = (ind["sma200"].notna() & ind["atr14"].notna()).to_numpy() & (np.arange(len(ind)) >= setups.MIN_BARS - 1)
    split_dates = set(actions.loc[actions["action_type"] == "split", "ex_date"]) if actions is not None and len(actions) else set()
    ret = ind["close"].pct_change().abs().to_numpy()
    jumps = (ret > 0.20) & ~np.isin(np.array([d.date() for d in ind.index]), list(split_dates))
    return Prepared(instrument_id, ind, ind.index.values.astype("datetime64[D]"), ind["open"].to_numpy(),
                    ind["high"].to_numpy(), ind["low"].to_numpy(), ind["close"].to_numpy(), ind["atr14"].to_numpy(),
                    valid, uptrend, np.cumsum(jumps), detect_signals(ind, cfg_setups, cfg_risk))


def _tid(*parts) -> str:
    """Deterministic trade id: identical inputs and seed give identical runs."""
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def _jump_in(p: Prepared, lo: int, hi: int) -> bool:
    lo = max(lo, 1)
    return bool(p.jump_cum[hi] - p.jump_cum[lo - 1] > 0) if hi >= lo else False


# ---------------------------------------------------------------- orchestration
def run(prepared: list[Prepared], params: BacktestParams, echo: Callable[[str], None] | None = None) -> pd.DataFrame:
    """Simulate signal trades (two streams: 'qualifying' and 'all' detected setups, one open position per
    instrument+setup+stream) and their same-date baselines. Returns one row per trade."""
    costs = CostModel.from_config(params.risk_cfg)
    rng = np.random.default_rng(params.seed)
    by_id = {p.instrument_id: p for p in prepared}
    date_pos = {p.instrument_id: {d: i for i, d in enumerate(p.dates)} for p in prepared}
    start = np.datetime64(params.start) if params.start else None
    end = np.datetime64(params.end) if params.end else None
    rows: list[dict] = []

    def record(p: Prepared, t: int, sim: dict, **meta) -> dict:
        row = {"instrument_id": p.instrument_id, "signal_date": str(p.dates[t]), **meta, **{k: v for k, v in sim.items()
               if k not in ("entry_index", "exit_index")}}
        row["entry_date"] = str(p.dates[sim["entry_index"]]) if sim.get("entry_index") is not None else None
        row["exit_date"] = str(p.dates[sim["exit_index"]]) if sim.get("exit_index") is not None else None
        hi = sim.get("exit_index") or t
        row["discontinuity"] = _jump_in(p, t - 252, hi)
        rows.append(row)
        return row

    for p in sorted(prepared, key=lambda x: x.instrument_id):
        for stream in ("qualifying", "all"):
            busy_until: dict[str, int] = {}
            for t in sorted(p.signals):
                plan = p.signals[t]
                if stream == "qualifying" and plan.status != SetupStatus.QUALIFYING:
                    continue
                d = p.dates[t]
                if (start is not None and d < start) or (end is not None and d > end):
                    continue
                if t <= busy_until.get(plan.setup, -1):
                    continue
                stop, target = float(plan.stop), float(plan.targets[0].price)
                sim = simulate_trade(p.o, p.h, p.l, p.c, t, stop, target, params.max_hold, costs, params.entry)
                trade_id = _tid(p.instrument_id, t, plan.setup, stream, "signal")
                record(p, t, sim, trade_id=trade_id, setup=plan.setup, stream=stream, variant="signal",
                       qualifying=plan.status == SetupStatus.QUALIFYING, stop=stop, target=target,
                       planned_rr_net=plan.reward_risk_net, target_method=plan.targets[0].method, parent=None)
                busy_until[plan.setup] = sim.get("exit_index") or (len(p.c) if sim["exit_reason"] == "censored" else t)

                # same-date controls with identical geometry (stop in ATR units, reward/risk multiple)
                atr_t = p.atr[t]
                risk_atr = (plan.entry - stop) / atr_t
                rr = (target - plan.entry) / (plan.entry - stop)
                for variant in ("random_same_date", "uptrend_same_date"):
                    pool = []
                    for q_id, pos in date_pos.items():
                        if q_id == p.instrument_id or d not in pos:
                            continue
                        u = pos[d]
                        q = by_id[q_id]
                        if q.valid[u] and (variant == "random_same_date" or q.uptrend[u]):
                            pool.append((q_id, u))
                    if not pool:
                        continue
                    picks = rng.choice(len(pool), size=min(params.baseline_samples, len(pool)), replace=False)
                    for k in sorted(picks):
                        q_id, u = pool[k]
                        q = by_id[q_id]
                        ref = q.c[u]
                        b_stop = ref - risk_atr * q.atr[u]
                        b_target = ref + rr * (ref - b_stop)
                        bsim = simulate_trade(q.o, q.h, q.l, q.c, u, b_stop, b_target, params.max_hold, costs, params.entry)
                        record(q, u, bsim, trade_id=_tid(trade_id, u, q_id, variant, int(k)), setup=plan.setup, stream=stream,
                               variant=variant, qualifying=plan.status == SetupStatus.QUALIFYING, stop=b_stop,
                               target=b_target, planned_rr_net=None, target_method="matched_geometry", parent=trade_id)
        if echo:
            echo(f"  {p.instrument_id}: {len(p.signals)} setup bars")
    trades = pd.DataFrame(rows)
    if trades.empty:
        return trades
    return assign_splits(trades, params)


def assign_splits(trades: pd.DataFrame, params: BacktestParams) -> pd.DataFrame:
    """Chronological train / validation / test by signal date (calendar-span fractions). Rules in v1 were fixed
    a priori, so all three are out-of-sample for them; the split exists so future tuning touches train only."""
    d = pd.to_datetime(trades["signal_date"])
    lo, hi = d.min(), d.max()
    b1 = lo + (hi - lo) * params.split_fractions[0]
    b2 = lo + (hi - lo) * params.split_fractions[1]
    trades = trades.copy()
    trades["split"] = np.where(d <= b1, "train", np.where(d <= b2, "validation", "test"))
    trades.attrs["split_bounds"] = {"start": str(lo.date()), "train_end": str(b1.date()), "validation_end": str(b2.date()),
                                    "end": str(hi.date())}
    return trades


def data_fingerprint(bars_by_id: dict[str, pd.DataFrame]) -> dict:
    h = hashlib.sha256()
    n, lo, hi = 0, None, None
    for iid in sorted(bars_by_id):
        b = bars_by_id[iid]
        if b.empty:
            continue
        n += len(b)
        lo = min(lo, b["date"].min()) if lo else b["date"].min()
        hi = max(hi, b["date"].max()) if hi else b["date"].max()
        h.update(f"{iid}|{len(b)}|{b['date'].max()}|{round(float(b['close'].sum()), 2)}".encode())
    return {"instruments": len(bars_by_id), "bars": n, "first_date": str(lo), "last_date": str(hi), "sha256": h.hexdigest()[:16]}


def params_json(params: BacktestParams) -> str:
    return json.dumps(asdict(params), default=str, sort_keys=True)


def new_run_id() -> str:
    return f"bt-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"


def today() -> date:
    return date.today()
