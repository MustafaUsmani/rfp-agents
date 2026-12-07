"""Deterministic slide facts: every number on the right-hand side of a slide comes from here
(RFP, benchmark ledger or the value model), never from an LLM."""

from .figures import r1, shown

M = lambda x: f"${r1(x):.1f}M"


def kpi(ctx, key):
    return next(k for k in ctx.model["kpis"] if k["key"] == key)


def lever(ctx, lid):
    return next(L for L in ctx.model["levers"] if L["id"] == lid)


def bm(ctx, *ids):
    return [{"text": ctx.evidence[i]["claim"] + " (illustrative)", "ev": [i]} for i in ids if i in ctx.evidence]


def lever_fact(ctx, lid, label):
    L = lever(ctx, lid)
    if not L["funded"]:
        return {"text": f"{label}: not funded under the current investment envelope", "ev": [f"MODEL-{lid}"]}
    lo = next(x for x in ctx.model["levers_low"] if x["id"] == lid)
    hi = next(x for x in ctx.model["levers_high"] if x["id"] == lid)
    v = (shown(ctx.model)["lever_gp"].get(lid, L["gp"]), lo["gp"], hi["gp"]) if L["gp"] else (L["cash"], lo["cash"], hi["cash"])
    unit = "run-rate gross profit" if L["gp"] else "one-off cash release (not P&L)"
    return {"text": f"{label}: {M(v[0])} {unit} by Year 3 (range {M(v[1])}-{M(v[2])}), first signal month {L['ttfb_months']}",
            "ev": [f"MODEL-{lid}"] + L["benchmark_ids"]}


