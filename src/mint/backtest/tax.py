"""Indian capital-gains tax for listed equity (STT paid), for post-tax portfolio simulation.

Rules modelled (sale-date based):
  * Short-term (held <= 12 months): 15% up to 22-Jul-2024, 20% from 23-Jul-2024.
  * Long-term (held > 12 months): 10% up to 22-Jul-2024, 12.5% from 23-Jul-2024, on long-term gains above an
    annual exemption of Rs 1.0 lakh (FY to 2023-24) / Rs 1.25 lakh (FY 2024-25 onward).
  * Set-off: short-term losses offset short- then long-term gains; long-term losses offset long-term gains only;
    unabsorbed losses carry forward 8 financial years (FY = April-March).
  * Gains are computed on trade prices; transaction costs are not deducted (STT is not deductible; brokerage is,
    but is zero here) - slightly conservative.
  * Surcharge and cess are ignored. Tax for a financial year is paid at the first trade after that year ends; tax
    on the final, open year is accrued at the end of the simulation.
Not tax advice: a simplified model for comparing strategies.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date

CHANGE = date(2024, 7, 23)


def fy_of(d: date) -> int:
    """Financial year label by its starting calendar year: 1-Apr-2024..31-Mar-2025 -> 2024."""
    return d.year if d.month >= 4 else d.year - 1


def rates(sale: date) -> tuple[float, float]:
    return (0.20, 0.125) if sale >= CHANGE else (0.15, 0.10)


def lt_exemption_inr(fy: int) -> float:
    return 125_000.0 if fy >= 2024 else 100_000.0


@dataclass
class TaxBook:
    notional_capital_inr: float = 1_000_000.0       # converts the rupee exemption into NAV units (NAV starts at 1)
    lots: dict = field(default_factory=dict)        # instrument -> deque of [shares, cost, buy_date]
    realized: dict = field(default_factory=dict)    # fy -> {"st_gain", "st_tax_at_rate"...}
    carry_st: list = field(default_factory=list)    # [(fy, amount)]
    carry_lt: list = field(default_factory=list)
    paid: dict = field(default_factory=dict)        # fy -> tax paid (NAV units)

    def buy(self, key, shares: float, price: float, d: date) -> None:
        if shares > 0:
            self.lots.setdefault(key, deque()).append([shares, price, d])

    def sell(self, key, shares: float, price: float, d: date) -> None:
        q = self.lots.get(key, deque())
        fy = fy_of(d)
        st_rate, lt_rate = rates(d)
        bucket = self.realized.setdefault(fy, {"st": [], "lt": []})
        left = shares
        while left > 1e-12 and q:
            lot = q[0]
            take = min(left, lot[0])
            gain = (price - lot[1]) * take
            ((bucket["lt"] if (d - lot[2]).days > 365 else bucket["st"])).append((gain, st_rate if (d - lot[2]).days <= 365 else lt_rate))
            lot[0] -= take
            left -= take
            if lot[0] <= 1e-12:
                q.popleft()

    def tax_for(self, fy: int) -> float:
        """Tax for one financial year after set-off, exemption and carry-forward (mutates carry-forward state)."""
        b = self.realized.get(fy, {"st": [], "lt": []})
        st_g = [(g, r) for g, r in b["st"] if g > 0]
        lt_g = [(g, r) for g, r in b["lt"] if g > 0]
        st_loss = -sum(g for g, _ in b["st"] if g < 0)
        lt_loss = -sum(g for g, _ in b["lt"] if g < 0)
        # carried losses still within 8 years
        self.carry_st = [(f, a) for f, a in self.carry_st if fy - f <= 8 and a > 0]
        self.carry_lt = [(f, a) for f, a in self.carry_lt if fy - f <= 8 and a > 0]
        st_avail = st_loss + sum(a for _, a in self.carry_st)
        lt_avail = lt_loss + sum(a for _, a in self.carry_lt)
        self.carry_st, self.carry_lt = [], []

        def absorb(gains, avail):
            out = []
            for g, r in gains:
                use = min(g, avail)
                avail -= use
                if g - use > 0:
                    out.append((g - use, r))
            return out, avail
        st_left, st_avail = absorb(st_g, st_avail)
        lt_left, st_avail = absorb(lt_g, st_avail)           # short-term losses may offset long-term gains
        lt_left, lt_avail = absorb(lt_left, lt_avail)         # long-term losses only long-term gains
        exempt = lt_exemption_inr(fy) / self.notional_capital_inr
        lt_taxed = []
        for g, r in lt_left:
            use = min(g, exempt)
            exempt -= use
            if g - use > 0:
                lt_taxed.append((g - use, r))
        if st_avail > 0:
            self.carry_st.append((fy, st_avail))
        if lt_avail > 0:
            self.carry_lt.append((fy, lt_avail))
        return sum(g * r for g, r in st_left) + sum(g * r for g, r in lt_taxed)

    def settle_through(self, fy_exclusive: int) -> float:
        """Tax due for every unpaid financial year before `fy_exclusive`."""
        due = 0.0
        for fy in sorted(f for f in self.realized if f < fy_exclusive and f not in self.paid):
            t = self.tax_for(fy)
            self.paid[fy] = t
            due += t
        return due
