import json
import stat

import pytest

from mint.ai.claude_cli import ClaudeCLIProvider
from mint.ai.provider import AIError, FakeProvider
from mint.ai.service import run_task
from mint.ai.tasks import TASKS
from mint.storage.db import connect

EVENT_OK = {
    "summary": "Government raises railway capex.", "event_type": "policy", "novelty_assessment": "new allocation",
    "industries": [{"industry": "Capital Goods", "in_provided_list": True, "direction": "positive", "mechanism": "orders",
                    "exposure": "direct", "horizon": "quarters", "confidence": 0.7}],
    "value_chain": [], "key_uncertainties": ["execution"], "evidence_needed": ["tenders"],
}
INPUTS = {"event_text": "Railway budget up 20%", "source": "test", "industries": "- Capital Goods"}


def test_prompts_render_and_schemas_exist():
    for task in TASKS.values():
        assert task.prompt_file.exists(), task.prompt_file
        assert task.schema()["type"] == "object"
    assert "<untrusted" in TASKS["event_impact"].render(INPUTS)


def test_run_task_validates_logs_and_caches(db):
    fake = FakeProvider(default=EVENT_OK)
    with connect() as con:
        out, meta = run_task(con, "event_impact", INPUTS, provider=fake)
        assert out["industries"][0]["industry"] == "Capital Goods" and not meta["cached"]
        out2, meta2 = run_task(con, "event_impact", INPUTS, provider=fake)
        assert meta2["cached"] and out2 == out and len(fake.calls) == 1
        statuses = [r[0] for r in con.execute("SELECT status FROM ai_calls ORDER BY started_at").fetchall()]
    assert statuses == ["ok", "cached"]


def test_schema_violation_is_rejected_and_logged(db):
    bad = {**EVENT_OK, "industries": [{**EVENT_OK["industries"][0], "confidence": 7}]}
    with connect() as con:
        with pytest.raises(AIError) as e:
            run_task(con, "event_impact", INPUTS, provider=FakeProvider(default=bad))
        assert e.value.kind == "invalid_output"
        assert con.execute("SELECT status FROM ai_calls").fetchone()[0] == "invalid_output"


def test_thesis_review_rejects_citations_to_unknown_facts(db):
    review = {"thesis": "x", "supporting": [{"point": "growth", "fact_ids": ["F1", "Z9"]}], "risks": [],
              "invalidation_conditions": [], "missing_data": [], "stance": "watch", "confidence": 0.5}
    inputs = {"company": "A", "symbol": "A", "facts": "[F1] x", "announcements": "-", "_fact_ids": ["F1"]}
    with connect() as con:
        with pytest.raises(AIError, match="Z9"):
            run_task(con, "thesis_review", inputs, provider=FakeProvider(default=review))
        review["supporting"][0]["fact_ids"] = ["F1"]
        out, _ = run_task(con, "thesis_review", inputs, provider=FakeProvider(default=review))
        assert out["stance"] == "watch"


def _fake_cli(tmp_path, body: str):
    script = tmp_path / "fake-claude"
    script.write_text(f"#!/bin/sh\ncat > /dev/null\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return ClaudeCLIProvider(binary=str(script), timeout=5, max_retries=0)


def test_cli_success_parses_structured_output(tmp_path):
    payload = json.dumps({"is_error": False, "structured_output": {"a": 1}, "total_cost_usd": 0.01, "duration_ms": 5,
                          "modelUsage": {"claude-test": {}}})
    res = _fake_cli(tmp_path, f"echo '{payload}'").complete_json("sys", "prompt", {"type": "object"})
    assert res.output == {"a": 1} and res.model == "claude-test" and res.cost_usd == 0.01


@pytest.mark.parametrize("body,kind", [
    ("""echo '{"is_error": true, "result": "Failed to authenticate: OAuth session expired"}'""", "auth"),
    ("""echo '{"is_error": true, "result": "API Error: 429 rate limit"}'""", "rate_limit"),
    ("echo 'not json'; exit 1", "api_error"),
    ("sleep 10", "timeout"),
])
def test_cli_failures_are_classified(tmp_path, body, kind):
    with pytest.raises(AIError) as e:
        _fake_cli(tmp_path, body).complete_json("sys", "prompt", {"type": "object"})
    assert e.value.kind == kind


def test_cli_command_is_sandboxed():
    cmd = ClaudeCLIProvider(model="sonnet")._cmd("sys", {"type": "object"})
    assert cmd[cmd.index("--tools") + 1] == ""          # no tools: the model can only return text
    assert "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd and "--json-schema" in cmd