def build(ctx, key):
    m, rfp = ctx.model, ctx.rfp
    S = shown(m)                       # reconciled figures: sums and differences on the slide add up
    kp = lambda k: kpi(ctx, k)
    table = chart = None
    F = []
    if key == "exec":
        n = {s: sum(1 for k in m["kpis"] if k["status"] == s) for s in ("achievable", "stretch", "unrealistic")}
        F = [{"text": f"Ask: approve {M(S['invest_total'])} over 3 years (cap {M(m['invest_cap'])}), incl. {int(m['contingency_pct']*100)}% contingency", "ev": ["MODEL-COST"]},
             {"text": f"Annual gross-profit uplift reached in Year 3 (risk-adjusted): {M(S['run_rate_net_gp'])} a year (range {M(m['net_gp_range'][0])}-{M(m['net_gp_range'][1])})", "ev": ["MODEL-ROI"]},
             {"text": f"Cumulative 3-year gain after paying for the investment: {M(S['net_3yr'])}, ROI {S['roi_x']:.1f}x, payback about month {m['payback_month']}; first measurable benefit month {m['first_benefit_month']}", "ev": ["MODEL-ROI"]},
             {"text": f"Of 8 RFP targets: {n['achievable']} achievable, {n['stretch']} stretch, {n['unrealistic']} not realistic in 3 years", "ev": ["MODEL-KPI"]},
             {"text": f"Gross margin realistic at {kp('gross_margin')['p50']:.1f}% vs 30% target; cash release {M(m['cash_release'])} reported separately", "ev": ["MODEL-KPI", "BM-10"]}]
    elif key == "diagnostic":
        F = [{"text": f"Lost sales {M(kp('lost_sales')['today'])} = {kp('lost_sales')['today']/kp('revenue')['today']*100:.0f}% of revenue; wastage {M(kp('wastage')['today'])} = {kp('wastage')['today']/kp('revenue')['today']*100:.0f}%", "ev": ["RFP-K3", "RFP-K4"]},
             {"text": f"Forecast accuracy {kp('forecast_accuracy')['today']:.0f}%, on-shelf availability {kp('osa')['today']:.0f}%, supplier on-time {kp('otif')['today']:.0f}%", "ev": ["RFP-K6", "RFP-K7", "RFP-K8"]}]
        for rc in ctx.root_causes[:4]:
            F.append({"text": f"Hypothesis [{rc['confidence']}]: {rc['cause']}", "ev": rc["evidence_ids"] or ["RFP-K6"]})
    elif key == "benchmarks":
        F = bm(ctx, "BM-1", "BM-2", "BM-3", "BM-4", "BM-5", "BM-6")[:4]
        table = [["Metric", "Horizon today", "Benchmark"],
                 ["Forecast accuracy", f"{kp('forecast_accuracy')['today']:.0f}%", "85-92% leaders"],
                 ["On-shelf availability", f"{kp('osa')['today']:.0f}%", "96-98% best in class"],
                 ["Supplier on-time", f"{kp('otif')['today']:.0f}%", "92-96% best in class"]]
    elif key == "sales_growth":
        F = [lever_fact(ctx, "L2", "Availability / lost-sales recovery"), lever_fact(ctx, "L7", "Assortment"), lever_fact(ctx, "L5", "Pricing and promo"),
             {"text": f"Programme-attributable revenue uplift {M(m['revenue_uplift'])} vs +$75M target; the rest depends on market, inflation and footprint", "ev": ["MODEL-KPI", "BM-12"]}]
    elif key == "supply_demand":
        F = [{"text": f"Forecast accuracy {kp('forecast_accuracy')['today']:.0f}% to about {kp('forecast_accuracy')['p50']:.0f}% (target 85% is a stretch)", "ev": ["RFP-K6", "BM-1"]},
             lever_fact(ctx, "L3", "Inventory"), lever_fact(ctx, "L6", "Supplier terms"),
             {"text": f"Supplier on-time {kp('otif')['today']:.0f}% to about {kp('otif')['p50']:.0f}%; a performance enabler, no $ attributed to avoid double counting", "ev": ["RFP-K8", "BM-6", "MODEL-L4"]}]
    elif key == "waste_margin":
        F = [lever_fact(ctx, "L1", "Waste reduction"), lever_fact(ctx, "L8", "Shrink reduction"),
             {"text": f"Wastage {M(kp('wastage')['today'])} to about {M(kp('wastage')['p50'])} vs target {M(kp('wastage')['target'])}; target exceeds the 20-40% benchmark", "ev": ["RFP-K3", "BM-2"]},
             {"text": f"Overlap with availability gains deducted once: {M(S['overlap_deduction'])}", "ev": ["MODEL-ROI"]}]
    elif key == "data_ai":
        F = [{"text": f"{c['name']}: {M(c['usd_m'])}", "ev": ["MODEL-COST"]} for c in m["costs_funded"] if c["id"] in ("I1", "I2", "I7", "I5")]
        F += [{"text": "Governance: data-quality scorecard, model monitoring, human override on every replenishment and markdown rule", "ev": ["MODEL-COST"]}]
    elif key == "realism":
        table = [["KPI", "Today", "Target", "Realistic (range)", "Verdict"]]
        for k in m["kpis"]:
            f = lambda x: f"{x:,.1f}"
            u = "" if k["unit"] == "$M" else k["unit"]
            pre = "$" if k["unit"] == "$M" else ""
            suf = "M" if k["unit"] == "$M" else ""
            table.append([k["name"], f"{pre}{f(k['today'])}{suf}{u}", f"{pre}{f(k['target'])}{suf}{u}",
                          f"{pre}{f(k['p50'])}{suf}{u} ({f(k['range'][0])}-{f(k['range'][1])})", k["status"].upper()])
        F = [{"text": f"{sum(1 for k in m['kpis'] if k['status']=='unrealistic')} of 8 targets exceed the benchmark ceiling for a 3-year, {M(S['invest_total'])} programme", "ev": ["MODEL-KPI"]}]
    elif key == "business_case":
        F = [{"text": f"Investment {M(S['invest_total'])} (cap {M(m['invest_cap'])}); annual gross-profit uplift reached in Year 3: {M(S['run_rate_net_gp'])} a year", "ev": ["MODEL-COST", "MODEL-ROI"]},
             {"text": f"Over 3 years (ramping up): benefits {M(S['cum_benefit'])} minus investment {M(S['invest_total'])} = {M(S['net_3yr'])} cumulative gain; ROI {S['roi_x']:.1f}x, payback about month {m['payback_month']}", "ev": ["MODEL-ROI"]},
             {"text": f"Working-capital release {M(m['cash_release'])} is one-off cash, excluded from ROI", "ev": ["MODEL-L3"]},
             {"text": f"Gross {M(S['run_rate_gross_gp'])} less {M(S['overlap_deduction'])} overlap; 10% execution haircut already applied", "ev": ["MODEL-ROI"]}]
        chart = {"categories": ["Year 1", "Year 2", "Year 3"],
                 "series": {"Benefit after overlap and haircut ($M)": S["benefits_by_year"],
                            "Investment ($M)": S["costs_by_year"]}}
    elif key == "constraints":
        win = next(c for c in rfp["constraints"] if c["check"] == "benefit_window")
        res = {"max_investment": f"Met: {M(S['invest_total'])} vs cap {M(m['invest_cap'])}",
               "benefit_window": f"Met: first measurable benefit month {m['first_benefit_month']} (limit {win['benefits_within_months']})",
               "no_replacement": "Met: integration layer reads from existing ERP/POS",
               "data_maturity": "Addressed: start with top fresh SKUs and cleanest stores; segment suppliers",
               "no_harm": "Addressed: availability floor at 88% baseline is a stop-the-line gate; food-safety rules stay in markdown logic",
               "no_double_count": f"Met: one P&L line per lever, overlap {M(S['overlap_deduction'])} deducted, cash shown separately",
               "no_hardware": "Met: no hardware funded"}
        table = [["#", "Constraint", "Status"]] + [[c["id"], c["text"], res.get(c["check"], "Review")] for c in rfp["constraints"]]
        if m["costs_dropped"]:
            dropped = ", ".join(c["name"].split(" (")[0] for c in m["costs_dropped"])
            F = [{"text": f"Descoped to respect constraints: {dropped}", "ev": ["MODEL-COST"]}]
        else:
            F = [{"text": f"All {len(m['costs_funded'])} investment items fit inside the cap; nothing had to be descoped", "ev": ["MODEL-COST"]}]
    elif key == "roadmap":
        f = {c["id"] for c in m["costs_funded"]}
        P1 = ["Data foundation on top fresh SKUs, 30 cleanest stores", "Waste and markdown pilot (first benefit month %s)" % m["first_benefit_month"], "Availability floor and KPI baseline"]
        P2 = ["Forecast and replenishment roll-out to all stores"] + (["Supplier scorecards, top 50 suppliers"] if "I4" in f else []) + (["Pricing and promo analytics"] if "I5" in f else [])
        P3 = ["Scale to all 150 stores and 4 DCs"] + (["Inventory and DC optimisation"] if "I3" in f else []) + ["Hand over to run organisation"]
        F = [{"text": "Months 0-6: " + "; ".join(P1), "ev": ["MODEL-COST", "BM-11"]},
             {"text": "Months 6-18: " + "; ".join(P2), "ev": ["MODEL-COST"]},
             {"text": "Months 18-36: " + "; ".join(P3), "ev": ["MODEL-COST"]}]
    elif key == "risks":
        F = [{"text": f"Risk: {r['risk']}. Mitigation: {r['mitigation']}", "ev": ["MODEL-COST"]} for r in ctx.risks[:2]]
        F += [{"text": f"Assumption: {a}", "ev": ["MODEL-COST"]} for a in ctx.assumptions[:2]]
        F += [{"text": f"Data gap: {g}", "ev": ["MODEL-COST"]} for g in list(dict.fromkeys(ctx.data_gaps[:1] + ctx.data_gaps[-1:]))]
    elif key == "next":
        F = [{"text": f"Decision 1: approve Phase 1 funding ({M(S['costs_by_year'][0])} Year 1) and name an executive sponsor", "ev": ["MODEL-COST"]},
             {"text": "Decision 2: agree the realistic target set (slide 8) as the board commitment", "ev": ["MODEL-KPI"]},
             {"text": "Next 30 days: data access, KPI baselines, benchmark verification", "ev": ["MODEL-COST"]},
             {"text": "Next 90 days: waste and markdown pilot live in 30 stores", "ev": ["BM-11"]}]
    return F, table, chart
