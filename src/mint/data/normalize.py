"""Pure normalisation functions: vendor payloads -> MINT data contracts. No network access here, so all of
it is unit-testable against saved fixtures."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")

# ---------------------------------------------------------------- financial statements (Yahoo)
# canonical metric -> (statement, ordered list of Yahoo line items; first present wins)
CANONICAL_METRICS: dict[str, tuple[str, list[str]]] = {
    "revenue": ("income", ["Total Revenue", "Operating Revenue"]),
    "gross_profit": ("income", ["Gross Profit"]),
    "operating_income": ("income", ["Operating Income"]),
    "ebitda": ("income", ["EBITDA"]),
    "ebit": ("income", ["EBIT"]),
    "pretax_income": ("income", ["Pretax Income"]),
    "net_income": ("income", ["Net Income Common Stockholders", "Net Income"]),
    "eps_diluted": ("income", ["Diluted EPS"]),
    "eps_basic": ("income", ["Basic EPS"]),
    "interest_expense": ("income", ["Interest Expense", "Interest Expense Non Operating"]),
    "unusual_items": ("income", ["Total Unusual Items"]),
    "total_assets": ("balance", ["Total Assets"]),
    "current_liabilities": ("balance", ["Current Liabilities"]),
    "total_debt": ("balance", ["Total Debt"]),
    "cash": ("balance", ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]),
    "total_equity": ("balance", ["Stockholders Equity", "Common Stock Equity"]),
    "minority_interest": ("balance", ["Minority Interest"]),
    "shares_outstanding": ("balance", ["Ordinary Shares Number", "Share Issued"]),
    "operating_cash_flow": ("cashflow", ["Operating Cash Flow"]),
    "capex": ("cashflow", ["Capital Expenditure"]),
    "free_cash_flow": ("cashflow", ["Free Cash Flow"]),
}

FINANCIAL_COLUMNS = ["period_end", "period_type", "statement", "metric", "value", "currency", "basis",
                     "source_field"]


def statement_to_long(frame: pd.DataFrame | None, statement: str, period_type: str, currency: str = "INR",
                      basis: str = "unknown") -> pd.DataFrame:
    """Yahoo statement (rows = line items, columns = period ends) -> long canonical rows.
    NaN values are dropped, never filled."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=FINANCIAL_COLUMNS)
    rows = []
    for metric, (stmt, fields) in CANONICAL_METRICS.items():
        if stmt != statement:
            continue
        for col in frame.columns:
            for f in fields:
                if f in frame.index and pd.notna(frame.at[f, col]):
                    rows.append({"period_end": pd.Timestamp(col).date(), "period_type": period_type,
                                 "statement": statement, "metric": metric, "value": float(frame.at[f, col]),
                                 "currency": currency, "basis": basis, "source_field": f})
                    break
    return pd.DataFrame(rows, columns=FINANCIAL_COLUMNS)


def attach_availability(fin: pd.DataFrame, earnings: pd.DataFrame, max_lag_days: int = 120) -> pd.DataFrame:
    """Point-in-time proxy: a period's figures are deemed public at the first earnings event after the period
    end (within max_lag_days). Unmatched periods keep available_at = NaT and are NOT backtest-safe."""
    fin = fin.copy()
    fin["available_at"] = pd.NaT
    fin["available_at_method"] = None
    if fin.empty or earnings is None or earnings.empty:
        return fin
    events = sorted(pd.to_datetime(earnings["event_time"], utc=True).dropna())
    def match(pe):
        start = pd.Timestamp(pe).tz_localize(IST).tz_convert("UTC")
        for ev in events:
            if start < ev <= start + pd.Timedelta(days=max_lag_days):
                return ev
        return pd.NaT
    lookup = {pe: match(pe) for pe in fin["period_end"].unique()}
    fin["available_at"] = fin["period_end"].map(lookup)
    fin.loc[fin["available_at"].notna(), "available_at_method"] = "earnings_date_match"
    return fin


