"""Company-industry-theme relationship graph on DuckDB tables (entities, relationships).

Why tables and not a graph database: the graph is small (thousands of nodes), every edge needs rich
provenance columns, and traversal depth is shallow (<= 3). Python BFS over an in-memory adjacency list is
fast enough; revisit (DuckPGQ / Kùzu / Neo4j) if traversal becomes a bottleneck.

Edge semantics: src -> dst with `impact_direction` describing how a positive change in src is expected to
affect dst. Status ladder: verified (sourced fact) > hypothesis (plausible, unconfirmed, e.g. AI-proposed)
> speculative. Traversal reports the weakest status and the product of confidences along each path.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import deque
from datetime import datetime, timezone

import pandas as pd
from pydantic import BaseModel, Field

from mint.core.models import Instrument, Provenance

STATUS_RANK = {"verified": 3, "hypothesis": 2, "speculative": 1}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


class Evidence(BaseModel):
    source: str
    ref: str | None = None
    summary: str | None = None
    retrieved_at: datetime | None = None
    # per-source assessment, so an edge's confidence/importance can be recomputed when one source is withdrawn
    confidence: float | None = None
    importance: float | None = None


class Relationship(BaseModel):
    src_id: str
    dst_id: str
    rel_type: str
    impact_direction: str = "unknown"
    status: str = "hypothesis"
    confidence: float = Field(0.5, ge=0, le=1)
    importance: float | None = Field(None, ge=0, le=1)
    horizon: str | None = None
    segment: str | None = None
    conditions: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    created_by: str

    @property
    def rel_id(self) -> str:
        return hashlib.sha1(f"{self.src_id}|{self.dst_id}|{self.rel_type}|{self.created_by}".encode()).hexdigest()[:20]


def upsert_entity(con, entity_id: str, entity_type: str, name: str, attrs: dict | None = None) -> None:
    """Insert or update. Attrs are merged into existing ones (given keys win), so keys written by other jobs
    (e.g. `aliases`, `graph_builds` from the company-graph pipeline) survive a re-seed from instruments."""
    row = con.execute("SELECT attrs, created_at FROM entities WHERE entity_id = ?", [entity_id]).fetchone()
    merged = {**(json.loads(row[0]) if row and row[0] else {}), **(attrs or {})}
    con.execute("INSERT OR REPLACE INTO entities VALUES (?, ?, ?, ?, ?)",
                [entity_id, entity_type, name, json.dumps(merged), row[1] if row else datetime.now(timezone.utc)])


def ensure_entity(con, entity_id: str, entity_type: str, name: str, attrs: dict | None = None) -> bool:
    """Create the entity only if absent (never renames or retypes an existing one). Returns True if created."""
    if con.execute("SELECT 1 FROM entities WHERE entity_id = ?", [entity_id]).fetchone():
        return False
    upsert_entity(con, entity_id, entity_type, name, attrs)
    return True


def entity_attrs(con, entity_id: str) -> dict:
    row = con.execute("SELECT attrs FROM entities WHERE entity_id = ?", [entity_id]).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def add_relationship(con, rel: Relationship) -> str:
    now = datetime.now(timezone.utc)
    existing = con.execute("SELECT created_at FROM relationships WHERE rel_id = ?", [rel.rel_id]).fetchone()
    created = existing[0] if existing else now
    con.execute(
        "INSERT OR REPLACE INTO relationships VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [rel.rel_id, rel.src_id, rel.dst_id, rel.rel_type, rel.impact_direction, rel.status, rel.confidence,
         rel.importance, rel.horizon, rel.segment, rel.conditions,
         json.dumps([e.model_dump(mode="json") for e in rel.evidence]), rel.created_by, created, now])
    return rel.rel_id


def _write_rel(con, rel_id: str, r: dict, evidence: list[dict], created_at) -> None:
    con.execute(
        "INSERT OR REPLACE INTO relationships VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [rel_id, r["src_id"], r["dst_id"], r["rel_type"], r["impact_direction"], r["status"], r["confidence"],
         r["importance"], r["horizon"], r["segment"], r["conditions"], json.dumps(evidence), r["created_by"],
         created_at, datetime.now(timezone.utc)])


def _max_or(values, default):
    vals = [v for v in values if v is not None]
    return max(vals) if vals else default


def merge_relationship(con, rel: Relationship) -> str:
    """Like add_relationship, but when the same (src, dst, rel_type, created_by) edge exists, merge instead of
    replacing: evidence lists are unioned (an entry with the same `ref` is replaced by the new one), confidence and
    importance become the max over the evidence, a conflicting impact direction becomes 'mixed'. The number of
    distinct evidence refs is the edge's corroboration (e.g. two independent company-graph builds)."""
    new_ev = [e.model_dump(mode="json") for e in rel.evidence]
    row = con.execute("SELECT impact_direction, segment, evidence, created_at, confidence, importance, conditions, "
                      "horizon FROM relationships WHERE rel_id = ?", [rel.rel_id]).fetchone()
    if row is None:
        add_relationship(con, rel)
        return rel.rel_id
    old_dir, old_seg, old_ev_json, created_at, old_conf, old_imp, old_cond, old_hor = row
    refs = {e.get("ref") for e in new_ev}
    evidence = [e for e in json.loads(old_ev_json or "[]") if e.get("ref") not in refs] + new_ev
    direction = old_dir if old_dir == rel.impact_direction else (
        rel.impact_direction if old_dir in (None, "unknown") else old_dir if rel.impact_direction == "unknown"
        else "mixed")
    _write_rel(con, rel.rel_id, {
        "src_id": rel.src_id, "dst_id": rel.dst_id, "rel_type": rel.rel_type, "impact_direction": direction,
        "status": rel.status,
        "confidence": _max_or([e.get("confidence") for e in evidence], max(rel.confidence, old_conf or 0)),
        "importance": _max_or([e.get("importance") for e in evidence], _max_or([rel.importance, old_imp], None)),
        "horizon": old_hor or rel.horizon, "segment": old_seg or rel.segment,
        "conditions": old_cond or rel.conditions, "created_by": rel.created_by}, evidence, created_at)
    return rel.rel_id


