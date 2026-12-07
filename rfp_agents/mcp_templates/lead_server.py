"""MCP template: Lead / client context (CEO profile, stakeholders, partner profile). MOCK DATA.
Run as a real server:  python -m rfp_agents.mcp_templates.lead_server"""
from ._common import load, make_registry, serve

TOOLS, tool = make_registry()


@tool
def get_client_profile() -> dict:
    """CEO priorities, red lines, style and risk appetite."""
    return load("lead")["client_profile"]


@tool
def get_stakeholders() -> list:
    """Stakeholders and what each cares about."""
    return load("lead")["stakeholders"]


@tool
def get_partner_profile() -> dict:
    """What the engagement partner will challenge."""
    return load("lead")["partner_profile"]


if __name__ == "__main__":
    serve("rfp-lead", TOOLS)