def yahoo_bars(hist: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """yfinance history(auto_adjust=False, actions=True) -> (bars, actions)."""
    if hist is None or hist.empty:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "adj_close", "volume"]), \
            pd.DataFrame(columns=["ex_date", "action_type", "value"])
    h = hist.copy()
    idx = h.index.tz_convert(IST) if h.index.tz is not None else h.index
    h["date"] = [d.date() for d in idx]
    bars = h.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                             "Adj Close": "adj_close", "Volume": "volume"})
    bars = bars[["date", "open", "high", "low", "close", "adj_close", "volume"]].reset_index(drop=True)
    acts = []
    for _, r in h.iterrows():
        if r.get("Stock Splits", 0) not in (0, None) and pd.notna(r.get("Stock Splits")):
            acts.append({"ex_date": r["date"], "action_type": "split", "value": float(r["Stock Splits"])})
        if r.get("Dividends", 0) not in (0, None) and pd.notna(r.get("Dividends")):
            acts.append({"ex_date": r["date"], "action_type": "dividend", "value": float(r["Dividends"])})
    return bars, pd.DataFrame(acts, columns=["ex_date", "action_type", "value"])


def yahoo_earnings(ed: pd.DataFrame | None) -> pd.DataFrame:
    cols = ["event_time", "eps_estimate", "eps_reported", "surprise_pct"]
    if ed is None or ed.empty:
        return pd.DataFrame(columns=cols)
    e = ed.reset_index()
    e.columns = [str(c) for c in e.columns]
    out = pd.DataFrame({
        "event_time": pd.to_datetime(e.iloc[:, 0], utc=True),
        "eps_estimate": pd.to_numeric(e.get("EPS Estimate"), errors="coerce"),
        "eps_reported": pd.to_numeric(e.get("Reported EPS"), errors="coerce"),
        "surprise_pct": pd.to_numeric(e.get("Surprise(%)"), errors="coerce"),
    })
    return out.drop_duplicates("event_time")


# ---------------------------------------------------------------- price adjustment
def split_adjust(bars: pd.DataFrame, actions: pd.DataFrame) -> pd.DataFrame:
    """Back-adjust unadjusted OHLC and volume for splits/bonuses. A split with value r (new shares per old
    share, e.g. 5.0 for a 1:5 split, 2.0 for a 1:1 bonus) divides prices before the ex-date by r and
    multiplies volume by r. Bars ON the ex-date are already post-split."""
    out = bars.sort_values("date").reset_index(drop=True).copy()
    splits = actions[actions["action_type"] == "split"] if not actions.empty else actions
    factor = pd.Series(1.0, index=out.index)
    for _, s in splits.iterrows():
        if s["value"] <= 0:
            raise ValueError(f"invalid split ratio {s['value']}")
        factor[out["date"] < s["ex_date"]] *= s["value"]
    for col in ("open", "high", "low", "close"):
        out[col] = out[col] / factor
    out["volume"] = out["volume"] * factor
    return out


# ---------------------------------------------------------------- NSE files
def nse_index_csv(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content))
    df.columns = [c.strip() for c in df.columns]
    df = df.rename(columns={"Company Name": "name", "Industry": "industry", "Symbol": "symbol",
                            "Series": "series", "ISIN Code": "isin"})
    for c in ("name", "industry", "symbol", "series", "isin"):
        df[c] = df[c].astype(str).str.strip()
    return df[["symbol", "name", "industry", "series", "isin"]]


def nse_bhavcopy(content: bytes) -> pd.DataFrame:
    """UDiFF CM bhavcopy (zip or csv bytes) -> contract columns, equity series only (EQ/BE/BZ/SM)."""
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            content = z.read(z.namelist()[0])
    df = pd.read_csv(io.BytesIO(content))
    df = df[df["SctySrs"].isin(["EQ", "BE", "BZ", "SM"])]
    out = pd.DataFrame({
        "date": pd.to_datetime(df["TradDt"]).dt.date,
        "symbol": df["TckrSymb"].astype(str).str.strip(),
        "isin": df["ISIN"].astype(str),
        "series": df["SctySrs"].astype(str),
        "open": df["OpnPric"].astype(float), "high": df["HghPric"].astype(float),
        "low": df["LwPric"].astype(float), "close": df["ClsPric"].astype(float),
        "prev_close": df["PrvsClsgPric"].astype(float),
        "volume": df["TtlTradgVol"].astype(float), "traded_value": df["TtlTrfVal"].astype(float),
    })
    return out.reset_index(drop=True)


