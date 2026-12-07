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


if __name__ == "__main__":
    serve("rfp-engagement", TOOLS)
