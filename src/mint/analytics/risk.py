"""Reward-to-risk arithmetic for long trades, including Indian delivery-equity costs and slippage.

Convention used everywhere in MINT: reward_risk = reward / risk, displayed as "R:R 2.0" meaning
2 units of potential reward per 1 unit of planned risk (equivalently risk:reward = 1:2).

    reward per share = target - entry
    risk per share   = entry - stop
Net figures subtract round-trip costs (statutory charges + slippage) from reward and add them to risk.
A stop is a plan, not a guarantee: gaps can fill below it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CostModel:
    brokerage_pct: float = 0.0
    stt_pct: float = 0.1
    exchange_txn_pct: float = 0.00297
    sebi_pct: float = 0.0001
    stamp_duty_buy_pct: float = 0.015
    gst_pct_on_fees: float = 18.0
    dp_charge_per_sell_inr: float = 15.93
    slippage_bps: float = 10.0
    reference_position_inr: float = 100_000.0   # used to amortise fixed per-order charges per share

    @classmethod
    def from_config(cls, risk_cfg: dict) -> "CostModel":
        c = risk_cfg.get("costs", {})
        return cls(
            brokerage_pct=c.get("brokerage_pct", 0.0),
            stt_pct=c.get("stt_pct", 0.1),
            exchange_txn_pct=c.get("exchange_txn_pct", 0.00297),
            sebi_pct=c.get("sebi_pct", 0.0001),
            stamp_duty_buy_pct=c.get("stamp_duty_buy_pct", 0.015),
            gst_pct_on_fees=c.get("gst_pct_on_fees", 18.0),
            dp_charge_per_sell_inr=c.get("dp_charge_per_sell_inr", 15.93),
            slippage_bps=risk_cfg.get("slippage_bps", 10.0),
            reference_position_inr=risk_cfg.get("reference_position_inr", 100_000.0),
        )

    def side_cost(self, price: float, side: str) -> float:
        """Statutory + broker charges per share for one side ('buy' | 'sell'), excluding slippage."""
        p = price / 100.0
        brokerage = self.brokerage_pct * p
        exch = self.exchange_txn_pct * p
        sebi = self.sebi_pct * p
        gst = (brokerage + exch + sebi) * self.gst_pct_on_fees / 100.0
        cost = brokerage + exch + sebi + gst + self.stt_pct * p
        if side == "buy":
            cost += self.stamp_duty_buy_pct * p
        else:
            shares = max(self.reference_position_inr / price, 1.0)
            cost += self.dp_charge_per_sell_inr * (1 + self.gst_pct_on_fees / 100.0) / shares
        return cost

    def slip(self, price: float) -> float:
        return price * self.slippage_bps / 10_000.0


@dataclass(frozen=True)
class RewardRisk:
    reward_gross: float
    risk_gross: float
    rr_gross: float | None
    reward_net: float
    risk_net: float
    rr_net: float | None
    cost_to_target: float
    cost_to_stop: float


def reward_risk(entry: float, stop: float, target: float, costs: CostModel | None = None) -> RewardRisk:
    if not (stop < entry < target):
        raise ValueError(f"long trade requires stop < entry < target (got {stop}, {entry}, {target})")
    costs = costs or CostModel(stt_pct=0, exchange_txn_pct=0, sebi_pct=0, stamp_duty_buy_pct=0,
                               gst_pct_on_fees=0, dp_charge_per_sell_inr=0, slippage_bps=0)
    reward, risk = target - entry, entry - stop
    entry_cost = costs.side_cost(entry, "buy") + costs.slip(entry)
    cost_t = entry_cost + costs.side_cost(target, "sell") + costs.slip(target)
    cost_s = entry_cost + costs.side_cost(stop, "sell") + costs.slip(stop)
    reward_net, risk_net = reward - cost_t, risk + cost_s
    return RewardRisk(
        reward_gross=reward, risk_gross=risk, rr_gross=reward / risk,
        reward_net=reward_net, risk_net=risk_net, rr_net=(reward_net / risk_net) if reward_net > 0 else 0.0,
        cost_to_target=cost_t, cost_to_stop=cost_s,
    )


def position_size(capital_at_risk_inr: float, entry: float, stop: float) -> int:
    """Shares such that a stop-out loses about `capital_at_risk_inr` (before gaps)."""
    risk = entry - stop
    if risk <= 0:
        raise ValueError("stop must be below entry")
    return int(capital_at_risk_inr // risk)
