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
    con.execute("INSERT OR REPLACE INTO entities VALUES (?, ?, ?, ?, ?)",
                [entity_id, entity_type, name, json.dumps(attrs or {}), datetime.now(timezone.utc)])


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
