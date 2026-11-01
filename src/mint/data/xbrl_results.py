"""Parser for SEBI/NSE quarterly financial-results XBRL (Ind-AS, non-bank), both eras:

  * 2017-2024 "corporates-financial-results" filings: BSE taxonomy (in-bse-fin namespace), plain XML.
  * 2025+ "Integrated Filing - Financials": SEBI taxonomy (in-capmkt namespace), plain XML alongside iXBRL.

Both use the same element local names and context-id convention: contexts starting "One" describe the CURRENT
QUARTER and "Four" the YEAR-TO-DATE period. Context period elements are unreliable (YTD contexts can carry the
quarter's dates), so the period of each context is read from the DateOfStart/EndOfReportingPeriod facts.

Values are in absolute INR (EPS in INR per share). Nothing is inferred: a metric missing from the filing is absent
from the output. Derived metrics are computed only from reported lines, with definitions below.

    ebit                = profit before tax + finance costs
    operating_income    = profit before tax + finance costs - other income - exceptional items
    ebitda              = operating_income + depreciation & amortisation
    shares_outstanding  = paid-up equity capital / face value per share
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from defusedxml import ElementTree as SafeET

PARSER_VERSION = "1"

# canonical metric -> XBRL local name(s); first present wins
LINE_ITEMS: dict[str, list[str]] = {
    "revenue": ["RevenueFromOperations"],
    "other_income": ["OtherIncome"],
    "total_income": ["Income"],
    "total_expenses": ["Expenses"],
    "employee_cost": ["EmployeeBenefitExpense"],
    "finance_costs": ["FinanceCosts"],
    "depreciation": ["DepreciationDepletionAndAmortisationExpense"],
    "exceptional_items": ["ExceptionalItemsBeforeTax"],
    "pretax_income": ["ProfitBeforeTax"],
    "tax": ["TaxExpense"],
    "net_income_total": ["ProfitLossForPeriod"],
    "net_income_owners": ["ProfitOrLossAttributableToOwnersOfParent"],
    "eps_basic": ["BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                  "BasicEarningsLossPerShareFromContinuingOperations"],
    "eps_diluted": ["DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                    "DilutedEarningsLossPerShareFromContinuingOperations"],
    "paid_up_capital": ["PaidUpValueOfEquityShareCapital"],
    "face_value": ["FaceValueOfEquityShareCapital"],
}


@dataclass
class ParsedResult:
    symbol: str | None
    basis: str | None                 # consolidated | standalone
    audited: str | None
    period_start: date | None
    period_end: date | None
    ytd_start: date | None
    quarter: dict[str, float] = field(default_factory=dict)
    ytd: dict[str, float] = field(default_factory=dict)
    segments: list[dict] = field(default_factory=list)   # [{name, revenue, result}] for the quarter
    warnings: list[str] = field(default_factory=list)
    is_bank_format: bool = False


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _num(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        return float(text.strip().replace(",", ""))
    except ValueError:
        return None


def _date(text: str | None) -> date | None:
    try:
        return date.fromisoformat(text.strip()[:10]) if text else None
    except ValueError:
        return None


def parse(content: bytes) -> ParsedResult:
    root = SafeET.fromstring(content)
    facts: dict[str, dict[str, str]] = {}      # local name -> {context id: text}
    symbol = None
    for el in root.iter():
        name = _local(el.tag)
        if name == "identifier" and symbol is None:
            symbol = (el.text or "").strip() or None
        ctx = el.get("contextRef")
        if ctx is not None:
            facts.setdefault(name, {})[ctx] = el.text or ""

    starts, ends = facts.get("DateOfStartOfReportingPeriod", {}), facts.get("DateOfEndOfReportingPeriod", {})
    q_ctx = "OneD" if "OneD" in starts else next((c for c in starts if c.startswith("One")), None)
    y_ctx = "FourD" if "FourD" in starts else next((c for c in starts if c.startswith("Four")), None)
    res = ParsedResult(symbol=symbol, basis=None, audited=None, period_start=_date(starts.get(q_ctx)),
                       period_end=_date(ends.get(q_ctx)), ytd_start=_date(starts.get(y_ctx)))
    nature = (facts.get("NatureOfReportStandaloneConsolidated", {}).get(q_ctx) or "").strip().lower()
    res.basis = "consolidated" if nature.startswith("consol") else "standalone" if nature.startswith("standalone") else None
    res.audited = (facts.get("WhetherResultsAreAuditedOrUnaudited", {}).get(q_ctx) or "").strip() or None
    if q_ctx is None or res.period_end is None:
        res.warnings.append("current-quarter context not found")
        return res
    if res.period_start and not 80 <= (res.period_end - res.period_start).days <= 95:
        res.warnings.append(f"current context spans {res.period_start}..{res.period_end}, not a quarter")

    for metric, names in LINE_ITEMS.items():
        for n in names:
            if n in facts:
                v = _num(facts[n].get(q_ctx))
                if v is not None:
                    res.quarter[metric] = v
                yv = _num(facts[n].get(y_ctx)) if y_ctx else None
                if yv is not None:
                    res.ytd[metric] = yv
                break
    res.is_bank_format = "revenue" not in res.quarter and "InterestEarned" in facts
    if res.is_bank_format:
        res.warnings.append("bank results format: only net income / EPS are mapped in parser v1")
        for metric, n in (("net_income_total", "ProfitLossForThePeriod"), ("interest_earned", "InterestEarned")):
            v = _num(facts.get(n, {}).get(q_ctx))
            if v is not None:
                res.quarter.setdefault(metric, v)
    _derive(res.quarter)
    _derive(res.ytd)

    # Segment revenue for the quarter. Context ids differ by era: "OneReportableSegmentRevenue03D" (2017-24, result in
    # a sibling "...SegmentResult03D" context) and "OneReportable3D" (integrated filings, result in the same context).
    names = facts.get("DescriptionOfReportableSegment", {})
    seg_rev = facts.get("SegmentRevenue", {})
    seg_res = facts.get("SegmentResult", {})
    for ctx, text in names.items():
        if ctx.startswith("One") and "Reportable" in ctx and ctx in seg_rev:
            result = seg_res.get(ctx, seg_res.get(ctx.replace("SegmentRevenue", "SegmentResult")))
            res.segments.append({"name": text.strip(), "revenue": _num(seg_rev.get(ctx)), "result": _num(result)})
    return res


def _derive(m: dict[str, float]) -> None:
    owners = m.get("net_income_owners")
    m["net_income"] = owners if owners is not None else m.get("net_income_total")
    if m["net_income"] is None:
        del m["net_income"]
    pbt, fin = m.get("pretax_income"), m.get("finance_costs")
    if pbt is not None and fin is not None:
        m["ebit"] = pbt + fin
        oi, exc = m.get("other_income"), m.get("exceptional_items")
        if oi is not None:
            m["operating_income"] = pbt + fin - oi - (exc or 0.0)
            if m.get("depreciation") is not None:
                m["ebitda"] = m["operating_income"] + m["depreciation"]
    cap, fv = m.get("paid_up_capital"), m.get("face_value")
    if cap and fv and fv > 0:
        m["shares_outstanding"] = cap / fv


# ---------------------------------------------------------------- filing lists (pure normalisation)
FILING_COLUMNS = ["filing_id", "symbol", "source", "period_start", "period_end", "basis", "audited",
                  "disseminated_at", "xbrl_url", "is_bank", "revised"]


def _ist(text: str | None, fmts=("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M")):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if not text:
        return None
    for f in fmts:
        try:
            return datetime.strptime(text.strip(), f).replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        except ValueError:
            continue
    return None


def _day(text: str | None):
    from datetime import datetime
    try:
        return datetime.strptime(text.strip().title(), "%d-%b-%Y").date() if text else None
    except ValueError:
        return None


def nse_results_list(items: list[dict]) -> list[dict]:
    """/api/corporates-financial-results (filings up to Dec-2024). Dissemination time = exchdisstime."""
    out = []
    for x in items:
        if (x.get("period") or "").lower() != "quarterly":
            continue
        url = x.get("xbrl") or ""
        basis = "consolidated" if (x.get("consolidated") or "").lower() == "consolidated" else "standalone"
        out.append({"filing_id": f"nse_results:{x.get('seqNumber')}", "symbol": x.get("symbol"), "source": "nse_results",
                    "period_start": _day(x.get("fromDate")), "period_end": _day(x.get("toDate")), "basis": basis,
                    "audited": x.get("audited"), "disseminated_at": _ist(x.get("exchdisstime") or x.get("broadCastDate")),
                    "xbrl_url": url if url.lower().endswith(".xml") else None, "is_bank": x.get("bank") == "Y",
                    "revised": False})
    return out


def nse_integrated_list(payload: dict) -> list[dict]:
    """/api/integrated-filing-results (2025+). Dissemination time = the later of broadcast and creation time."""
    out = []
    for x in (payload or {}).get("data", []):
        if "financial" not in (x.get("type") or "").lower():
            continue
        times = [t for t in (_ist(x.get("broadcast_Date")), _ist(x.get("creation_Date"))) if t is not None]
        url = x.get("xbrl") or ""
        basis = "consolidated" if (x.get("consolidated") or "").lower() == "consolidated" else "standalone"
        out.append({"filing_id": f"nse_integrated:{x.get('seq_Id')}", "symbol": x.get("symbol"), "source": "nse_integrated",
                    "period_start": None, "period_end": _day(x.get("qe_Date")), "basis": basis, "audited": x.get("audited"),
                    "disseminated_at": max(times) if times else None,
                    "xbrl_url": url if url.lower().endswith(".xml") else None, "is_bank": False,
                    "revised": bool(x.get("revised_Date"))})
    return out


def choose_filings(rows: list[dict], since: date | None = None) -> list[dict]:
    """One filing per quarter: consolidated if the company files one, else standalone; the EARLIEST dissemination
    of that (period, basis) - the originally reported figures are what the market knew (revisions come later)."""
    best: dict = {}
    for r in rows:
        if r["period_end"] is None or r["disseminated_at"] is None or not r["xbrl_url"]:
            continue
        if since and r["period_end"] < since:
            continue
        key = r["period_end"]
        cur = best.get(key)
        rank = (0 if r["basis"] == "consolidated" else 1, r["disseminated_at"])
        if cur is None or rank < (0 if cur["basis"] == "consolidated" else 1, cur["disseminated_at"]):
            best[key] = r
    return [best[k] for k in sorted(best)]
