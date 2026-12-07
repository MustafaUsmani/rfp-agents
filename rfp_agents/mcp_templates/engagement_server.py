"""MCP template: Engagement Lead knowledge (playbook, QA rubric, gate policy, past engagements). MOCK DATA.
Run as a real server:  python -m rfp_agents.mcp_templates.engagement_server"""
from ._common import load, make_registry, serve

TOOLS, tool = make_registry()


@tool
def get_playbook() -> dict:
    """House rules and red lines for proposals."""
    return load("engagement")["playbook"]


@tool
def get_qa_rubric() -> dict:
    """Scoring dimensions for the partner/CEO review."""
    return load("engagement")["qa_rubric"]


@tool
def get_gate_policy() -> dict:
    """Pass thresholds and max critique rounds."""
    return load("engagement")["gate_policy"]


@tool
def search_past_engagements(topic: str = "") -> list:
    """Lessons from comparable past engagements."""
    rows = load("engagement")["past_engagements"]
    return [r for r in rows if not topic or topic.lower() in (r["title"] + r["lesson"]).lower()]


@tool
def search_delivery_practices(terms: list[str] | None = None) -> list:
    """Delivery practices (governance, integration, adoption...) whose topics match any of the terms."""
    rows = load("engagement").get("delivery_practices", [])
    want = [t.lower().strip() for t in (terms or []) if t and t.strip()]
    return [r for r in rows if not want or any(w in tp or tp in w for w in want for tp in r["topics"])]


if __name__ == "__main__":
    serve("rfp-engagement", TOOLS)
