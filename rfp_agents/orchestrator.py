"""Orchestration: Lead briefs -> Research -> Strategy -> (Lead critique -> targeted revision)* -> deck."""
import json
import time
from pathlib import Path

from . import deck
from .agents.lead import LeadAgent
from .agents.research import ResearchAgent
from .agents.strategy import StrategyAgent
from .context import Context
from .llm import get_llm
from .mcp_templates.client import McpClient


def run(rfp_path: str, out_dir: str, max_rounds: int | None = None, log=print, ui: str = "none") -> dict:
    t0 = time.time()
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    (out / "llm_trace.jsonl").write_text("", encoding="utf-8")
    ctx = Context(rfp=json.loads(Path(rfp_path).read_text(encoding="utf-8")))
    mcp = McpClient()
    llms = {r: get_llm(r) for r in ("research", "strategy", "lead")}
    for l in llms.values():
        l.trace_path = out / "llm_trace.jsonl"
    research, strategy, lead = ResearchAgent(llms["research"], mcp), StrategyAgent(llms["strategy"]), LeadAgent(llms["lead"], mcp)

    log(f"[lead]     kick-off brief via MCP ({mcp.mode})"); lead.prepare(ctx)
    log("[research] decompose, evidence, root causes, value model"); research.run(ctx)
    log("[strategy] planning the storyline (slide count, order, facts, visuals)")
    strategy.plan(ctx)
    log(f"           plan source={ctx.storyline['source']} slides={len(ctx.storyline['plan'])}")
    if ctx.storyline["source"] != "fallback":
        log("[lead]     storyline review")
        majors = lead.review_storyline(ctx)
        if majors:
            log(f"[strategy] revising storyline for {len(majors)} major issue(s)")
            strategy.plan(ctx, critique=majors)
            log(f"           plan source={ctx.storyline['source']} slides={len(ctx.storyline['plan'])}")
    log("[strategy] slide drafts"); strategy.run(ctx)
    rounds = max_rounds or ctx.mcp_context["policy"]["max_rounds"]
    for r in range(1, rounds + 1):
        log(f"[lead]     critique round {r}")
        gate = lead.review(ctx, r)
        log(f"           passed={gate['passed']} avg={gate['avg_score']} det_issues={len(gate['deterministic_violations'])} llm_issues={len(gate['llm_issues'])}")
        if gate["passed"] or r == rounds:
            break
        rule_slides = {s["id"] for s in ctx.slides if s.get("generated_by") == "rule"}
        to_strategy, to_research = lead.route(gate, rule_slides)
        if to_research:
            log(f"[research] responding to {len(to_research)} challenge(s)")
            ctx.handoff("lead", "research", "challenge", f"{len(to_research)} evidence challenge(s)", r)
            research.respond(ctx, to_research)
            strategy.refresh_facts(ctx)                 # new assumptions / data gaps reach the risks slide
        if not to_strategy:
            # nothing the agents can reword: the remaining issues need real data or a human decision
            ctx.gate["escalated_to_human"] = ([f"critic unavailable: {e}" for e in ctx.gate.get("critic_errors", [])]
                                              + [f"{i['slide']}: {i['problem']}" for i in to_research])
            n = len(ctx.gate["escalated_to_human"])
            ctx.handoff("lead", "human", "escalation", f"{n} issue(s) need verified data, a working critic or a decision", r)
            log(f"[lead]     escalating {n} issue(s) to a human; no further automated fix possible")
            break
        log(f"[strategy] revising slides {sorted(to_strategy)}")
        ctx.handoff("lead", "strategy", "revision_request", f"slides {sorted(to_strategy)}", r)
        strategy.revise(ctx, to_strategy, r)

    strategy.refresh_facts(ctx)                         # final facts + terminology normalisation
    deck.render(ctx, out / "deck.pptx")
    rows, md = deck.traceability(ctx)
    (out / "traceability.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    (out / "traceability.md").write_text(md, encoding="utf-8")
    ctx.save(out)
    m = ctx.model
    summary = {"rfp": str(rfp_path), "models": {r: l.model for r, l in llms.items()}, "provider": llms["lead"].name,
               "gate_passed": ctx.gate["passed"], "rounds": len(ctx.reviews), "avg_score": ctx.gate["avg_score"],
               "open_violations": ctx.gate["deterministic_violations"], "open_llm_issues": ctx.gate["llm_issues"],
               "escalated_to_human": ctx.gate.get("escalated_to_human", []),
               "slides": len(ctx.slides), "storyline_source": ctx.storyline.get("source"),
               "storyline": [f"{s['id']} [{s['visual']['type']}] {s['purpose']}" for s in ctx.slides if "visual" in s], "invest_total_usd_m": round(m["invest_total"], 2), "invest_cap_usd_m": m["invest_cap"],
               "run_rate_net_gp_usd_m": round(m["run_rate_net_gp"], 2), "roi_x": round(m["roi_x"], 2),
               "payback_month": m["payback_month"], "first_benefit_month": m["first_benefit_month"],
               "descoped": [c["id"] for c in m["costs_dropped"]],
               "kpi_verdicts": {k["key"]: k["status"] for k in m["kpis"]},
               "mcp_calls": len(mcp.calls), "seconds": round(time.time() - t0)}
    if ui == "openui":
        from . import openui                            # v10: generative UI, Ollama only
        summary.update(openui.compose(ctx, out, log=log))
        summary["seconds"] = round(time.time() - t0)
    (out / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
