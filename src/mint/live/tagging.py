"""Deterministic ticker tagging and topic classification of news headlines.

Precision over recall: a wrong ticker on a headline is worse than a missing one. Rules:
  * Company names (securities master + instruments) are normalised (legal suffixes such as Ltd/Limited dropped) and
    matched as whole token sequences, longest match first, scanning left to right.
  * A shorter "short name" is also derived by stripping trailing generic corporate words (Industries, India,
    Corporation, Technologies, ...). Short names that are ambiguous between companies are dropped; short names made
    only of generic words ("General Insurance", "State Bank") are dropped.
  * Matched words must be capitalised in the text ("Indian Bank" tags INDIANB; "indian bank stocks" does not).
  * Single-word names are allowed only for the research universe (instruments) or when the word is the symbol
    itself (TITAN), never for generic words, and words that are ordinary English need a market-context word nearby
    ("Persistent shares rise" yes, "Persistent selling" no).
  * Exact NSE symbols are matched as all-caps tokens of 3+ characters, except a deny-list of common acronyms
    (BSE, IPO, GDP, ...), and never in an all-caps headline.
  * Aliases (brands, e.g. "Jio" -> RELIANCE) come from entities.attrs->'aliases' and follow the same caps rule.
    Precedence when companies claim the same key: official name > alias > derived short name; ties are dropped.
  * Derived short names that begin another company's official name ("Tata", "Adani") are group names: dropped.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[&'’][A-Za-z0-9]+)*|&")
STOPWORDS = {"of", "and", "the", "for", "in", "on", "at", "to", "a", "an"}
LEGAL_SUFFIXES = {"limited", "ltd", "pvt", "private", "plc", "inc", "incorporated", "llp", "co"}
# Trailing words stripped (repeatedly) to derive the short name.
TRAILING_GENERIC = {
    "india", "industries", "industry", "company", "corporation", "corp", "corpn", "enterprises", "enterprise",
    "technologies", "technology", "holdings", "holding", "ventures", "international", "intl", "global", "group",
    "solutions", "services", "systems", "products", "labs", "laboratories", "insurance", "infotech", "of",
    "and", "the", "energy", "works", "mills", "manufacturing", "exports", "overseas", "worldwide",
}
# Words that never form a company short name on their own (all-generic keys are dropped).
GENERIC = TRAILING_GENERIC | {
    "indian", "bank", "banks", "banking", "finance", "financial", "capital", "investments", "investment", "securities",
    "power", "energy", "steel", "steels", "metals", "metal", "gold", "silver", "oil", "gas", "petroleum", "chemicals",
    "chemical", "pharma", "pharmaceuticals", "life", "general", "state", "national", "central", "union", "new",
    "first", "united", "royal", "standard", "premier", "prime", "super", "supreme", "star", "sun", "jet", "future",
    "vision", "trust", "ideas", "delta", "alpha", "omega", "apex", "eastern", "western", "southern", "northern",
    "east", "west", "south", "north", "asian", "asia", "bharat", "hindustan", "infra", "infrastructure", "projects",
    "housing", "homes", "realty", "estates", "properties", "developers", "construction", "engineering", "engineers",
    "motors", "auto", "automobiles", "textiles", "textile", "cotton", "sugar", "sugars", "paper", "papers", "cement",
    "cements", "foods", "food", "agro", "fertilisers", "fertilizers", "electricals", "electric", "electronics",
    "cables", "wires", "pipes", "tubes", "plastics", "polymers", "glass", "media", "entertainment", "communications",
    "telecom", "networks", "software", "digital", "data", "logistics", "shipping", "ports", "airlines", "aviation",
    "hotels", "resorts", "hospitals", "healthcare", "health", "care", "life", "sciences", "biotech", "retail",
    "trading", "traders", "commercial", "consumer", "marketing", "exchange", "market", "markets", "stock", "money",
    "credit", "fincorp", "finserv", "leasing", "assurance", "home", "green", "clean", "solar", "wind", "renewable",
    "renewables", "water", "air", "land", "sea", "ocean", "river", "city", "metro", "rail", "railway", "road",
    "highway", "india's", "tech", "info", "one", "max", "mega", "micro", "smart", "modern", "classic", "best",
    "good", "great", "bright", "golden", "diamond", "pearl", "crystal", "rubber", "leather", "jewellers",
    "jewellery", "gems", "spinning", "fabrics", "garments", "apparel", "fashion", "brands", "brand", "beverages",
    "breweries", "distilleries", "spirits", "tea", "coffee", "dairy", "poultry", "seeds", "crop", "farm",
    "minerals", "mining", "coal", "aluminium", "copper", "zinc", "iron", "alloys", "castings", "forgings",
    "bearings", "gears", "valves", "pumps", "machines", "machinery", "tools", "equipment", "instruments",
    "devices", "components", "parts", "packaging", "printing", "publications", "education", "learning",
    "knowledge", "consultancy", "consultants", "management", "asset", "assets", "wealth", "fund", "funds",
    "advisors", "broking", "stockbroking", "pharmaceutical", "drugs", "remedies", "medicare", "diagnostics",
    "organics", "petrochemicals", "refineries", "lubricants", "gases", "explosives", "paints", "coatings", "dyes",
    "pigments", "ceramics", "tiles", "granites", "marbles", "woods", "timber", "plywood", "furniture",
    "appliances", "lighting", "lamps", "batteries", "transformers", "switchgear", "motor", "vehicles", "tyres",
    "tractors", "cars", "bikes", "cycles", "carbon", "graphite", "fibres", "fibers", "yarn", "silk", "wool",
    "jute", "linen", "denim", "hosiery", "socks", "shoes", "footwear", "bags", "luggage", "toys", "sports",
    "games", "gaming", "films", "studios", "music", "radio", "television", "broadcasting", "news", "times",
    "express", "herald", "today", "daily", "weekly", "online", "internet", "web", "net", "cloud", "cyber",
    "security", "defence", "aerospace", "space", "marine", "offshore", "dredging", "power's",
}
# All-caps tokens that are also NSE symbols but are usually generic acronyms in news text.
SYMBOL_DENY = {
    "BSE", "NSE", "MCX", "IPO", "CEO", "CFO", "COO", "MD", "GDP", "GST", "FII", "FIIS", "DII", "DIIS", "FPI", "FPIS", "ETF",
    "USD", "INR", "RBI", "SEBI", "CCI", "PSU", "PSUS", "FMCG", "MSCI", "NIFTY", "SENSEX", "EPS", "EBITDA", "PAT",
    "YOY", "QOQ", "AGM", "EGM", "NCLT", "NCLAT", "IT", "AI", "EV", "EVS", "US", "UK", "UAE", "EU", "IMF", "OPEC",
    "CPI", "WPI", "IIP", "PMI", "MPC", "REPO", "CRR", "SLR", "NPA", "NPAS", "GNPA", "NIM", "CASA", "NBFC", "NBFCS",
    "HFC", "AMC", "AMCS", "SIP", "SIPS", "NFO", "MF", "MFS", "ULIP", "OFS", "QIP", "FDI", "ECB", "NRI", "PLI",
    "MSME", "MSMES", "SME", "SMES", "ESG", "CSR", "LLP", "PVT", "LTD", "CAGR", "ROE", "ROCE", "PE", "PB", "TTM",
    "FY", "Q1", "Q2", "Q3", "Q4", "H1", "H2", "ATH", "LIVE", "NEW", "BIG", "TOP", "BUY", "SELL", "HOLD", "ADD",
    "TV", "OK", "WHO", "UN", "NASA", "ISRO", "DRDO", "NHAI", "EPFO", "UPI", "NPCI", "CBDT", "CBIC", "ED", "CBI",
    "SC", "HC", "GOI", "PM", "FM", "CM", "MP", "MLA", "BJP", "INC", "AAP", "OTT", "DTH", "5G", "4G", "LNG", "CNG",
    "LPG", "API", "APIS", "CDMO", "CRDMO", "CRO", "EMS", "OEM", "OEMS", "EPC", "PPP", "HAM", "TOT", "INVIT",
    "REIT", "REITS", "GIFT", "IFSC", "SEZ", "NCD", "NCDS", "CP", "CD", "DEMAT", "KYC", "AUM", "NAV", "VIX",
    "OI", "PCR", "FNO", "FO", "ATM", "OTM", "ITM", "IST", "GMT", "AM", "PM", "NOTE", "ALERT", "UPDATE",
    "STAR", "SUN", "GOLD", "JET", "IDEA", "MAX", "ONE", "HOME", "CARE", "LIFE", "BEST", "GOOD", "PLUS", "PRO",
    "ALL", "ANY", "ARE", "CAN", "FOR", "HAS", "NOT", "NOW", "OUT", "WAS", "WHY", "WIN", "YES", "KEY", "LOW",
    "HIGH", "RISE", "FALL", "DOWN", "UP", "MAN", "SAFE", "FAST", "EASY", "LAND", "SEA", "AIR", "OIL", "GAS",
}
# Single-word universe names that are ordinary English words: need a market-context word within 3 tokens.
CONTEXT_WORDS = {   # company-specific words only; price-move verbs ("rises") also follow "Dollar index" or "rain"
    "share", "shares", "stock", "stocks", "scrip", "ltd", "limited", "q1", "q2", "q3", "q4", "results", "result",
    "profit", "revenue", "earnings", "order", "orders", "ipo", "dividend", "target", "stake", "acquisition",
    "acquires", "acquire", "board", "buyback", "bonus", "listing", "mcap", "quarter", "quarterly", "ebitda",
    "guidance", "shareholders", "promoter", "promoters", "upgrade", "downgrade", "brokerage", "ceo", "md",
    "chairman", "fy26", "fy27", "fy28", "q2fy27", "q3fy27", "merger", "demerger",
}
# Single-word names that are also ordinary words or common first names: they need a market-context word within 3
# tokens. Curated 2026-11-01 from the real single-word keys that appear in a dictionary (proper nouns such as
# Reliance, Titan, Nestle, Bosch, Vedanta were judged unambiguous in market news and left out).
ENGLISH_WORD_NAMES = {
    "aaron", "amber", "astral", "bang", "brigade", "capillary", "choice", "container", "crest", "cupid", "dollar",
    "empower", "endurance", "ester", "eternal", "gabriel", "globe", "glottis", "goodyear", "idea", "incredible",
    "indus", "magnum", "mazda", "mercantile", "nile", "page", "persistent", "phoenix", "pine", "prakash", "rain",
    "rupa", "sab", "safari", "signpost", "sis", "skipper", "swan", "symphony", "take", "thacker", "til", "trident",
    "urban", "vesuvius", "vinny", "whirlpool", "yogi", "brooks", "focus", "linc", "wheels", "virat", "shanti",
    "priti", "anmol", "amal", "nava", "kriti", "kaya", "timex", "gillette", "eveready", "kross", "sandesh",
    "manorama", "unitech", "minda", "smartlink", "repro", "praveg", "precot",
}
# Non-listed institutions whose names contain a listed company's name ("Reserve Bank of India" contains "Bank of
# India"): matched first (longest match) and tag nothing.
BLOCKER_PHRASES = {
    "reserve bank of india", "reserve bank", "securities and exchange board of india", "national stock exchange",
    "bombay stock exchange", "export import bank of india", "small industries development bank of india",
    "national bank for agriculture and rural development", "asian development bank", "new development bank",
    "world bank", "state bank of pakistan", "bank of england", "bank of japan", "bank of america", "bank of china",
    "people's bank of china", "central board of direct taxes", "insolvency and bankruptcy board of india",
    "national housing bank", "india post payments bank", "competition commission of india",
}
# Aliases that collide with well-known non-NSE names (or are too vague) are ignored.
ALIAS_DENY = {"ubs", "abg", "vi", "jlr", "retail banking", "wholesale banking"}


def _norm_token(t: str) -> str:
    t = t.lower().replace("’", "'")
    if t == "&":
        return "and"
    if t.endswith("'s"):
        t = t[:-2]
    return t.rstrip("'")


def tokenize(text: str) -> list[tuple[str, str, int]]:
    """-> [(normalised, original, start_offset)]."""
    return [(_norm_token(m.group()), m.group(), m.start()) for m in _TOKEN_RE.finditer(text or "")]


def name_keys(name: str) -> tuple[str | None, list[str]]:
    """Company name -> (full key, short keys). Full key: normalised name without legal suffixes or a leading 'the'.
    Short keys: each successive strip of trailing generic words (only multi-word or single meaningful words)."""
    toks = [n for n, _, _ in tokenize(re.sub(r"[()\[\]]", " ", name))]
    while toks and toks[-1] in LEGAL_SUFFIXES:
        toks.pop()
    if toks and toks[0] == "the":
        toks = toks[1:]
    if not toks:
        return None, []
    full = " ".join(toks)
    shorts, cur = [], list(toks)
    while len(cur) > 1 and cur[-1] in TRAILING_GENERIC:
        cur.pop()
        if cur[-1] not in STOPWORDS:
            shorts.append(" ".join(cur))
    return full, shorts


LEVEL_FULL, LEVEL_ALIAS, LEVEL_SHORT = 0, 1, 2   # precedence when two companies claim the same key


@dataclass
class _Entry:
    symbol: str
    level: int          # LEVEL_FULL official name, LEVEL_ALIAS curated alias, LEVEL_SHORT derived short name
    single_ok: bool     # single-word key allowed for this company


@dataclass
class Tagger:
    """Build with Tagger.build(companies, aliases, universe, industries) or Tagger.from_main_db()."""

    index: dict[str, str | None] = field(default_factory=dict)   # key -> symbol (None = blocker phrase)
    symbols: set[str] = field(default_factory=set)
    industries: dict[str, str] = field(default_factory=dict)
    max_len: int = 1

    @classmethod
    def build(cls, companies: list[tuple[str, str]], aliases: dict[str, list[str]] | None = None,
              universe: set[str] | None = None, industries: dict[str, str] | None = None) -> "Tagger":
        """companies: [(symbol, name)] (duplicates per symbol fine); aliases: symbol -> [alias];
        universe: symbols allowed single-word short names (the research universe)."""
        universe = universe or set()
        cand: dict[str, list[_Entry]] = defaultdict(list)
        fulls: dict[str, set[str]] = defaultdict(set)   # official full key -> symbols

        def add(key: str | None, sym: str, level: int) -> None:
            if not key:
                return
            words = key.split()
            if len(words) == 1:
                w = words[0]
                if w in GENERIC or w in STOPWORDS or len(w) < 3 or w.isdigit() or w.upper() in SYMBOL_DENY:
                    return
                if level != LEVEL_ALIAS:   # curated aliases ("Jio") skip the universe and length rules
                    if not (sym in universe or w == sym.lower()):
                        return
                    if len(w) <= 3 and w != sym.lower():
                        return   # short single words only when they are the symbol (ABB, ITC, ACC)
            elif len(words) <= 2 and level != LEVEL_FULL and all(x in GENERIC or x in STOPWORDS for x in words):
                return       # "general insurance", "state bank": generic phrases, not names
            cand[key].append(_Entry(sym, level, True))

        syms: set[str] = set()
        shorts_by_sym: list[tuple[str, str]] = []
        for sym, name in companies:
            if not sym or not name:
                continue
            syms.add(sym)
            full, shorts = name_keys(name)
            if full:
                fulls[full].add(sym)
                add(full, sym, LEVEL_FULL)
            shorts_by_sym += [(s, sym) for s in shorts]
        # A derived short name that begins another company's official name is a group name ("Tata", "Adani",
        # "Godrej"), not this company: drop it.
        prefixes: dict[str, set[str]] = defaultdict(set)
        for full, owners in fulls.items():
            toks = full.split()
            for k in range(1, len(toks)):
                prefixes[" ".join(toks[:k])] |= owners
        for s, sym in shorts_by_sym:
            if not (prefixes.get(s, set()) - {sym}):
                add(s, sym, LEVEL_SHORT)
        for sym, al in (aliases or {}).items():
            for a in al or []:
                if not isinstance(a, str) or len(a.strip()) < 2 or re.search(r"[()/:;,]", a):
                    continue
                full, _ = name_keys(a)
                if not full or full in ALIAS_DENY or len(full.split()) > 5 or full.split()[-1] == "group":
                    continue
                if all(x in GENERIC or x in STOPWORDS for x in full.split()):
                    continue
                add(full, sym, LEVEL_ALIAS)
        index: dict[str, str | None] = {_k: None for _k in (" ".join(t[0] for t in tokenize(b)) for b in BLOCKER_PHRASES)}
        for key, entries in cand.items():
            if key in index:
                continue
            best = min(e.level for e in entries)
            owners = {e.symbol for e in entries if e.level == best}
            if len(owners) == 1:
                index[key] = owners.pop()
        return cls(index=index, symbols=syms, industries=dict(industries or {}),
                   max_len=max((len(k.split()) for k in index), default=1))

    @classmethod
    def from_main_db(cls, path: Path | None = None) -> "Tagger":
        """Names from `securities` (whole market) + `instruments` (universe, industries) + entity aliases. Read-only,
        short connection; missing tables are skipped."""
        from mint.storage.db import connect
        companies: list[tuple[str, str]] = []
        universe: set[str] = set()
        industries: dict[str, str] = {}
        aliases: dict[str, list[str]] = defaultdict(list)
        with connect(read_only=True, path=path) as con:
            tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
            if "securities" in tables:
                companies += con.execute("SELECT symbol, name FROM securities").fetchall()
            if "instruments" in tables:
                for sym, name, ind in con.execute("SELECT symbol, name, industry FROM instruments "
                                                  "WHERE exchange = 'NSE'").fetchall():
                    companies.append((sym, name))
                    universe.add(sym)
                    if ind:
                        industries[sym] = ind
            if "entities" in tables:
                for eid, attrs in con.execute("SELECT entity_id, attrs FROM entities WHERE entity_type = 'company' "
                                              "AND attrs IS NOT NULL").fetchall():
                    try:
                        a = json.loads(attrs) if isinstance(attrs, str) else (attrs or {})
                    except (TypeError, ValueError):
                        continue
                    sym = a.get("symbol") or (eid.split(":", 1)[1] if eid.startswith("NSE:") else None)
                    if sym and isinstance(a.get("aliases"), list):
                        aliases[sym] += [x for x in a["aliases"] if isinstance(x, str)]
        return cls.build(companies, aliases, universe, industries)

    # ------------------------------------------------------------ matching
    def tag(self, *texts: str | None) -> list[str]:
        """Symbols mentioned in the texts, in order of first appearance."""
        found: list[str] = []
        for text in texts:
            if not text:
                continue
            for s in self._tag_one(text):
                if s not in found:
                    found.append(s)
        return found

    def _tag_one(self, text: str) -> list[str]:
        toks = tokenize(text)
        letters = [c for c in text if c.isalpha()]
        shouting = bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.6
        out: list[str] = []
        i, n = 0, len(toks)
        while i < n:
            hit = None
            for L in range(min(self.max_len, n - i), 0, -1):
                key = " ".join(t[0] for t in toks[i:i + L])
                if key not in self.index:
                    continue
                sym = self.index[key]
                if sym is None:          # blocker phrase: consume it, tag nothing
                    hit = (None, L)
                    break
                if self._caps_ok(toks[i:i + L]) and self._context_ok(key, toks, i, L):
                    hit = (sym, L)
                    break
            if hit:
                if hit[0]:
                    out.append(hit[0])
                i += hit[1]
                continue
            norm, orig, _ = toks[i]
            if (not shouting and len(orig) >= 3 and orig.isupper() and orig in self.symbols
                    and orig not in SYMBOL_DENY):
                out.append(orig)
            i += 1
        return out

    @staticmethod
    def _caps_ok(span: list[tuple[str, str, int]]) -> bool:
        # capitalised, a digit, or camel-case brands (eMudhra, iPhone)
        return all(norm in STOPWORDS or orig[0].isupper() or orig[0].isdigit() or any(c.isupper() for c in orig[1:])
                   for norm, orig, _ in span)

    @staticmethod
    def _context_ok(key: str, toks: list, i: int, L: int) -> bool:
        if L > 1 or key not in ENGLISH_WORD_NAMES:
            return True
        window = [t[0] for t in toks[max(0, i - 3):i]] + [t[0] for t in toks[i + L:i + L + 3]]
        return any(w in CONTEXT_WORDS for w in window)


# ---------------------------------------------------------------- topic classification for news headlines
# Narrower than the filing classifier: news prose uses words like "contract" or "split" loosely.
_NEWS_RULES: list[tuple[str, str, str]] = [
    ("financial_results", "high",
     r"\b[qh][1-4]\s?(fy\s?\d{2})?\b.{0,50}\b(results?|earnings|net profit|profit|net loss|loss|pat|revenue|"
     r"ebitda|numbers)\b|\b(net profit|net loss|profit|revenue|pat)\b.{0,50}\b[qh][1-4]\b|quarterly results|"
     r"net profit (rises|jumps|falls|declines|up|down)|\bearnings (beat|miss)"),
    ("order_win", "high",
     r"\b(bags|wins|secures|receives|bagged|won|secured|received|grabs|lands)\b[^.]{0,40}\b(order|orders|contract|"
     r"contracts|deal)\b|letter of award|order worth|order inflow"),
    ("acquisition_or_merger", "high",
     r"\bacquisition\b|\bacquires?\b|\bacquired\b|\bmerger\b|\bdemerger\b|amalgamation|\bbuys? .{0,30}stake|"
     r"stake (sale|buy)|\btakeover\b|open offer"),
    ("capital_raise", "high",
     r"\bqip\b|qualified institutions? placement|rights issue|preferential (issue|allotment)|"
     r"\b(raises?|raising|to raise)\b[^.]{0,30}(crore|cr|funds|capital|billion|million)|block deal"),
    ("credit_rating", "medium", r"\b(crisil|icra|care ratings|india ratings|moody'?s|s&p|fitch)\b.{0,40}"
                                r"\b(upgrade|downgrade|rating|outlook)|credit rating"),
    ("corporate_action", "medium", r"\bdividend\b|bonus (issue|shares)|stock split|\bbuy-?back\b|record date"),
    ("management_change", "medium",
     r"\b(appoints?|appointed|names?|named)\b.{0,40}\b(ceo|cfo|md|chairman|chief|director|president)\b|"
     r"\b(resigns?|resigned|steps down|quits)\b"),
    ("regulatory_or_legal", "medium",
     r"\bsebi (order|bans?|penalty|notice|probe)|\bpenalty\b|show[- ]cause|tax demand|\bcci\b|\bnclt\b|"
     r"\bprobe\b|\braids?\b|insolvency|\bcourt\b|\bfined?\b"),
    ("ipo", "medium", r"\bipo\b|listing (day|gains)|\bgmp\b|grey market premium"),
    ("broker_view", "low", r"\btarget price\b|\b(buy|sell|hold|accumulate|reduce),? (says|rating|call)|"
                           r"\b(upgrades?|downgrades?)\b.{0,30}\bto (buy|sell|hold|neutral|overweight|underweight)"),
]


def classify_news(title: str, summary: str | None = None) -> tuple[str | None, str | None]:
    """(category, materiality) for a headline, or (None, None) when no rule applies. Title is weighted first: a rule
    matching the title wins over one matching only the summary."""
    for text in (title or "", f"{title or ''} {summary or ''}"):
        low = text.lower()
        for cat, mat, pat in _NEWS_RULES:
            if re.search(pat, low):
                return cat, mat
    return None, None


def enrich(item: dict, tagger: Tagger | None) -> dict:
    """Tag a NewsItem in place: symbols (merged), category/materiality when not set, industry when unambiguous."""
    if tagger is not None and item.get("kind") == "news":
        syms = list(item.get("symbols") or [])
        for s in tagger.tag(item.get("title"), item.get("summary")):
            if s not in syms:
                syms.append(s)
        item["symbols"] = syms
    if item.get("kind") == "news":
        cat, mat = classify_news(item.get("title") or "", item.get("summary"))
        if not item.get("category"):
            item["category"] = cat or "general"
            item["materiality"] = mat if (mat and item.get("symbols")) else ("medium" if mat else "low")
        elif not item.get("materiality"):
            item["materiality"] = mat or "medium"
    if tagger is not None and not item.get("industry"):
        inds = {tagger.industries.get(s) for s in item.get("symbols") or []} - {None}
        if len(inds) == 1:
            item["industry"] = inds.pop()
    return item
