import argparse
import json
import sys


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rfp_agents", description="Multi-agent RFP response system")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the three agents end to end")
    r.add_argument("--rfp", default="inputs/rfp.json")
    r.add_argument("--out", default="outputs/base")
    r.add_argument("--rounds", type=int, default=None, help="override max critique rounds")
    r.add_argument("--ui", choices=["none", "openui"], default="none",
                   help="openui: also compose deck.html with OpenUI components on Ollama (v10)")
    u = sub.add_parser("openui", help="compose deck.html with OpenUI components on Ollama for a saved run")
    u.add_argument("run_dir")
    u.add_argument("--slides", default="", help="comma-separated slide ids to recompose; others keep their saved layout")
    c = sub.add_parser("compare", help="diff two run_summary.json files (base vs revised)")
    c.add_argument("a"); c.add_argument("b")
    d = sub.add_parser("render", help="re-render deck + trace from a saved run (no LLM calls)")
    d.add_argument("run_dir")
    v = sub.add_parser("review", help="re-run only the Engagement Lead gate on a saved run, then re-render")
    v.add_argument("run_dir")
    sub.add_parser("models", help="list models your API key can use (LLM_PROVIDER=gemini or groq)")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        from .orchestrator import run
        s = run(a.rfp, a.out, a.rounds, ui=a.ui)
        print(json.dumps({k: v for k, v in s.items() if k not in ("open_llm_issues",)}, indent=2))
    elif a.cmd == "review":
        from pathlib import Path
        from . import deck
        from .agents.lead import LeadAgent
        from .agents.strategy import StrategyAgent
        from .context import Context
        from .llm import get_llm
        from .mcp_templates.client import McpClient
        out = Path(a.run_dir)
        summ = json.loads((out / "run_summary.json").read_text(encoding="utf-8"))
        ctx = Context(**json.loads((out / "context.json").read_text(encoding="utf-8")))
        StrategyAgent(None).refresh_facts(ctx)
        llm = get_llm("lead"); llm.trace_path = out / "llm_trace.jsonl"
        lead = LeadAgent(llm, McpClient()); lead.prepare(ctx)
        gate = lead.review(ctx, len(ctx.reviews) + 1)
        if not gate["passed"]:
            gate["escalated_to_human"] = ([f"critic unavailable: {e}" for e in gate["critic_errors"]]
                                          + [f"{i['slide']}: {i['problem']}" for i in gate["llm_issues"] if i["severity"] != "minor"])
        deck.render(ctx, out / "deck.pptx")
        rows, md = deck.traceability(ctx)
        (out / "traceability.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        (out / "traceability.md").write_text(md, encoding="utf-8")
        ctx.save(out)
        summ.update(gate_passed=gate["passed"], rounds=len(ctx.reviews), avg_score=gate["avg_score"],
                    open_violations=gate["deterministic_violations"], open_llm_issues=gate["llm_issues"],
                    escalated_to_human=gate.get("escalated_to_human", []), critic_errors=gate["critic_errors"])
        summ["models"]["lead"] = llm.model
        (out / "run_summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
        print(json.dumps({k: summ[k] for k in ("gate_passed", "avg_score", "critic_errors", "escalated_to_human", "models")}, indent=2))
    elif a.cmd == "openui":
        from pathlib import Path
        from . import openui
        from .agents.strategy import StrategyAgent
        from .context import Context
        out = Path(a.run_dir)
        ctx = Context(**json.loads((out / "context.json").read_text(encoding="utf-8")))
        StrategyAgent(None).refresh_facts(ctx)
        res = openui.compose(ctx, out, only={x.strip() for x in a.slides.split(',') if x.strip()} or None)
        sp = out / "run_summary.json"
        if sp.exists():
            summ = json.loads(sp.read_text(encoding="utf-8")); summ.update(res)
            sp.write_text(json.dumps(summ, indent=2), encoding="utf-8")
        print(json.dumps(res, indent=2))
    elif a.cmd == "models":
        from .llm import list_models
        for name in list_models():
            print(name)
    elif a.cmd == "render":
        from pathlib import Path
        from . import deck
        from .agents.strategy import StrategyAgent
        from .context import Context
        out = Path(a.run_dir)
        ctx = Context(**json.loads((out / "context.json").read_text(encoding="utf-8")))
        StrategyAgent(None).refresh_facts(ctx)          # deterministic facts; LLM-written text is kept
        deck.render(ctx, out / "deck.pptx")
        rows, md = deck.traceability(ctx)
        (out / "traceability.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        (out / "traceability.md").write_text(md, encoding="utf-8")
        if (out / "openui.json").exists():
            from . import openui
            openui.render_saved(ctx, out)
        print(f"rendered {out / 'deck.pptx'}")
    else:
        x, y = (json.load(open(p)) for p in (a.a, a.b))
        for k in x:
            if k in y and x[k] != y[k] and k not in ("seconds", "open_llm_issues", "rfp", "mcp_calls"):
                print(f"{k}:\n   {a.a}: {x[k]}\n   {a.b}: {y[k]}")


if __name__ == "__main__":
    sys.exit(main())
