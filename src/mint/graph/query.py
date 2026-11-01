"""Read-side graph queries for the UI (pure functions over a DuckDB connection; JSON-ready output).

Shapes (stable contract for web routes):
  Node: {id, label, type, symbol, industry, listed, depth, degree}
  Edge: {id, source, target, rel_type, label, sign, strength, confidence, status, created_by, rationale,
         corroboration}
Edges are stored canonically (graph/resolve.py): supplier -> customer, lender -> borrower, investor -> investee;
symmetric relations with sorted ids. `sign` is the stored impact_direction: whether a business up-move on one side
helps (positive) or hurts (negative) the other. Every company-graph edge is an AI hypothesis, never a fact.
"""

from __future__ import annotations

import json
from collections import defaultdict

NODE_TYPES = {"company", "business_unit", "private_company", "foreign_company", "government", "industry", "segment",
              "event"}
DIRECTIONAL_REL_TYPES = {"affects"}       # propagate src -> dst only; everything else propagates both ways
UNIT_REL = "subsidiary_of"
INDUSTRY_REL = "industry_member"
_SIGN = {"positive": "positive", "negative": "negative", "mixed": "mixed"}
_SIGN_NUM = {"positive": 1, "negative": -1}
_READABLE = {"supplies": "supplies", "provides_technology": "technology provider", "provides_logistics": "logistics",
             "builds_for": "contractor", "leases_to": "lessor", "lends_to": "lender", "distributes_for": "distributor",
             "competes_with": "competitor", "substitutes": "substitute", "partners_with": "partner",
             "invests_in": "investor", "subsidiary_of": "unit of", "industry_member": "industry member",
             "affects": "affects"}


def _num(v, default=None):
    if v is None:
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if f != f else f


def _load(con) -> tuple[dict[str, dict], list[dict]]:
    ents = {}
    for eid, etype, name, attrs in con.execute("SELECT entity_id, entity_type, name, attrs FROM entities").fetchall():
        ents[eid] = {"type": etype, "name": name, "attrs": json.loads(attrs) if attrs else {}}
    cols = ["rel_id", "src_id", "dst_id", "rel_type", "impact_direction", "status", "confidence", "importance",
            "segment", "evidence", "created_by"]
    rels = [dict(zip(cols, r)) for r in con.execute(f"SELECT {', '.join(cols)} FROM relationships ORDER BY rel_id")
            .fetchall()]
    for r in rels:
        r["confidence"] = _num(r["confidence"], 0.5)
        r["importance"] = _num(r["importance"])
        r["evidence"] = json.loads(r["evidence"]) if r["evidence"] else []
    return ents, rels


def _industries(con) -> dict[str, str]:
    return {i: ind for i, ind in con.execute("SELECT instrument_id, industry FROM instruments").fetchall()}


def _strength(r: dict) -> float:
    return r["importance"] if r["importance"] is not None else 0.5


def _edge(r: dict) -> dict:
    focus_refs = {e.get("ref") for e in r["evidence"] if str(e.get("ref") or "").startswith("focus:")}
    return {"id": r["rel_id"], "source": r["src_id"], "target": r["dst_id"], "rel_type": r["rel_type"],
            "label": r["segment"] or _READABLE.get(r["rel_type"], r["rel_type"].replace("_", " ")),
            "sign": _SIGN.get(r["impact_direction"] or "", "unknown"), "strength": round(_strength(r), 4),
            "confidence": round(r["confidence"], 4), "status": r["status"], "created_by": r["created_by"],
            "rationale": next((e.get("summary") for e in r["evidence"] if e.get("summary")), None),
            "corroboration": len(focus_refs) if focus_refs else len(r["evidence"])}


def _node(eid: str, ents: dict, industries: dict, depth: int, degree: dict) -> dict:
    e = ents.get(eid, {"type": "unknown", "name": eid, "attrs": {}})
    listed = eid.startswith("NSE:")
    symbol = e["attrs"].get("symbol") or (eid[4:] if listed else None)
    etype = e["type"] if e["type"] in NODE_TYPES else ("company" if listed else "private_company")
    return {"id": eid, "label": e["name"], "type": etype, "symbol": symbol,
            "industry": industries.get(eid) or e["attrs"].get("industry"), "listed": listed, "depth": depth,
            "degree": degree.get(eid, 0)}