ANNOUNCEMENT_COLUMNS = ["ann_id", "symbol", "isin", "company", "subject", "body", "category", "materiality",
                        "disseminated_at", "attachment_url", "has_xbrl", "industry"]

# (category, materiality, pattern on subject + body). First match wins; order matters.
_ANN_RULES: list[tuple[str, str, str]] = [
    ("financial_results", "high", r"financial result|unaudited.*results|audited.*results"),
    ("order_win", "high", r"bagging|receiving of order|order[s]? (worth|from|received)|letter of award|contract"),
    ("acquisition_or_merger", "high", r"acquisition|amalgamation|merger|scheme of arrangement|demerger"),
    ("capital_raise", "high", r"qualified institutions placement|\bqip\b|preferential issue|rights issue|fund rais"),
    ("credit_rating", "medium", r"credit rating"),
    ("corporate_action", "medium", r"dividend|bonus|split|buy ?back|record date"),
    ("management_change", "medium", r"change in (director|management|kmp|auditor)|resignation|appointment"),
    ("regulatory_or_legal", "medium", r"litigation|penalty|sebi order|show cause|tax demand|regulatory"),
    ("investor_meet", "low", r"analyst|institutional investor meet|con\. call|earnings call|transcript|recording"),
    ("press_release", "low", r"press release|media release"),
    ("insider_or_sast", "low", r"sast|insider trading|reg(ulation)? 7\(|pledge"),
    ("routine", "routine", r"newspaper publication|trading window|74\s*\(5\)|certificate|loss of share|duplicate share"),
]


def classify_announcement(subject: str, body: str) -> tuple[str, str]:
    text = f"{subject} {body}".lower()
    for cat, mat, pat in _ANN_RULES:
        if re.search(pat, text):
            return cat, mat
    if "outcome of board meeting" in text:
        return "board_outcome", "medium"
    return "other", "low"


def nse_announcements(items: list[dict]) -> pd.DataFrame:
    rows = []
    for x in items:
        subject, body = str(x.get("desc") or ""), str(x.get("attchmntText") or "")
        cat, mat = classify_announcement(subject, body)
        ts = x.get("exchdisstime") or x.get("an_dt")
        try:
            disseminated = datetime.strptime(ts, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
        except (TypeError, ValueError):
            disseminated = None
        ann_id = str(x.get("seq_id") or hashlib.sha1(f"{x.get('symbol')}|{ts}|{subject}".encode()).hexdigest()[:16])
        rows.append({"ann_id": f"nse:{ann_id}", "symbol": str(x.get("symbol") or "").strip(), "isin": x.get("sm_isin"),
                     "company": x.get("sm_name"), "subject": subject, "body": body, "category": cat,
                     "materiality": mat, "disseminated_at": disseminated, "attachment_url": x.get("attchmntFile"),
                     "has_xbrl": bool(x.get("hasXbrl")), "industry": x.get("smIndustry")})
    df = pd.DataFrame(rows, columns=ANNOUNCEMENT_COLUMNS)
    return df.drop_duplicates("ann_id")


# ---------------------------------------------------------------- NSE securities master
SECURITY_COLUMNS = ["symbol", "name", "series", "isin", "listing_date", "face_value"]


def nse_equity_list(content: bytes) -> pd.DataFrame:
    """EQUITY_L.csv (every NSE-listed equity) -> SECURITY_COLUMNS. Header names carry stray spaces upstream."""
    df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False)
    df.columns = [c.strip().upper() for c in df.columns]
    out = pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(),
        "name": df["NAME OF COMPANY"].str.strip(),
        "series": df["SERIES"].str.strip(),
        "isin": df["ISIN NUMBER"].str.strip().replace("", None),
        "listing_date": pd.to_datetime(df["DATE OF LISTING"].str.strip(), format="%d-%b-%Y", errors="coerce").dt.date,
        "face_value": pd.to_numeric(df["FACE VALUE"].str.strip(), errors="coerce"),
    })
    out = out[(out["symbol"] != "") & (out["name"] != "")]
    return out.drop_duplicates("symbol").reset_index(drop=True)


