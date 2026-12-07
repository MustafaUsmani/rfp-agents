"""MCP template: research data (benchmarks, lever and cost assumptions). MOCK DATA.
Run as a real server:  python -m rfp_agents.mcp_templates.benchmarks_server"""
from ._common import load, make_registry, serve

TOOLS, tool = make_registry()


@tool
def list_benchmarks(metric: str = "") -> list:
    """Return benchmark records, optionally filtered by metric name."""
    rows = load("benchmarks")["benchmarks"]
    return [dict(r, mock=True, verified=False) for r in rows if not metric or metric in r["metric"]]


@tool
def get_lever_assumptions() -> dict:
    """Return lever, cost, ramp and risk assumptions used by the value model."""
    return load("levers")


if __name__ == "__main__":
    serve("rfp-benchmarks", TOOLS)
