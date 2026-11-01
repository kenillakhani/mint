"""Deterministic entity resolution and edge canonicalisation for the company ecosystem graph (ADR 0009).

The AI (`company_graph` task) names counterparties in free text and may claim an NSE symbol. Nothing it says is
trusted as an identifier:

  1. A claimed symbol is accepted only if it exists in the security master (`securities` table when present,
     else `instruments` + recent full-market bhavcopy symbols), after applying NSE symbol changes. If the claimed
     name exactly matches a *different* listed company, the name wins.
  2. Otherwise the normalised name (case, punctuation, Ltd/Limited/Pvt/Private/Corporation/Co/The/& removed) is
     matched exactly against master names, then existing graph organisations / business units, then known aliases. Ambiguous
     matches are not guessed.
  3. Unmatched counterparties become `org:<slug>` entities typed by the AI's claimed kind; a failed symbol claim
     is kept in attrs as `claimed_symbol`.

Canonical orientation: every edge is stored once, src -> dst in the direction goods / services / capital flow
(supplier -> customer, lender -> borrower, investor -> investee); symmetric relations (competes_with, substitutes,
partners_with) are stored with the two ids sorted so A<->B from two different builds dedupes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from mint.graph.store import Evidence, Relationship, slug

_STOP = {"ltd", "limited", "pvt", "private", "corporation", "corp", "co", "company", "the", "and", "inc", "plc", "llp"}

IMPORTANCE = {"core": 0.9, "significant": 0.6, "minor": 0.3}
CONFIDENCE = {"high": 0.8, "medium": 0.6, "low": 0.35}
UNIT_EDGE_CONFIDENCE, UNIT_EDGE_IMPORTANCE = 0.8, 0.9

# relation (what the counterparty is to the focus) -> (rel_type, orientation)
#   "cp_to_unit": counterparty -> unit;  "unit_to_cp": unit -> counterparty;  "sorted": symmetric, ids sorted
CANONICAL = {
    "supplier": ("supplies", "cp_to_unit"),
    "technology_provider": ("provides_technology", "cp_to_unit"),
    "logistics": ("provides_logistics", "cp_to_unit"),
    "contractor": ("builds_for", "cp_to_unit"),
    "lessor": ("leases_to", "cp_to_unit"),
    "lender": ("lends_to", "cp_to_unit"),
    "distributor": ("distributes_for", "cp_to_unit"),
    "customer": ("supplies", "unit_to_cp"),
    "competitor": ("competes_with", "sorted"),
    "substitute": ("substitutes", "sorted"),
    "partner": ("partners_with", "sorted"),
    "jv_partner": ("partners_with", "sorted"),
    "investor": ("invests_in", "cp_to_unit"),
    "investee": ("invests_in", "unit_to_cp"),
}
SYMMETRIC_REL_TYPES = {"competes_with", "substitutes", "partners_with"}

KIND_TO_TYPE = {"private": "private_company", "foreign": "foreign_company", "government": "government",
                "psu_unlisted": "government", "listed": "private_company"}  # 'listed' only when unresolved


def normalize_name(name: str | None) -> str:
    text = (name or "").lower().replace("&", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(t for t in text.split() if t not in _STOP)


def name_keys(name: str | None) -> list[str]:
    """Match keys: the normalised name, then the same without parenthesised parts ("GAIL (India) Ltd." -> "gail")."""
    keys = [normalize_name(name), normalize_name(re.sub(r"\([^)]*\)", " ", name or ""))]
    return [k for k in dict.fromkeys(keys) if k]


def is_composite(name: str) -> bool:
    """'A / B' style counterparties name several organisations; an edge to them would be meaningless."""
    return "/" in re.sub(r"\([^)]*\)", "", name or "")


def org_id(name: str) -> str:
    return f"org:{slug(normalize_name(name) or name)}"


def unit_org_id(name: str, parent_id: str, parent_name: str) -> str:
    """Business units are namespaced by parent unless the unit name already starts with the parent's first word,
    so generic division names ("Retail Banking", "Home Services") of different companies never collide."""
    norm = normalize_name(name)
    parent_sym = parent_id.split(":", 1)[-1].lower()
    first = norm.split()[0] if norm else ""
    parent_first = (normalize_name(parent_name).split() or [""])[0]
    if first and first in (parent_first, parent_sym):
        return org_id(name)
    return f"org:{slug(parent_sym + ' ' + (norm or name))}"


def clean_symbol(sym: str | None) -> str | None:
    if not sym:
        return None
    s = sym.strip().upper()
    for prefix in ("NSE:", "NSE "):
        if s.startswith(prefix):
            s = s[len(prefix):]
    if s.endswith(".NS"):
        s = s[:-3]
    s = s.strip()
    return s or None


@dataclass
class SecurityMaster:
    """Listed-symbol universe with names (where known), aliases and existing graph organisations."""

    names: dict[str, str] = field(default_factory=dict)          # symbol -> master name ('' when only the symbol is known)
    renamed: dict[str, str] = field(default_factory=dict)        # old symbol -> current symbol
    aliases: dict[str, set[str]] = field(default_factory=dict)   # normalised alias -> symbols
    orgs: dict[str, str] = field(default_factory=dict)           # normalised name -> existing org/unit entity id
    org_parent: dict[str, str] = field(default_factory=dict)     # business-unit entity id -> parent entity id
    name_source: str = "instruments"
    _by_name: dict[str, set[str]] = field(default_factory=dict, init=False)

    def __post_init__(self):
        self.reindex()

    def reindex(self) -> None:
        self._by_name = {}
        for sym, name in self.names.items():
            for key in name_keys(name):
                self._by_name.setdefault(key, set()).add(sym)

    def current(self, sym: str | None) -> str | None:
        s = clean_symbol(sym)
        seen = set()
        while s in self.renamed and s not in seen:  # follow chains of renames
            seen.add(s)
            s = self.renamed[s]
        return s

    def is_listed(self, sym: str | None) -> bool:
        return sym is not None and sym in self.names

    def by_name(self, name: str) -> str | None:
        for key in name_keys(name):
            hits = self._by_name.get(key, set())
            if hits:
                return next(iter(hits)) if len(hits) == 1 else None
        return None

    def by_alias(self, name: str) -> str | None:
        for key in name_keys(name):
            hits = self.aliases.get(key, set())
            if hits:
                return next(iter(hits)) if len(hits) == 1 else None
        return None

    def org(self, name: str) -> str | None:
        return next((self.orgs[k] for k in name_keys(name) if k in self.orgs), None)

    def add_org(self, name: str, entity_id: str, parent: str | None = None) -> None:
        for key in name_keys(name):
            self.orgs.setdefault(key, entity_id)
        if parent:
            self.org_parent[entity_id] = parent

    def add_aliases(self, symbol: str, aliases: list[str]) -> None:
        for a in aliases:
            key = normalize_name(a)
            if key:
                self.aliases.setdefault(key, set()).add(symbol)

    @classmethod
    def from_db(cls, con, eod_sessions: int = 15) -> "SecurityMaster":
        names: dict[str, str] = {}
        tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        source = "instruments"
        if "securities" in tables:
            cols = [r[0] for r in con.execute("SELECT column_name FROM information_schema.columns "
                                              "WHERE table_name = 'securities'").fetchall()]
            name_col = next((c for c in ("name", "company_name", "name_of_company") if c in cols), None)
            if "symbol" in cols and name_col:
                for sym, name in con.execute(f"SELECT symbol, {name_col} FROM securities").fetchall():
                    if sym:
                        names[sym.upper()] = name or ""
                source = "securities"
        for sym, name in con.execute("SELECT symbol, name FROM instruments").fetchall():
            names.setdefault(sym.upper(), name or "")
            if not names[sym.upper()]:
                names[sym.upper()] = name or ""
        if "market_eod" in tables:
            for (sym,) in con.execute(
                    "SELECT DISTINCT symbol FROM market_eod WHERE date IN "
                    f"(SELECT DISTINCT date FROM market_eod ORDER BY date DESC LIMIT {int(eod_sessions)})").fetchall():
                names.setdefault(sym.upper(), "")
        renamed = {}
        if "symbol_changes" in tables:
            for old, new in con.execute("SELECT old_symbol, new_symbol FROM symbol_changes "
                                        "ORDER BY change_date").fetchall():
                if old.upper() != new.upper():
                    renamed[old.upper()] = new.upper()
        m = cls(names=names, renamed=renamed, name_source=source)
        for eid, etype, name, attrs in con.execute("SELECT entity_id, entity_type, name, attrs FROM entities").fetchall():
            a = json.loads(attrs) if attrs else {}
            if eid.startswith("NSE:"):
                sym = eid[4:]
                if sym not in m.names:
                    m.names[sym] = ""
                m.add_aliases(sym, list(a.get("aliases") or []))
            elif eid.startswith("org:"):
                m.add_org(name, eid, a.get("parent") if etype == "business_unit" else None)
        m.reindex()
        return m


@dataclass
class Resolution:
    entity_id: str
    entity_type: str
    name: str
    listed: bool
    symbol: str | None
    method: str            # symbol | symbol_renamed | name | alias | existing_org | unmatched
    claimed_symbol: str | None = None


def _compatible(a: str, b: str) -> bool:
    ta, tb = set(normalize_name(a).split()), set(normalize_name(b).split())
    return bool(ta & tb)


def resolve_counterparty(master: SecurityMaster, name: str, symbol: str | None, kind: str) -> Resolution:
    claimed = clean_symbol(symbol)
    cur = master.current(claimed)
    by_name = master.by_name(name)
    if cur and master.is_listed(cur):
        master_name = master.names.get(cur) or ""
        if by_name and by_name != cur and not _compatible(name, master_name):
            return Resolution(f"NSE:{by_name}", "company", master.names[by_name], True, by_name, "name", claimed)
        method = "symbol" if cur == claimed else "symbol_renamed"
        return Resolution(f"NSE:{cur}", "company", master_name or name, True, cur, method,
                          None if method == "symbol" else claimed)
    bad_claim = claimed  # claimed symbol is absent from the master (or none given)
    if by_name:
        return Resolution(f"NSE:{by_name}", "company", master.names[by_name], True, by_name, "name", bad_claim)
    existing = master.org(name)  # a known business unit beats its parent's alias list
    if existing:
        return Resolution(existing, "", name, False, None, "existing_org", bad_claim)
    by_alias = master.by_alias(name)
    if by_alias:
        return Resolution(f"NSE:{by_alias}", "company", master.names.get(by_alias) or by_alias, True, by_alias, "alias",
                          bad_claim)
    return Resolution(org_id(name), KIND_TO_TYPE.get(kind, "private_company"), name, False, None, "unmatched", bad_claim)


@dataclass
class EntityWrite:
    entity_id: str
    entity_type: str
    name: str
    attrs: dict
    mode: str  # "upsert" (business units: type wins) | "ensure" (create only if absent)


@dataclass
class GraphPlan:
    focus_id: str
    created_by: str
    entities: list[EntityWrite]
    relationships: list[Relationship]
    aliases: list[str]
    stats: dict


def clean_aliases(raw: list[str], master: SecurityMaster, focus_sym: str | None,
                  listed_unit_names: list[str]) -> tuple[list[str], list[str]]:
    """Aliases feed the news tagger, so drop any that would tag another company: names of other listed companies
    (incl. separately listed units), parenthesised / slash-joined commentary, and 1-character tokens."""
    listed_units = {k for n in listed_unit_names for k in name_keys(n)}
    keep, dropped = [], []
    for a in dict.fromkeys(x.strip() for x in raw if x and x.strip()):
        other = master.by_name(a)
        if ("(" in a or "/" in a or len(normalize_name(a).replace(" ", "")) < 2
                or (other is not None and other != focus_sym) or set(name_keys(a)) & listed_units):
            dropped.append(a)
        else:
            keep.append(a)
    return keep, dropped


def _canonical(relation: str, unit_id: str, cp_id: str) -> tuple[str, str, str]:
    rel_type, orient = CANONICAL[relation]
    if orient == "cp_to_unit":
        return cp_id, unit_id, rel_type
    if orient == "unit_to_cp":
        return unit_id, cp_id, rel_type
    a, b = sorted((unit_id, cp_id))
    return a, b, rel_type


def plan_company_graph(focus_id: str, focus_name: str, out: dict, master: SecurityMaster, created_by: str,
                       now: datetime | None = None) -> GraphPlan:
    """Pure: turn one validated `company_graph` output into entity writes + canonical hypothesis edges."""
    now = now or datetime.now(timezone.utc)
    ref = f"focus:{focus_id}"
    focus_sym = focus_id[4:] if focus_id.startswith("NSE:") else None
    ents: list[EntityWrite] = []
    rels: dict[str, Relationship] = {}
    warnings: list[str] = []

    def ev(summary: str, conf: float, imp: float | None) -> Evidence:
        return Evidence(source=created_by, ref=ref, summary=summary, retrieved_at=now, confidence=conf, importance=imp)

    def add(rel: Relationship) -> None:
        cur = rels.get(rel.rel_id)
        if cur is None:
            rels[rel.rel_id] = rel
            return
        # duplicate within one output: keep the strongest assessment, first rationale
        cur.confidence = max(cur.confidence, rel.confidence)
        cur.importance = max(cur.importance or 0, rel.importance or 0)
        cur.evidence[0].confidence, cur.evidence[0].importance = cur.confidence, cur.importance
        if cur.impact_direction != rel.impact_direction:
            cur.impact_direction = "mixed"

    # ---- units (depth 0 for the UI): business_unit org entities or listed subsidiaries, edge unit -> parent
    unit_ids: dict[str, str] = {normalize_name(focus_name): focus_id}
    if focus_sym:
        unit_ids[normalize_name(focus_sym)] = focus_id
    own_ids = {focus_id}
    listed_unit_names: list[str] = []
    for u in out.get("units", []):
        sym = master.current(u.get("nse_symbol"))
        if not (sym and master.is_listed(sym)):
            sym = master.by_name(u["name"])  # a listed company named as a unit without (or with a wrong) symbol
        if sym and sym != focus_sym:
            uid = f"NSE:{sym}"
            ents.append(EntityWrite(uid, "company", master.names.get(sym) or u["name"], {"symbol": sym}, "ensure"))
            listed_unit_names.append(u["name"])
        elif sym == focus_sym and focus_sym is not None:
            continue  # the focus itself
        else:
            existing = master.org(u["name"])
            # reuse an org another build created for this name (e.g. a rival's run named it first), unless it is
            # already a unit of a different parent (generic division names)
            if existing and master.org_parent.get(existing, focus_id) == focus_id:
                uid = existing
            else:
                uid = unit_org_id(u["name"], focus_id, focus_name)
            if uid in own_ids:
                continue
            attrs = {"parent": focus_id, "unit_kind": u["kind"], "description": u["description"], "origin": created_by}
            if u.get("nse_symbol"):
                attrs["claimed_symbol"] = clean_symbol(u["nse_symbol"])
            ents.append(EntityWrite(uid, "business_unit", u["name"], attrs, "upsert"))
            master.add_org(u["name"], uid, focus_id)
        for key in name_keys(u["name"]):
            unit_ids.setdefault(key, uid)
        own_ids.add(uid)
        add(Relationship(src_id=uid, dst_id=focus_id, rel_type="subsidiary_of", impact_direction="positive",
                         status="hypothesis", confidence=UNIT_EDGE_CONFIDENCE, importance=UNIT_EDGE_IMPORTANCE,
                         segment=u["kind"], evidence=[ev(u["description"], UNIT_EDGE_CONFIDENCE, UNIT_EDGE_IMPORTANCE)],
                         created_by=created_by))
    kept_aliases, dropped = clean_aliases(out.get("aliases", []), master, focus_sym, listed_unit_names)
    for a in kept_aliases:  # only cleaned aliases mean "self" (a listed sister company in the raw list must not)
        for key in name_keys(a):
            unit_ids.setdefault(key, focus_id)

    # ---- links
    listed_claimed = listed_matched = 0
    methods: dict[str, int] = {}
    unresolved: list[str] = []
    skipped: list[str] = []
    for link in out.get("links", []):
        uid = next((unit_ids[k] for k in name_keys(link["unit"]) if k in unit_ids), None)
        if uid is None:
            uid = focus_id
            warnings.append(f"unit '{link['unit']}' not among declared units; attached to focus")
        if is_composite(link["counterparty"]):
            skipped.append(f"{link['counterparty']}: composite counterparty")
            continue
        r = resolve_counterparty(master, link["counterparty"], link.get("counterparty_symbol"),
                                 link["counterparty_kind"])
        if r.entity_id in own_ids or any(k in unit_ids for k in name_keys(link["counterparty"])):
            skipped.append(f"{link['counterparty']}: is the focus or one of its units")
            continue
        claims_listed = link["counterparty_kind"] == "listed" or bool(clean_symbol(link.get("counterparty_symbol")))
        if claims_listed:
            listed_claimed += 1
            listed_matched += r.listed
            if not r.listed:
                unresolved.append(f"{link['counterparty']} ({clean_symbol(link.get('counterparty_symbol')) or '-'})")
        methods[r.method] = methods.get(r.method, 0) + 1
        if r.method != "existing_org":
            attrs = {"symbol": r.symbol} if r.listed else {"origin": created_by, "claimed_kind": link["counterparty_kind"]}
            if r.listed and not master.names.get(r.symbol or ""):
                attrs["name_source"] = "ai_claimed (symbol verified against bhavcopy; name not in master)"
            if r.claimed_symbol and not r.listed:
                attrs["claimed_symbol"] = r.claimed_symbol
            ents.append(EntityWrite(r.entity_id, r.entity_type, r.name, attrs, "ensure"))
            if not r.listed:
                master.add_org(link["counterparty"], r.entity_id)
        src, dst, rel_type = _canonical(link["relation"], uid, r.entity_id)
        conf, imp = CONFIDENCE[link["confidence"]], IMPORTANCE[link["importance"]]
        add(Relationship(src_id=src, dst_id=dst, rel_type=rel_type, impact_direction=link["sign"], status="hypothesis",
                         confidence=conf, importance=imp, segment=link["what"][:120],
                         evidence=[ev(link["rationale"], conf, imp)], created_by=created_by))

    aliases, dropped_units = clean_aliases([*kept_aliases, *(u["name"] for u in out.get("units", [])
                                                             if u["name"] not in listed_unit_names)],
                                           master, focus_sym, listed_unit_names)
    dropped += dropped_units
    n_links = len(out.get("links", []))
    stats = {"links": n_links, "edges": sum(1 for r in rels.values() if r.rel_type != "subsidiary_of"),
             "units": len(out.get("units", [])), "listed_claimed": listed_claimed, "listed_matched": listed_matched,
             "resolution_methods": methods, "unresolved_listed": unresolved, "skipped": skipped,
             "aliases_dropped": dropped, "warnings": warnings, "data_gaps": out.get("data_gaps", [])}
    return GraphPlan(focus_id, created_by, ents, list(rels.values()), aliases, stats)