def remove_evidence(con, ref: str, created_by_like: str) -> dict:
    """Withdraw every evidence entry with this `ref` from edges whose created_by matches the LIKE pattern.
    Edges left without evidence are deleted; others get confidence/importance recomputed from what remains."""
    rows = con.execute("SELECT * FROM relationships WHERE created_by LIKE ? AND evidence IS NOT NULL",
                       [created_by_like]).df().to_dict("records")
    removed = updated = 0
    for r in rows:
        ev = json.loads(r["evidence"] or "[]")
        keep = [e for e in ev if e.get("ref") != ref]
        if len(keep) == len(ev):
            continue
        if not keep:
            con.execute("DELETE FROM relationships WHERE rel_id = ?", [r["rel_id"]])
            removed += 1
            continue
        r["confidence"] = _max_or([e.get("confidence") for e in keep], r["confidence"])
        r["importance"] = _max_or([e.get("importance") for e in keep], None if pd.isna(r["importance"])
                                  else r["importance"])
        r = {k: (None if not isinstance(v, (list, dict)) and pd.isna(v) else v) for k, v in r.items()}
        _write_rel(con, r["rel_id"], r, keep, r["created_at"])
        updated += 1
    return {"deleted": removed, "updated": updated}


def prune_orphan_orgs(con) -> int:
    """Delete AI-created `org:` entities that no edge references any more (e.g. after a rebuild renamed a unit)."""
    n = con.execute("SELECT count(*) FROM entities e WHERE entity_id LIKE 'org:%' AND NOT EXISTS (SELECT 1 FROM "
                    "relationships r WHERE r.src_id = e.entity_id OR r.dst_id = e.entity_id)").fetchone()[0]
    if n:
        con.execute("DELETE FROM entities WHERE entity_id LIKE 'org:%' AND entity_id NOT IN (SELECT src_id FROM "
                    "relationships UNION SELECT dst_id FROM relationships)")
    return n


