"""Full-market history from NSE (iteration 7, survivorship-safe universe): pure parsers, no network.

  * Legacy bhavcopy `cmDDMMMYYYYbhav.csv.zip` (to early Jul-2024) and UDiFF CM bhavcopy (from Jul-2024):
    unadjusted official OHLC, volume, traded value, ISIN for every traded security.
  * Corporate actions (NSE API): split / bonus / consolidation factors parsed from the subject text.
  * Symbol changes (`symbolchange.csv`): old -> new symbol with effective date.

NSE's legacy PREVCLOSE is NOT adjusted for splits (verified: CHOLAFIN 14-Jun-2019 1:5 split shows PREVCLOSE 1471.2,
CLOSE 291.35), so adjustment uses the parsed corporate actions.
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime

import pandas as pd

EOD_COLUMNS = ["date", "symbol", "isin", "open", "high", "low", "close", "prev_close", "volume", "traded_value", "trades"]


def _unzip(content: bytes) -> bytes:
    if content[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            return z.read(z.namelist()[0])
    return content


def parse_legacy_bhavcopy(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(_unzip(content)))
    df.columns = [c.strip() for c in df.columns]
    df = df[df["SERIES"].astype(str).str.strip() == "EQ"]
    ts = df["TIMESTAMP"].astype(str).str.strip()
    when = pd.to_datetime(ts, format="%d-%b-%Y", errors="coerce")
    when = when.fillna(pd.to_datetime(ts, format="%d-%b-%y", errors="coerce"))   # e.g. 13-Jul-20 (Jul-2020 files)
    if when.isna().any():
        raise ValueError(f"unparseable TIMESTAMP values: {sorted(set(ts[when.isna()]))[:3]}")
    out = pd.DataFrame({
        "date": when.dt.date,
        "symbol": df["SYMBOL"].astype(str).str.strip(), "isin": df["ISIN"].astype(str).str.strip(),
        "open": df["OPEN"].astype(float), "high": df["HIGH"].astype(float), "low": df["LOW"].astype(float),
        "close": df["CLOSE"].astype(float), "prev_close": df["PREVCLOSE"].astype(float),
        "volume": df["TOTTRDQTY"].astype(float), "traded_value": df["TOTTRDVAL"].astype(float),
        "trades": pd.to_numeric(df.get("TOTALTRADES"), errors="coerce"),
    })
    return out.drop_duplicates(["date", "symbol"]).reset_index(drop=True)


def parse_udiff_bhavcopy(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(_unzip(content)))
    df = df[df["SctySrs"].astype(str).str.strip() == "EQ"]
    out = pd.DataFrame({
        "date": pd.to_datetime(df["TradDt"]).dt.date, "symbol": df["TckrSymb"].astype(str).str.strip(),
        "isin": df["ISIN"].astype(str).str.strip(),
        "open": df["OpnPric"].astype(float), "high": df["HghPric"].astype(float), "low": df["LwPric"].astype(float),
        "close": df["ClsPric"].astype(float), "prev_close": df["PrvsClsgPric"].astype(float),
        "volume": df["TtlTradgVol"].astype(float), "traded_value": df["TtlTrfVal"].astype(float),
        "trades": pd.to_numeric(df.get("TtlNbOfTxsExctd"), errors="coerce"),
    })
    return out.drop_duplicates(["date", "symbol"]).reset_index(drop=True)


# ---------------------------------------------------------------- corporate actions
_BONUS = re.compile(r"bonus\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", re.I)
_FV = re.compile(r"(?:from|of)\s*(?:rs\.?|re\.?|inr)?\s*(\d+(?:\.\d+)?)\s*/?-?\s*(?:per share)?\s*(?:each\s*)?to\s*(?:rs\.?|re\.?|inr)?\s*(\d+(?:\.\d+)?)", re.I)


def action_factor(subject: str) -> tuple[str, float | None]:
    """(kind, factor). factor = new shares per old share for the back-adjustment: prices before the ex-date are
    divided by it. Bonus a:b (a new for every b held) -> (a+b)/b; split/sub-division from Rs X to Rs Y -> X/Y;
    consolidation from Rs X to Rs Y -> X/Y (< 1). Anything else -> factor None (no price adjustment)."""
    s = (subject or "").strip()
    low = s.lower()
    m = _BONUS.search(s)
    if m and "bonus" in low:
        a, b = float(m.group(1)), float(m.group(2))
        return ("bonus", (a + b) / b) if a > 0 and b > 0 else ("bonus", None)
    if "split" in low or "sub-division" in low or "subdivision" in low or "consolidation" in low:
        m = _FV.search(s)
        if m:
            x, y = float(m.group(1)), float(m.group(2))
            if x > 0 and y > 0 and x != y:
                return ("consolidation" if "consolidation" in low else "split"), x / y
        return ("split" if "split" in low else "consolidation"), None
    if "demerger" in low or "scheme of arrangement" in low:
        return "demerger", None
    if "rights" in low:
        return "rights", None
    if "dividend" in low:
        return "dividend", None
    return "other", None


def parse_corporate_actions(items: list[dict]) -> pd.DataFrame:
    rows = []
    for x in items:
        if (x.get("series") or "").strip() not in ("EQ", "BE", ""):
            continue
        try:
            ex = datetime.strptime((x.get("exDate") or "").strip(), "%d-%b-%Y").date()
        except ValueError:
            continue
        kind, factor = action_factor(x.get("subject") or "")
        rows.append({"symbol": (x.get("symbol") or "").strip(), "isin": x.get("isin"), "ex_date": ex,
                     "subject": (x.get("subject") or "").strip()[:300], "kind": kind, "factor": factor})
    df = pd.DataFrame(rows, columns=["symbol", "isin", "ex_date", "subject", "kind", "factor"])
    return df.drop_duplicates(["symbol", "ex_date", "subject"])


def parse_symbol_changes(content: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(content), encoding_errors="replace")
    df.columns = [c.strip().upper() for c in df.columns]
    out = pd.DataFrame({"old_symbol": df["OLD SYMBOL"].astype(str).str.strip(),
                        "new_symbol": df["NEW SYMBOL"].astype(str).str.strip(),
                        "change_date": pd.to_datetime(df["EFFECTIVE DATE"].astype(str).str.strip(), format="%d-%b-%Y",
                                                      errors="coerce").dt.date})
    return out.dropna(subset=["change_date"]).drop_duplicates()


def legacy_url(d: date) -> str:
    mon = d.strftime("%b").upper()
    return f"https://nsearchives.nseindia.com/content/historical/EQUITIES/{d:%Y}/{mon}/cm{d:%d}{mon}{d:%Y}bhav.csv.zip"


def udiff_url(d: date) -> str:
    return f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