def _units_of(entity_id: str, rels: list[dict]) -> list[str]:
    """Business units of a company (recursively through subsidiary_of), deterministic order."""
    out, frontier = [], [entity_id]
    while frontier:
        nxt = sorted({r["src_id"] for r in rels if r["rel_type"] == UNIT_REL and r["dst_id"] in frontier} - set(out)
                     - {entity_id})
        out += nxt
        frontier = nxt
    return out


def neighborhood(con, entity_id: str, depth: int = 1, rel_types: list[str] | None = None,
                 include_industry: bool = False, min_confidence: float = 0.0, limit: int = 250) -> dict:
    ents, rels = _load(con)
    industries = _industries(con)
    degree: dict[str, int] = defaultdict(int)
    for r in rels:
        degree[r["src_id"]] += 1
        degree[r["dst_id"]] += 1
    wanted = set(rel_types) if rel_types else None

    def allowed(r: dict) -> bool:
        if r["rel_type"] == INDUSTRY_REL and not include_industry:
            return False
        if r["rel_type"] == UNIT_REL:
            return True
        if wanted is not None and r["rel_type"] not in wanted:
            return False
        return r["confidence"] >= min_confidence

    usable = [r for r in rels if allowed(r)]
    adj: dict[str, list[dict]] = defaultdict(list)
    for r in usable:
        adj[r["src_id"]].append(r)
        adj[r["dst_id"]].append(r)

    level0 = [entity_id] + _units_of(entity_id, rels)
    score = {n: (float("inf"), 0) for n in level0}       # node -> (best path score, depth)
    frontier = {n: 1.0 for n in level0}
    for d in range(1, max(0, depth) + 1):
        nxt: dict[str, float] = {}
        for n, s in frontier.items():
            for r in adj.get(n, []):
                other = r["dst_id"] if r["src_id"] == n else r["src_id"]
                if other in score and score[other][1] < d:
                    continue
                cand = s * _strength(r) * r["confidence"]
                if cand > nxt.get(other, -1.0):
                    nxt[other] = cand
        for n, s in nxt.items():
            if n not in score or s > score[n][0]:
                score[n] = (s, d)
        frontier = nxt
    rest = sorted((n for n in score if n not in level0), key=lambda n: (score[n][1], -score[n][0], n))
    keep = level0 + rest[:max(0, limit - len(level0))]
    keep_set = set(keep)
    nodes = [_node(n, ents, industries, 0 if n in level0 else score[n][1], degree) for n in keep]
    edges = [_edge(r) for r in usable if r["src_id"] in keep_set and r["dst_id"] in keep_set]
    return {"focus": entity_id, "nodes": nodes, "edges": edges}


def impact(con, entity_id: str, shock: int = 1, max_depth: int = 3, min_confidence: float = 0.3) -> list[dict]:
    """Propagate a business shock (+1 up-move / -1 down-move of `entity_id`) through the graph.

    Each hop multiplies by the edge sign (positive +1, negative -1, mixed/unknown 0) and by strength x confidence.
    Symmetric and value-chain relations propagate both ways (a shock to a customer reaches its supplier and vice
    versa, with the edge sign); `affects` only src -> dst; industry membership is skipped. Each node keeps its
    SHALLOWEST signed path (first-order effects dominate: Jio renting Indus towers outranks a three-hop rivalry chain
    through Airtel), the strongest path at that depth, ties broken by edge ids. A node reached with sign 0 is
    reported but not propagated further, and a later signed path replaces it. score = |shock| x product(strength x
    confidence) along the path."""
    ents, rels = _load(con)
    s0 = 1 if shock > 0 else -1 if shock < 0 else 0
    adj: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for r in rels:
        if r["rel_type"] == INDUSTRY_REL or r["confidence"] < min_confidence:
            continue
        adj[r["src_id"]].append((r["dst_id"], r))
        if r["rel_type"] not in DIRECTIONAL_REL_TYPES:
            adj[r["dst_id"]].append((r["src_id"], r))
    best: dict[str, dict] = {}
    frontier = {entity_id: (1.0, s0, [], [entity_id])}
    for d in range(1, max_depth + 1):
        nxt: dict[str, tuple] = {}
        for n in sorted(frontier):
            mag, sign, path, visited = frontier[n]
            if sign == 0:
                continue
            for other, r in sorted(adj.get(n, []), key=lambda x: x[1]["rel_id"]):
                if other in visited:
                    continue
                cand = (mag * _strength(r) * r["confidence"], sign * _SIGN_NUM.get(r["impact_direction"] or "", 0),
                        path + [r["rel_id"]], visited + [other])
                cur = nxt.get(other)
                if cur is None or cand[0] > cur[0] + 1e-12:
                    nxt[other] = cand
        for n, (mag, sign, path, _) in nxt.items():
            cur = best.get(n)
            if cur is None or (cur["sign"] == 0 and sign != 0) or (cur["depth"] == d and mag > cur["score"] + 1e-12):
                e = ents.get(n, {"name": n, "attrs": {}})
                best[n] = {"id": n, "label": e["name"], "symbol": e["attrs"].get("symbol") or
                           (n[4:] if n.startswith("NSE:") else None), "sign": sign, "score": mag, "depth": d,
                           "path": path}
        frontier = nxt
    out = [{**v, "score": round(v["score"] * abs(s0), 6)} for v in best.values() if v["id"] != entity_id]
    return sorted(out, key=lambda x: (-x["score"], x["depth"], x["id"]))