# ---------------------------------------------------------------- NSE live market JSON
def _num(v) -> float | None:
    """NSE live JSON mixes numbers, numeric strings and '-' placeholders. Unparseable -> None (never 0)."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return None if v != v else float(v)
    s = str(v).replace(",", "").strip()
    if s in ("", "-", "NA", "N/A", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _int(v) -> int | None:
    f = _num(v)
    return None if f is None else int(f)


def _nse_ts(s, formats=("%Y-%m-%d %H:%M:%S", "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y")) -> datetime | None:
    """NSE timestamps are IST wall-clock strings in several formats."""
    if not s:
        return None
    for f in formats:
        try:
            return datetime.strptime(str(s).strip(), f).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


QUOTE_COLUMNS = ["symbol", "name", "series", "ltp", "change", "pct_change", "open", "high", "low", "prev_close",
                 "volume", "traded_value", "year_high", "year_low", "as_of"]


def nse_index_quotes(payload: dict) -> tuple[list[dict], dict]:
    """marketWatchApi getIndicesData -> (constituent quotes, meta). The index's own row (no series) is dropped.
    meta: index_name, advances, declines, unchanged, timestamp (IST), market_status ('Open'/'Closed'/...)."""
    data = (payload or {}).get("data") or {}
    rows = data.get("data") or []
    if not isinstance(rows, list):
        raise ValueError("unexpected getIndicesData payload: data.data is not a list")
    index_row = next((r for r in rows if not r.get("series")), None)
    quotes = []
    for r in rows:
        sym = str(r.get("symbol") or "").strip()
        if not sym or not r.get("series"):
            continue
        quotes.append({
            "symbol": sym, "name": r.get("companyName"), "series": r.get("series"),
            "ltp": _num(r.get("lastPrice")), "change": _num(r.get("change")), "pct_change": _num(r.get("pChange")),
            "open": _num(r.get("open")), "high": _num(r.get("dayHigh")), "low": _num(r.get("dayLow")),
            "prev_close": _num(r.get("previousClose")), "volume": _num(r.get("totalTradedVolume")),
            "traded_value": _num(r.get("totalTradedValue")), "year_high": _num(r.get("yearHigh")),
            "year_low": _num(r.get("yearLow")), "as_of": _nse_ts(r.get("lastUpdateTime")),
        })
    adu = data.get("aduCount") or {}
    ms = data.get("marketStatus") or {}
    meta = {"index_name": (index_row or {}).get("symbol"), "advances": _int(adu.get("advances")),
            "declines": _int(adu.get("declines")), "unchanged": _int(adu.get("unchange")),
            "timestamp": _nse_ts(data.get("timestamp")), "market_status": ms.get("marketStatus")}
    return quotes, meta


INDEX_COLUMNS = ["name", "category", "last", "change", "pct_change", "open", "high", "low", "prev_close", "advances",
                 "declines", "unchanged", "year_high", "year_low", "as_of"]


def nse_all_indices(payload: dict) -> list[dict]:
    """/api/allIndices -> one row per index. Rows carry no own timestamp; the payload-level one applies to all."""
    rows = (payload or {}).get("data")
    if not isinstance(rows, list):
        raise ValueError("unexpected allIndices payload: data is not a list")
    as_of = _nse_ts(payload.get("timestamp"))
    out, seen = [], set()
    for r in rows:
        name = str(r.get("index") or r.get("indexSymbol") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "category": r.get("key"), "last": _num(r.get("last")),
                    "change": _num(r.get("variation")), "pct_change": _num(r.get("percentChange")),
                    "open": _num(r.get("open")), "high": _num(r.get("high")), "low": _num(r.get("low")),
                    "prev_close": _num(r.get("previousClose")), "advances": _int(r.get("advances")),
                    "declines": _int(r.get("declines")), "unchanged": _int(r.get("unchanged")),
                    "year_high": _num(r.get("yearHigh")), "year_low": _num(r.get("yearLow")), "as_of": as_of})
    return out


def nse_market_status(payload: dict) -> list[dict]:
    """/api/marketStatus -> [{market, status, trade_date, message}] for the market segments listed."""
    out = []
    for r in (payload or {}).get("marketState") or []:
        if not r.get("market"):
            continue
        out.append({"market": r["market"], "status": r.get("marketStatus"), "trade_date": r.get("tradeDate"),
                    "message": r.get("marketStatusMessage")})
    return out


# ---------------------------------------------------------------- RSS / Atom news feeds
_TAG_RE = re.compile(r"<[^>]+>")
_ATOM = "{http://www.w3.org/2005/Atom}"


def _clean_text(s: str | None, limit: int | None = None) -> str:
    import html
    if not s:
        return ""
    t = html.unescape(_TAG_RE.sub(" ", html.unescape(s)))
    t = re.sub(r"\s+", " ", t).strip()
    if limit and len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0] + " …"
    return t


def _rss_time(s: str | None) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom). A timestamp without a zone is taken as IST (Indian publishers, e.g. RBI)."""
    from email.utils import parsedate_to_datetime
    if not s:
        return None
    s = s.strip()
    dt = None
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            for f in ("%d %b %Y %H:%M:%S %z", "%d %b %Y %H:%M:%S", "%d %b, %Y %z", "%d %b, %Y"):
                try:
                    dt = datetime.strptime(s, f)
                    break
                except ValueError:
                    continue
    if dt is None:
        return None
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt


