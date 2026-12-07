"""MCP client used by the agents.

MCP_MODE=inprocess (default): calls the tool functions directly, fast and dependency-free.
MCP_MODE=stdio: launches each template as a real MCP stdio server and calls it via the mcp SDK.
Either way the agents only ever call  client.call(server, tool, **args)."""
import importlib
import json
import os
import sys

SERVERS = {"benchmarks": "benchmarks_server", "engagement": "engagement_server", "lead": "lead_server"}


class McpClient:
    def __init__(self, mode: str | None = None):
        self.mode = mode or os.getenv("MCP_MODE", "inprocess")
        self.calls: list[dict] = []   # audit log of every tool call

    def call(self, server: str, tool: str, **args):
        result = self._stdio(server, tool, args) if self.mode == "stdio" else self._inproc(server, tool, args)
        self.calls.append({"server": server, "tool": tool, "args": args, "mode": self.mode})
        return result

    @staticmethod
    def _inproc(server, tool, args):
        mod = importlib.import_module(f"rfp_agents.mcp_templates.{SERVERS[server]}")
        return mod.TOOLS[tool](**args)

    @staticmethod
    def _stdio(server, tool, args):
        import asyncio
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def go():
            params = StdioServerParameters(command=sys.executable,
                                           args=["-m", f"rfp_agents.mcp_templates.{SERVERS[server]}"])
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    res = await s.call_tool(tool, args)
                    sc = getattr(res, "structuredContent", None)
                    if sc:
                        return sc.get("result", sc)
                    items = [json.loads(c.text) for c in res.content]
                    return items if len(items) != 1 else items[0]

        return asyncio.run(go())
