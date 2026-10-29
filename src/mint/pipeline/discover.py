"""Event -> affected companies workflow (v1).

  1. AI (event_impact task) classifies the event, proposes affected industries with mechanisms, and
     value-chain hypotheses.                                          [interpretation, labelled hypothesis]
  2. Industries are matched to graph industry entities (exact name or slug). Unmatched segments become new
     'segment' entities - the graph grows with every event, nothing is hardcoded.
  3. Edges event -> industry/segment are written with status 'hypothesis', AI provenance and confidence.
  4. Graph traversal (verified industry membership edges) finds exposed listed companies.
  5. Each company is joined with its latest deterministic analysis (setup, R:R, score) for ranking.
The output keeps the reasoning chain per company and never upgrades a hypothesis to a fact.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from mint.ai.provider import AIProvider
from mint.ai.service import run_task
from mint.graph import store as graph
from mint.storage import repo
from mint.storage.db import connect


def discover(event_text: str, source: str = "user", provider: AIProvider | None = None, max_depth: int = 3) -> dict:
    event_text = event_text.strip()
    if not event_text:
        raise ValueError("event text is empty")
    event_id = f"event:{hashlib.sha1(event_text.encode()).hexdigest()[:12]}"
    with connect() as con:
        industries = graph.entities(con, "industry")
        names = industries["name"].tolist()
        out, meta = run_task(con, "event_impact", {"event_text": event_text[:6000], "source": source,
                                                   "industries": "\n".join(f"- {n}" for n in names) or "- (none yet)"},
                             provider=provider)
        created_by = f"ai:{meta['provider']}/{meta.get('model')}/event_impact.{meta['prompt_version']}"
        graph.upsert_entity(con, event_id, "event", out["summary"][:200],
                            {"text": event_text[:2000], "source": source, "event_type": out["event_type"],
                             "analysed_at": datetime.now(timezone.utc).isoformat()})
        by_slug = {graph.slug(n): eid for n, eid in zip(industries["name"], industries["entity_id"])}
        matched = []
        for imp in out["industries"]:
            eid = by_slug.get(graph.slug(imp["industry"]))
            if eid is None:
                eid = f"segment:{graph.slug(imp['industry'])}"
                graph.upsert_entity(con, eid, "segment", imp["industry"], {"origin": created_by})
            graph.add_relationship(con, graph.Relationship(
                src_id=event_id, dst_id=eid, rel_type="affects", impact_direction=imp["direction"],
                status="hypothesis", confidence=imp["confidence"], horizon=imp["horizon"],
                conditions="; ".join(out["key_uncertainties"][:3]) or None,
                evidence=[graph.Evidence(source=source, summary=imp["mechanism"])], created_by=created_by))
            matched.append({**imp, "entity_id": eid, "in_graph": eid.startswith("industry:")})
        for link in out.get("value_chain", []):
            up, down = f"segment:{graph.slug(link['upstream'])}", f"segment:{graph.slug(link['downstream'])}"
            up = by_slug.get(graph.slug(link["upstream"]), up)
            down = by_slug.get(graph.slug(link["downstream"]), down)
            for eid, name in ((up, link["upstream"]), (down, link["downstream"])):
                if eid.startswith("segment:"):
                    graph.upsert_entity(con, eid, "segment", name, {"origin": created_by})
            graph.add_relationship(con, graph.Relationship(
                src_id=up, dst_id=down, rel_type=link["relation"], impact_direction="unknown", status="speculative",
                confidence=link["confidence"], evidence=[graph.Evidence(source=created_by, summary=link["rationale"])],
                created_by=created_by))

        exposed = graph.exposed_companies(con, [event_id], max_depth=max_depth)
        analyses = {a["instrument_id"]: a for a in repo.latest_analyses(con)}
        ents = graph.entities(con).set_index("entity_id")["name"].to_dict()

    candidates = []
    for x in exposed:
        a = analyses.get(x["company_id"], {}).get("payload", {})
        chain = [f"{ents.get(e['src_id'], e['src_id'])} -[{e['rel_type']}, {e['status']}, "
                 f"{e['impact_direction']}, conf {e['confidence']:.2f}]-> {ents.get(e['dst_id'], e['dst_id'])}"
                 for e in x["path"]]
        candidates.append({
            "instrument_id": x["company_id"], "name": ents.get(x["company_id"]), "path_confidence": round(x["path_confidence"], 3),
            "weakest_status": x["weakest_status"], "direction": x["net_direction"], "chain": chain,
            "setup_status": a.get("status"), "score": (a.get("score") or {}).get("total"),
            "rr_net": (a.get("plan") or {}).get("reward_risk_net"), "trend": (a.get("technicals") or {}).get("trend"),
            "ret_1m_pct": (a.get("price") or {}).get("ret_1m_pct"),
        })
    candidates.sort(key=lambda c: (c["direction"] != "positive", -(c["path_confidence"] * (c["score"] or 0))))
    unmatched = [m for m in matched if not m["in_graph"]]
    return {"event_id": event_id, "analysis": out, "ai_meta": meta, "industries": matched, "candidates": candidates,
            "gaps": [f"Segment '{m['industry']}' has no listed companies mapped yet (needs supplier/segment data)"
                     for m in unmatched]}