def _canonical_url(url: str) -> str:
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def rss_items(content: bytes, summary_limit: int = 500) -> list[dict]:
    """RSS 2.0 or Atom bytes -> [{guid, title, link, summary, published_at}]. Headlines, summaries and links only:
    no article bodies. Parsed with defusedxml (feeds are untrusted input). Items without a title are dropped."""
    import defusedxml.ElementTree as ET
    root = ET.fromstring(content)
    out = []
    items = root.findall(".//item")
    atom = not items
    if atom:
        items = root.findall(f".//{_ATOM}entry")
    for it in items:
        if atom:
            title = it.findtext(f"{_ATOM}title")
            link_el = it.find(f"{_ATOM}link[@rel='alternate']")   # Element truthiness = has children: test None
            if link_el is None:
                link_el = it.find(f"{_ATOM}link")
            link = link_el.get("href") if link_el is not None else None
            summary = it.findtext(f"{_ATOM}summary") or it.findtext(f"{_ATOM}content")
            published = it.findtext(f"{_ATOM}published") or it.findtext(f"{_ATOM}updated")
            guid = it.findtext(f"{_ATOM}id")
        else:
            title, link = it.findtext("title"), it.findtext("link")
            summary, published, guid = it.findtext("description"), it.findtext("pubDate"), it.findtext("guid")
        title = _clean_text(title)
        if not title:
            continue
        link = _canonical_url(link) if link and link.strip() else None
        out.append({"guid": (guid or "").strip() or None, "title": title, "link": link,
                    "summary": _clean_text(summary, summary_limit) or None, "published_at": _rss_time(published)})
    return out


def news_id(source: str, guid: str | None, link: str | None, title: str) -> str:
    """'<source>:<hash>'. The canonical link is preferred (stable across a publisher's overlapping feeds)."""
    key = link or guid or title
    return f"{source}:{hashlib.sha1(key.encode()).hexdigest()[:16]}"
