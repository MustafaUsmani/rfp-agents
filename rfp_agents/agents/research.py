"""Agent 1: Research & Analysis.
Decomposes the RFP, pulls benchmarks via MCP, hypothesises root causes (LLM), sizes value (deterministic)."""
from .. import guardrails, value_model

SYSTEM = ("You are a senior retail-operations analyst. Be specific and sceptical. "
          "Use ONLY numbers given to you. Label hypotheses as hypotheses. Reply with ONE JSON object.")


class ResearchAgent:
    name = "research"

    def __init__(self, llm, mcp):
        self.llm, self.mcp = llm, mcp

    # 1. decompose ---------------------------------------------------------------------------
    def decompose(self, ctx):
        rfp = ctx.rfp
        for k in rfp["kpis"]:
            ctx.requirements.append({"id": k["id"], "type": "kpi", "text": f"{k['name']}: {k['today']}{k['unit']} to {k['target']}{k['unit']}"})
            ctx.add_evidence(f"RFP-{k['id']}", f"{k['name']} today {k['today']}{k['unit']}, target {k['target']}{k['unit']}",
                             "Client RFP", True, "client_data")
        for s in rfp["scope"]:
            ctx.requirements.append({"id": s["id"], "type": "scope", "text": f"{s['name']}: {s['text']}"})
        for c in rfp["constraints"]:
            ctx.requirements.append({"id": c["id"], "type": "constraint", "text": c["text"]})
        scopes = "\n".join(f"{s['id']} {s['name']}: {s['text']}" for s in rfp["scope"])
        kpis = "\n".join(f"{k['id']} {k['name']} {k['today']}->{k['target']} {k['unit']}" for k in rfp["kpis"])
        out = self.llm.json(SYSTEM, f"""Client: {rfp['summary']}
KPIs:\n{kpis}\nScope:\n{scopes}
Build an issue tree: for each scope item give 2 sharp diagnostic questions that must be answered with data.
JSON: {{"issue_tree":[{{"scope_id":"S1","questions":["...","..."]}}]}}""")
        valid = {s["id"] for s in rfp["scope"]}
        ctx.issue_tree = [{"scope_id": t["scope_id"], "questions": [str(q) for q in t.get("questions", [])][:2]}
                          for t in out.get("issue_tree", []) if t.get("scope_id") in valid]

    # 2. evidence via MCP --------------------------------------------------------------------
    def gather_evidence(self, ctx):
        for b in self.mcp.call("benchmarks", "list_benchmarks"):
            ctx.add_evidence(b["id"], b["text"], "mock:benchmarks MCP", False, "benchmark", mock=True,
                             suggested_source=b["suggested_source"])
            ctx.evidence[b["id"]].update(metric=b["metric"], low=b["low"], high=b["high"], unit=b["unit"], kpi=b.get("kpi"))
        self.assump = self.mcp.call("benchmarks", "get_lever_assumptions")
        ctx.risks = self.assump["risks"]

    # 3. root causes (LLM, validated) --------------------------------------------------------
    def root_causes(self, ctx):
        k = {x["key"]: x for x in ctx.rfp["kpis"]}
        bms = "\n".join(f"{e['id']}: {e['claim']}" for e in ctx.evidence.values() if e["kind"] == "benchmark")
        kp = "\n".join(f"{x['id']} {x['name']}: {x['today']}->{x['target']} {x['unit']}" for x in ctx.rfp["kpis"])
        out = self.llm.json(SYSTEM, f"""Grocery retailer: {ctx.rfp['summary']}
KPIs:\n{kp}\nBenchmarks (illustrative):\n{bms}
List 4 root-cause HYPOTHESES for weak forecasts, stockouts and waste. Each must be a short sentence (max 25 words),
cite evidence_ids from the lists above (RFP-K* or BM-*), give confidence high|medium|low.
JSON: {{"root_causes":[{{"area":"forecasting","cause":"...","evidence_ids":["RFP-K6","BM-1"],"confidence":"medium","validate":"how to test with data"}}]}}""")
        pool = guardrails.numbers(str(ctx.rfp["kpis"])) + [n for e in ctx.evidence.values() for n in guardrails.numbers(e["claim"])]
        good = []
        for rc in out.get("root_causes", []):
            ids = [i for i in rc.get("evidence_ids", []) if i in ctx.evidence]
            text = str(rc.get("cause", ""))
            if not text or guardrails.ungrounded(text, pool) or guardrails.banned_phrases(text):
                continue                                     # guardrail: drop ungrounded or overpromising causes
            good.append({"area": str(rc.get("area", "")), "cause": text, "evidence_ids": ids,
                         "confidence": rc.get("confidence", "low") if rc.get("confidence") in ("high", "medium", "low") else "low",
                         "validate": str(rc.get("validate", ""))})
        ctx.root_causes = good[:4]
        if not good:
            ctx.data_gaps.append("Root-cause hypotheses could not be generated within guardrails; run data diagnostic first")

    # 4. size value (deterministic) -----------------------------------------------------------
    def size_value(self, ctx):
        ctx.model = value_model.build(ctx.rfp, self.assump)
        m = ctx.model
        for L in m["levers"]:
            ctx.add_evidence(f"MODEL-{L['id']}", f"{L['name']} (funded={L['funded']})", "value_model (benchmark x client baseline)", False, "model")
        ctx.add_evidence("MODEL-COST", "Investment scoping, ramp and phasing", "value_model", False, "model")
        ctx.add_evidence("MODEL-ROI", "Benefit, overlap and ROI calculation", "value_model", False, "model")
        ctx.add_evidence("MODEL-KPI", "Realistic KPI outcomes vs RFP targets", "value_model", False, "model")
        ctx.assumptions = [
            f"Shrink assumed at {self.assump['assumed_shrink_pct_of_revenue']*100:.0f}% of revenue (not given in RFP)",
            f"Benefits ramp {int(self.assump['ramp'][0]*100)}% / {int(self.assump['ramp'][1]*100)}% / full run-rate over Years 1-3",
            f"{int(self.assump['execution_haircut']*100)}% execution haircut applied to all lever outputs",
            "Benchmarks are illustrative mock values pending verification"]
        ctx.data_gaps += ["No SKU-store level sales, stock and waste history provided",
                          "No supplier-level delivery data to segment by maturity",
                          "Current markdown and promo rules unknown"]
        if m["costs_dropped"]:
            ctx.data_gaps.append("Descoped items could be revisited if the envelope grows: " + ", ".join(c["id"] for c in m["costs_dropped"]))

    # 5. respond to Engagement Lead challenges ------------------------------------------------
    def respond(self, ctx, issues):
        txt = "\n".join(f"- {i['problem']}" for i in issues)
        out = self.llm.json(SYSTEM, f"""The engagement lead challenged the evidence base:\n{txt}
Reply with extra assumptions or data gaps that should be stated openly (max 2 each, no new numbers).
JSON: {{"assumptions":["..."],"data_gaps":["..."]}}""")
        for key, tgt in (("assumptions", ctx.assumptions), ("data_gaps", ctx.data_gaps)):
            for x in out.get(key, [])[:2]:
                x = str(x)
                if x and x not in tgt and not guardrails.ungrounded(x, guardrails.numbers(str(ctx.rfp))):
                    tgt.append(x)

    def run(self, ctx):
        self.decompose(ctx); self.gather_evidence(ctx); self.root_causes(ctx); self.size_value(ctx)
        ctx.handoff("research", "strategy", "evidence_pack",
                    f"{len(ctx.requirements)} requirements, {len(ctx.evidence)} evidence items, "
                    f"{len(ctx.root_causes)} root-cause hypotheses, value model (invest {ctx.model['invest_total']:.2f}M)")