def search(con, q: str, limit: int = 20) -> list[dict]:
    """Entity search over names, symbols and `attrs.aliases` (so 'jio' finds RELIANCE and the Jio Platforms unit).
    Rank: exact symbol > exact name/alias > prefix > word prefix > substring; then company before others."""
    needle = " ".join((q or "").lower().split())
    if not needle:
        return []
    hits = []
    for eid, etype, name, attrs in con.execute("SELECT entity_id, entity_type, name, attrs FROM entities").fetchall():
        a = json.loads(attrs) if attrs else {}
        symbol = a.get("symbol") or (eid[4:] if eid.startswith("NSE:") else None)
        cands = [("symbol", symbol)] if symbol else []
        cands += [("name", name)] + [("alias", x) for x in (a.get("aliases") or []) if isinstance(x, str)]
        best = None
        for kind, text in cands:
            t = " ".join(text.lower().split())
            if t == needle:
                rank = 0 if kind == "symbol" else 1
            elif t.startswith(needle):
                rank = 2
            elif any(w.startswith(needle) for w in t.replace("-", " ").split()):
                rank = 3
            elif needle in t:
                rank = 4
            else:
                continue
            if best is None or rank < best[0]:
                best = (rank, kind if kind != "alias" else f"alias:{text}")
        if best:
            hits.append((best[0], 0 if etype == "company" else 1, name, {"id": eid, "label": name, "type": etype,
                                                                           "symbol": symbol, "match": best[1]}))
    hits.sort(key=lambda h: h[:3])
    return [h[3] for h in hits[:limit]]


def built(con, version: str | None = None) -> set[str]:
    """Focus entity ids with a recorded company-graph build (default: the current `company_graph` task version)."""
    if version is None:
        from mint.ai.tasks import TASKS
        version = f"company_graph.{TASKS['company_graph'].version}"
    rows = con.execute("SELECT entity_id, attrs FROM entities WHERE attrs IS NOT NULL").fetchall()
    return {eid for eid, a in rows if version in ((json.loads(a) or {}).get("graph_builds") or {})}


def stats(con) -> dict:
    """Ecosystem-graph coverage: companies built (any company_graph version) and company-graph edges by type."""
    rows = con.execute("SELECT entity_id, attrs FROM entities WHERE attrs IS NOT NULL").fetchall()
    mapped = sum(1 for _, a in rows if any(k.startswith("company_graph.")
                                           for k in ((json.loads(a) or {}).get("graph_builds") or {})))
    by = dict(con.execute("SELECT rel_type, count(*) FROM relationships WHERE created_by LIKE '%/company_graph.%' "
                          "GROUP BY 1 ORDER BY 2 DESC, 1").fetchall())
    return {"companies_mapped": mapped, "edges": int(sum(by.values())), "by_rel_type": {k: int(v) for k, v in by.items()}}