def industry_entity_id(industry: str) -> str:
    return f"industry:{slug(industry)}"


def seed_from_instruments(con, instruments: list[Instrument], prov: Provenance) -> int:
    """Verified company -> industry edges from the exchange's own classification."""
    n = 0
    for i in instruments:
        upsert_entity(con, i.instrument_id, "company", i.name, {"symbol": i.symbol, "isin": i.isin})
        if not i.industry:
            continue
        ind_id = industry_entity_id(i.industry)
        upsert_entity(con, ind_id, "industry", i.industry, {"taxonomy": "NSE index file 'Industry' column"})
        add_relationship(con, Relationship(
            src_id=ind_id, dst_id=i.instrument_id, rel_type="industry_member", impact_direction="positive",
            status="verified", confidence=1.0, importance=None,
            evidence=[Evidence(source=prov.source, ref=prov.source_ref, summary=f"NSE classifies {i.symbol} as {i.industry}",
                               retrieved_at=prov.retrieved_at)],
            conditions="Broad sector label; actual revenue exposure to a sector theme varies by company",
            created_by="rule:nse_index_industry"))
        n += 1
    return n


def entities(con, entity_type: str | None = None) -> pd.DataFrame:
    if entity_type:
        return con.execute("SELECT * FROM entities WHERE entity_type = ? ORDER BY name", [entity_type]).df()
    return con.execute("SELECT * FROM entities ORDER BY entity_type, name").df()


def edges(con, entity_id: str | None = None) -> pd.DataFrame:
    if entity_id:
        return con.execute("SELECT * FROM relationships WHERE src_id = ? OR dst_id = ? ORDER BY status, confidence DESC",
                           [entity_id, entity_id]).df()
    return con.execute("SELECT * FROM relationships").df()


def exposed_companies(con, start_ids: list[str], max_depth: int = 3, min_status: str = "speculative") -> list[dict]:
    """Breadth-first traversal along edge direction from start entities to company entities.
    Returns one row per (company, best path): path, path_confidence, weakest_status, net_direction."""
    rels = edges(con)
    ents = entities(con).set_index("entity_id")
    adj: dict[str, list[dict]] = {}
    for r in rels.to_dict("records"):
        if STATUS_RANK.get(r["status"], 0) >= STATUS_RANK[min_status]:
            adj.setdefault(r["src_id"], []).append(r)
    best: dict[str, dict] = {}
    queue = deque([(s, [], 1.0, "verified", 1) for s in start_ids])
    while queue:
        node, path, conf, weakest, sign = queue.popleft()
        if len(path) >= max_depth:
            continue
        for e in adj.get(node, []):
            nxt = e["dst_id"]
            if any(step["src_id"] == nxt for step in path) or nxt in start_ids:
                continue  # no cycles
            step_sign = {"positive": 1, "negative": -1}.get(e["impact_direction"], 0)
            new_sign = sign * step_sign
            new_conf = conf * float(e["confidence"] if e["confidence"] is not None else 0.5)
            new_weak = e["status"] if STATUS_RANK.get(e["status"], 0) < STATUS_RANK[weakest] else weakest
            new_path = path + [e]
            etype = ents.at[nxt, "entity_type"] if nxt in ents.index else "unknown"
            if etype == "company":
                cur = best.get(nxt)
                if cur is None or new_conf > cur["path_confidence"]:
                    best[nxt] = {"company_id": nxt, "path": new_path, "path_confidence": new_conf, "depth": len(new_path),
                                 "weakest_status": new_weak,
                                 "net_direction": {1: "positive", -1: "negative", 0: "uncertain"}[new_sign]}
            queue.append((nxt, new_path, new_conf, new_weak, new_sign))
    return sorted(best.values(), key=lambda x: (-x["path_confidence"], x["depth"]))
