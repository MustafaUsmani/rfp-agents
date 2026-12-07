"""Shared helpers for the mock MCP server templates."""
import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


def load(name: str) -> dict:
    """TEMPLATE HOOK: replace this with a call to the real system (CRM, KB, benchmark API).
    For now it reads mock JSON so the whole pipeline runs offline."""
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def make_registry():
    tools = {}

    def tool(fn):
        tools[fn.__name__] = fn
        return fn

    return tools, tool


def serve(name: str, tools: dict):
    """Run the tools as a real MCP stdio server (needs the `mcp` package)."""
    from mcp.server.fastmcp import FastMCP

    app = FastMCP(name)
    for fn in tools.values():
        app.tool()(fn)
    app.run()
