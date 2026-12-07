"""Model-planned storyline.

The Strategy agent (an LLM) decides the deck's shape: how many slides, their order, the message of each
slide, which requirements it covers, which facts it shows and which visual (chart or table) it uses.
Everything it can pick is a REFERENCE into deterministic data (RFP, evidence ledger, value model):
the model chooses what to show, the code supplies every number. This module holds:

- catalogue(ctx): every fact the planner may reference (id -> text + evidence ids)
- VISUALS and build_visual(): the charts and tables the planner may ask for, built from the value model
- validate(): the plan gate (slide count, coverage, valid references, visual fits its data)
- default_plan(): the fallback storyline when the model cannot produce a valid plan
"""
import re

from . import wording
from .figures import r1, shown

M = lambda x: f"${r1(x):.1f}M"          # half-up, so 4.05 shows as 4.1 everywhere
ROLES = ("summary", "analysis", "decision")
GLOBAL_ROLES = ("summary", "decision")          # these slides may quote numbers from anywhere in the deck

VISUALS = {
    "none": "text only (facts in the right column)",
    "benefit_vs_investment": "column chart: benefit vs investment for each year",
    "cumulative_position": "column chart: cumulative benefit minus cumulative investment by year (shows payback)",
    "lever_value": "bar chart: Year-3 gross profit of each funded value lever",
    "kpi_gap": 'chart: today / realistic / target for 2-5 KPIs that share a unit; needs "kpis": ["K6","K7"]',
    "kpi_table": 'table: today, target, realistic range and verdict per KPI; optional "kpis" (default all); bullets written by rule',
    "benchmark_table": "table: client today vs external benchmark, for KPIs that have one; bullets written by rule",
    "constraint_table": "table: every hard constraint and whether the plan meets it; bullets written by rule",
    "cost_table": "table: investment items, amount, funded or dropped",
    "roadmap_table": "table: phases, months and what happens; first benefit month",
}
# what each visual shows, for scope coverage (words the RFP may use for it)
VISUAL_TOPICS = {
    "benefit_vs_investment": "benefits costs investment", "cumulative_position": "payback roi benefits investment",
    "lever_value": "benefits value levers", "kpi_gap": "targets kpis gap", "kpi_table": "targets kpis realism",
    "benchmark_table": "benchmarks comparison", "constraint_table": "constraints compliance",
    "cost_table": "costs investment budget", "roadmap_table": "roadmap timeline phases plan",
}


def _kfmt(k, x):
    return f"${x:,.1f}M" if k["unit"] == "$M" else f"{x:,.1f}{k['unit']}"


def kpi_benchmarks(ctx, key):
    return [e["id"] for e in ctx.evidence.values() if e.get("kind") == "benchmark" and e.get("kpi") == key]


def constraint_status(ctx, c):
    m = ctx.model
    S = shown(m)
    osa = next((k for k in m["kpis"] if k["key"] == "osa"), None)
    return {
        "max_investment": f"Met: {M(S['invest_total'])} vs cap {M(m['invest_cap'])}",
        "benefit_window": f"Met: first measurable benefit month {m['first_benefit_month']} (limit {c.get('benefits_within_months')})"
        if m["first_benefit_month"] is not None and m["first_benefit_month"] <= c.get("benefits_within_months", 99)
        else f"NOT met: first measurable benefit month {m['first_benefit_month']}",
        "no_replacement": "Met: integration layer reads from existing systems; nothing is replaced",
        "data_maturity": "Addressed: start with the cleanest data and stores; segment suppliers by maturity",
        "no_harm": "Addressed: availability floor at today's level" + (f" ({osa['today']:.0f}%)" if osa else "")
        + " is a stop-the-line gate; safety rules stay in the logic",
        "no_double_count": f"Met: one P&L line per lever, overlap {M(S['overlap_deduction'])} deducted, cash shown separately",
        "no_hardware": "Met: no hardware funded" if not any(x.get("hardware") for x in m["costs_funded"]) else "NOT met: hardware funded",
    }.get(c["check"], "Not checked automatically: needs review")


def _phases(ctx):
    m, p = ctx.model, ctx.rfp.get("profile", {})
    funded = [L for L in m["levers"] if L["funded"]]
    early = [L["name"].split(" (")[0] for L in funded if L["ttfb_months"] <= 6]
    later = [L["name"].split(" (")[0] for L in funded if L["ttfb_months"] > 6]
    where = " and ".join(f"{p[k]} {'DCs' if k == 'dcs' else k}" for k in ("stores", "dcs") if k in p) or "the whole estate"
    return [("Months 0-6", "Data foundation on the cleanest data; pilots: " + (", ".join(early) or "first lever")
             + f"; first benefit month {m['first_benefit_month']}"),
            ("Months 6-18", "Roll out: " + (", ".join(later) or "pilots to all sites") + "; KPI baselines tracked monthly"),
            ("Months 18-36", f"Scale to {where}; hand over to the run organisation")]


def catalogue(ctx) -> dict:
    """ref -> {"text", "ev"}: the only facts a slide can show. Built from data, so it adapts to any RFP."""
    m, rfp = ctx.model, ctx.rfp
    S = shown(m)                                  # reconciled figures: every sum and difference shown adds up
    C = {}

    names = wording.id_names(ctx)

    def add(ref, text, ev, topics=""):
        C[ref] = {"text": wording.humanize_ids(text, names), "ev": [e for e in dict.fromkeys(ev) if e in ctx.evidence],
                  "topics": topics}

    n = {s: sum(1 for k in m["kpis"] if k["status"] == s) for s in ("achievable", "stretch", "unrealistic")}
    yrs = rfp.get("horizon_years", 3)
    add("MODEL-ASK", f"Ask: approve {M(S['invest_total'])} over {yrs} years (cap {M(m['invest_cap'])}), "
                     f"incl. {int(m['contingency_pct'] * 100)}% contingency", ["MODEL-COST"], "costs investment budget")
    add("MODEL-UPLIFT", f"Annual gross-profit uplift reached in Year {yrs} (risk-adjusted): {M(S['run_rate_net_gp'])} a year "
                        f"(range {M(m['net_gp_range'][0])}-{M(m['net_gp_range'][1])})", ["MODEL-ROI"])
    add("MODEL-GAIN", f"Over {yrs} years (ramping up): benefits {M(S['cum_benefit'])} minus investment {M(S['invest_total'])} "
                      f"= {M(S['net_3yr'])} cumulative gain; ROI {S['roi_x']:.1f}x, payback about month {m['payback_month']}", ["MODEL-ROI"],
        "benefits costs roi payback")
    add("MODEL-FIRST", f"First measurable benefit in month {m['first_benefit_month']}", ["MODEL-ROI"])
    add("MODEL-REALISM", f"Of {len(m['kpis'])} RFP targets: {n['achievable']} achievable, {n['stretch']} stretch, "
                         f"{n['unrealistic']} not realistic in {yrs} years", ["MODEL-KPI"])
    add("MODEL-OVERLAP", f"Gross {M(S['run_rate_gross_gp'])} less {M(S['overlap_deduction'])} overlap = {M(S['run_rate_net_gp'])} a year net; "
                         "execution haircut already applied", ["MODEL-ROI"])
    if m["cash_release"]:
        add("MODEL-CASH", f"Working-capital release {M(m['cash_release'])} is one-off cash, excluded from ROI", ["MODEL-ROI"])
    if m.get("revenue_uplift"):
        add("MODEL-REVENUE", f"Programme-attributable revenue uplift {M(m['revenue_uplift'])}; the rest of any revenue "
                             "target depends on market, inflation and footprint", ["MODEL-KPI"] + kpi_benchmarks(ctx, "revenue"))
    for k in m["kpis"]:
        add(f"KPI-{k['id']}", f"{k['name']}: today {_kfmt(k, k['today'])}, target {_kfmt(k, k['target'])}, realistic about "
                              f"{_kfmt(k, k['p50'])} (range {_kfmt(k, k['range'][0])}-{_kfmt(k, k['range'][1])}): {k['status']}",
            [f"RFP-{k['id']}", "MODEL-KPI"] + kpi_benchmarks(ctx, k["key"]))
    for L in m["levers"]:
        lo = next(x for x in m["levers_low"] if x["id"] == L["id"])
        hi = next(x for x in m["levers_high"] if x["id"] == L["id"])
        if not L["funded"]:
            text = f"{L['name']}: not funded under the investment envelope"
        elif L["kind"] == "enabler":
            text = f"{L['name']}: performance enabler, no $ attributed to avoid double counting"
        else:
            v = (S["lever_gp"].get(L["id"], L["gp"]), lo["gp"], hi["gp"]) if L["gp"] else (L["cash"], lo["cash"], hi["cash"])
            unit = "a year gross profit by Year 3" if L["gp"] else "one-off cash release (not P&L)"
            text = f"{L['name']}: {M(v[0])} {unit} (range {M(v[1])}-{M(v[2])}), first signal month {L['ttfb_months']}"
        add(f"LEVER-{L['id']}", text, [f"MODEL-{L['id']}"] + L["benchmark_ids"])
    for c in rfp["constraints"]:
        add(f"CON-{c['id']}", f"{c['text']}: {constraint_status(ctx, c)}", ["MODEL-COST", "MODEL-ROI"])
    for e in ctx.evidence.values():
        if e.get("kind") == "benchmark":
            add(e["id"], e["claim"] + " (illustrative)", [e["id"]])
    for i, rc in enumerate(ctx.root_causes, 1):
        add(f"RC-{i}", f"Hypothesis [{rc['confidence']}]: {rc['cause']}", rc.get("evidence_ids") or ["MODEL-KPI"], "root causes hypotheses")
    for c in m["costs_funded"]:
        add(f"COST-{c['id']}", f"{c['name']}: {M(S['cost_items'].get(c['id'], c['usd_m']))}, funded", ["MODEL-COST"], "costs investment")
    for c in m["costs_dropped"]:
        add(f"COST-{c['id']}", f"{c['name']}: {M(c['usd_m'])}, NOT funded ({c['reason']})", ["MODEL-COST"], "costs")
    for i, r in enumerate(ctx.risks, 1):
        add(f"RISK-{i}", f"Risk: {r['risk']}. Mitigation: {r['mitigation']}", ["MODEL-COST"], "risks mitigation")
    for i, a in enumerate(ctx.assumptions, 1):
        add(f"ASSUME-{i}", f"Assumption: {a}", ["MODEL-COST"], "assumptions")
    for i, g in enumerate(ctx.data_gaps, 1):
        add(f"GAP-{i}", f"Data gap: {g}", ["MODEL-COST"], "data gaps")
    for p in getattr(ctx, "practices", None) or []:          # delivery practices (mock, via MCP) the RFP scope asks about
        add(p["id"], f"Proposed approach: {p['text']}", [p["id"]], " ".join(p.get("topics", [])))
    for i, (when, what) in enumerate(_phases(ctx), 1):
        add(f"PHASE-{i}", f"{when}: {what}", ["MODEL-COST", "MODEL-ROI"], "roadmap timeline phases")
    add("NEXT-FUND", f"Decision: approve Year 1 funding ({M(S['costs_by_year'][0])}) and name an executive sponsor", ["MODEL-COST"])
    add("NEXT-TARGETS", "Decision: adopt the realistic target set as the board commitment; RFP targets stay as upside", ["MODEL-KPI"])
    add("NEXT-30", "Next 30 days: data access, KPI baselines, benchmark verification", ["MODEL-COST"])
    add("NEXT-90", "Next 90 days: first pilot live on the cleanest sites", ["MODEL-ROI"])
    return C


# --- visuals -------------------------------------------------------------------------------------

def _kpis(ctx, ids):
    ks = ctx.model["kpis"]
    return [k for k in ks if k["id"] in ids] if ids else ks


def build_visual(ctx, v):
    """-> (table, chart, evidence ids, implied requirement ids). Numbers come only from the value model."""
    m, t = ctx.model, (v or {}).get("type", "none")
    S = shown(m)                                  # charts use the same reconciled figures as the text
    yrs = [f"Year {i}" for i in range(1, len(m["benefits_by_year"]) + 1)]
    if t == "benefit_vs_investment":
        return None, {"type": t, "categories": yrs, "series": {
            "Benefit after overlap and haircut ($M)": S["benefits_by_year"],
            "Investment ($M)": S["costs_by_year"]}}, ["MODEL-ROI", "MODEL-COST"], []
    if t == "cumulative_position":
        return None, {"type": t, "categories": yrs, "series": {
            "Cumulative benefit minus investment ($M)": S["cum_net_by_year"]}}, ["MODEL-ROI"], []
    if t == "lever_value":
        ls = sorted((L for L in m["levers"] if L["funded"] and L["gp"]), key=lambda L: -L["gp"])
        return None, {"type": t, "categories": [L["name"].split(" (")[0] for L in ls], "series": {
            "Year-3 gross profit ($M a year)": [S["lever_gp"].get(L["id"], r1(L["gp"])) for L in ls]}}, [f"MODEL-{L['id']}" for L in ls], []
    if t == "kpi_gap":
        ks = _kpis(ctx, v.get("kpis"))
        u = ks[0]["unit"] if ks else ""
        return None, {"type": t, "categories": [k["name"] for k in ks], "series": {
            f"Today ({u})": [k["today"] for k in ks], f"Realistic ({u})": [round(k["p50"], 1) for k in ks],
            f"RFP target ({u})": [k["target"] for k in ks]}}, ["MODEL-KPI"] + [f"RFP-{k['id']}" for k in ks], [k["id"] for k in ks]
    if t == "kpi_table":
        ks = _kpis(ctx, v.get("kpis"))
        rows = [["KPI", "Today", "Target", "Realistic (range)", "Verdict"]]
        for k in ks:
            f = lambda x: _kfmt(k, x)
            rows.append([k["name"], f(k["today"]), f(k["target"]), f"{f(k['p50'])} ({k['range'][0]:,.1f}-{k['range'][1]:,.1f})", k["status"].upper()])
        return rows, None, ["MODEL-KPI"] + [f"RFP-{k['id']}" for k in ks], [k["id"] for k in ks]
    if t == "benchmark_table":
        rows, ev, req = [["Metric", "Today", "Benchmark (illustrative)"]], [], []
        for k in _kpis(ctx, v.get("kpis")):
            for b in kpi_benchmarks(ctx, k["key"])[:1]:
                e = ctx.evidence[b]
                rows.append([k["name"], _kfmt(k, k["today"]), f"{e['low']:g}-{e['high']:g}{e.get('unit', '')}"])
                ev += [b, f"RFP-{k['id']}"]; req.append(k["id"])
        return rows, None, ev, req
    if t == "constraint_table":
        rows = [["#", "Constraint", "Status"]] + [[c["id"], c["text"], constraint_status(ctx, c)] for c in ctx.rfp["constraints"]]
        return rows, None, ["MODEL-COST", "MODEL-ROI"], [c["id"] for c in ctx.rfp["constraints"]]
    if t == "cost_table":
        pct = int(round(m["contingency_pct"] * 100))
        funded = [[c["name"].split(" (")[0], f"{S['cost_items'].get(c['id'], c['usd_m']):.1f}", "Funded"] for c in m["costs_funded"]]
        totals = [["Funded items subtotal", f"{S['invest_base']:.1f}", ""],          # the table adds up on the slide
                  [f"Contingency ({pct}%)", f"{S['contingency']:.1f}", ""],
                  ["Total investment", f"{S['invest_total']:.1f}", f"cap {m['invest_cap']:.1f}"]]
        dropped = [[c["name"].split(" (")[0], f"{c['usd_m']:.1f}", "Dropped"] for c in m["costs_dropped"]]
        rows = [["Item", "$M", "Status"]] + funded + totals + dropped
        return rows, None, ["MODEL-COST"], [c["id"] for c in ctx.rfp["constraints"] if c["check"] == "max_investment"]
    if t == "roadmap_table":
        rows = [["When", "What happens"]] + [[w, x] for w, x in _phases(ctx)]
        return rows, None, ["MODEL-COST", "MODEL-ROI"], [c["id"] for c in ctx.rfp["constraints"] if c["check"] == "benefit_window"]
    return None, None, [], []


# --- the plan gate -------------------------------------------------------------------------------

def _key(w):
    return wording._stem(w).replace("z", "s")[:5]


def scope_elements(rfp) -> list:
    """[(scope id, element)]: the items each scope line lists, e.g. 'Benefits, costs, ROI, risks, roadmap'."""
    out = []
    for s in rfp.get("scope", []):
        for el in re.split(r",|;|/|\band\b|&", s.get("text", "")):
            if wording.content_words(el):
                out.append((s["id"], el.strip()))
    return out


def _shows(element, text) -> bool:
    """An element is shown when its head noun (last content word) appears in the text, matched on its stem."""
    head = _key(wording.content_words(element)[-1])
    return head in {_key(w) for w in wording.content_words(text)}


def _ref_text(cat, ref):
    return f"{cat[ref]['text']} {cat[ref].get('topics', '')}"


def scope_support(ctx, cat=None) -> dict:
    """(scope id, element) -> refs and visuals that can show it; [] when the evidence has nothing on it."""
    cat = cat or catalogue(ctx)
    out = {}
    for sid, el in scope_elements(ctx.rfp):
        vis = [f"visual:{v}" for v, t in VISUAL_TOPICS.items() if _shows(el, t)]
        out[(sid, el)] = vis + [r for r in cat if _shows(el, _ref_text(cat, r))]
    return out


def uncovered_scope(ctx, slides, cat=None) -> list:
    """[(scope id, element, support)] for elements the evidence supports but no slide shows."""
    cat = cat or catalogue(ctx)
    shown_text = " ".join(" ".join(_ref_text(cat, r) for r in s["facts"] if r in cat)
                          + " " + VISUAL_TOPICS.get(s["visual"].get("type"), "") for s in slides)
    return [(sid, el, sup) for (sid, el), sup in scope_support(ctx, cat).items() if sup and not _shows(el, shown_text)]


def unsupported_scope(ctx) -> list:
    return [(sid, el) for (sid, el), sup in scope_support(ctx).items() if not sup]


def cover_scope(ctx, plan) -> list:
    """Deterministic fix for the default storyline: show every supported scope element somewhere."""
    cat = catalogue(ctx)
    for sid, el, _ in uncovered_scope(ctx, plan, cat):
        sup = next((x[2] for x in uncovered_scope(ctx, plan, cat) if x[:2] == (sid, el)), None)
        if sup is None:                              # an earlier fix already shows it
            continue
        home = next((p for p in plan if sid in p["req_ids"] and p["role"] == "analysis"), None)
        vis = [x.split(":", 1)[1] for x in sup if x.startswith("visual:")]
        refs = [x for x in sup if not x.startswith("visual:")]
        if home and refs and len(home["facts"]) < 6:
            home["facts"].append(refs[0])
        elif home and vis and home["visual"].get("type", "none") == "none":
            home["visual"] = {"type": vis[0]}
        elif len(plan) < ctx.rfp["deliverable"]["max_slides"]:
            plan.insert(max(1, len(plan) - 1), {"role": "analysis", "purpose": f"{el[:1].upper() + el[1:]}: our approach",
                                                "req_ids": [sid], "facts": refs[:4],
                                                "visual": {"type": vis[0] if vis and not refs else "none"}})
    return plan


def implied_reqs(ctx, refs):
    """A slide that shows a KPI, constraint, lever or cost fact also covers that requirement."""
    smap = {s["key"]: s["id"] for s in ctx.rfp["scope"]}
    lev = {f"LEVER-{L['id']}": L.get("scope") for L in ctx.model["levers"]}
    cost = {f"COST-{c['id']}": c.get("scope") for c in ctx.model["costs_funded"] + ctx.model["costs_dropped"]}
    out = []
    for r in refs:
        if r.startswith("KPI-") or r.startswith("CON-"):
            out.append(r.split("-", 1)[1])
        elif smap.get(lev.get(r) or cost.get(r)):
            out.append(smap[lev.get(r) or cost.get(r)])
    return out


def validate(ctx, raw):
    """-> (slides, problems, notes). problems block the plan; notes are small fixes the code made itself."""
    lim, cat, reqs = ctx.rfp["deliverable"], catalogue(ctx), set(ctx.req_ids())
    kpi_ids = {k["id"]: k for k in ctx.model["kpis"]}
    problems, notes, slides = [], [], []
    items = raw.get("slides") if isinstance(raw, dict) else raw
    if not isinstance(items, list) or not items:
        return [], ["no slides in the plan"], []
    if not lim["min_slides"] <= len(items) <= lim["max_slides"]:
        problems.append(f"{len(items)} slides; the RFP requires {lim['min_slides']}-{lim['max_slides']}")
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            problems.append(f"slide {i} is not an object"); continue
        role = it.get("role") if it.get("role") in ROLES else "analysis"
        purpose = str(it.get("purpose", "")).strip()[:220]
        if not purpose:
            problems.append(f"slide {i} has no purpose")
        refs = [str(r).strip() for r in (it.get("facts") or []) if isinstance(r, (str, int))]
        unknown = [r for r in refs if r not in cat]
        if unknown:
            hint = [f"{r} -> {h}" for r in unknown[:5] for h in [next((k for k in cat if k.endswith("-" + r)), None)] if h]
            problems.append(f"slide {i} uses unknown fact ids {unknown[:5]}"
                            + (f" (requirement ids are not fact ids; did you mean {', '.join(hint)}?)" if hint else ""))
        refs = list(dict.fromkeys(r for r in refs if r in cat))
        if len(refs) > 6:
            notes.append(f"slide {i}: kept the first 6 of {len(refs)} facts"); refs = refs[:6]
        v = it.get("visual") if isinstance(it.get("visual"), dict) else {"type": str(it.get("visual") or "none")}
        vt = v.get("type", "none")
        if vt not in VISUALS:
            problems.append(f"slide {i} uses unknown visual '{vt}'"); v = {"type": "none"}
        vk = [k for k in (v.get("kpis") or []) if k in kpi_ids]
        if v.get("kpis") and len(vk) != len(v["kpis"]):
            problems.append(f"slide {i}: visual kpis must be KPI ids from {sorted(kpi_ids)}")
        if vt == "kpi_gap":                # small fixes the code can make itself: one unit per chart, 2-5 bars
            units = {kpi_ids[k]["unit"] for k in vk}
            if len(units) > 1:
                keep = max(sorted(units), key=lambda u: sum(kpi_ids[k]["unit"] == u for k in vk))
                notes.append(f"slide {i}: kpi_gap mixed units {sorted(units)}; kept the {keep} KPIs")
                vk = [k for k in vk if kpi_ids[k]["unit"] == keep]
            if len(vk) > 5:
                notes.append(f"slide {i}: kpi_gap kept the first 5 KPIs"); vk = vk[:5]
            if len(vk) < 2:
                notes.append(f"slide {i}: kpi_gap needs 2-5 KPIs that share a unit; shown as kpi_table instead")
                v["type"] = vt = "kpi_table"
        if vt == "benchmark_table" and not any(kpi_benchmarks(ctx, kpi_ids[k]["key"]) for k in (vk or kpi_ids)):
            problems.append(f"slide {i}: none of the chosen KPIs has a benchmark")
        v = {"type": v.get("type", "none")} | ({"kpis": vk} if vk else {})
        if not refs and v["type"] == "none":
            problems.append(f"slide {i} shows nothing: give facts or a visual")
        asked = [r for r in (it.get("req_ids") or []) if isinstance(r, str)]
        if [r for r in asked if r not in reqs]:
            notes.append(f"slide {i}: dropped unknown requirement ids {[r for r in asked if r not in reqs]}")
        req = [r for r in asked if r in reqs] + implied_reqs(ctx, refs) + build_visual(ctx, v)[3]
        if not req:
            problems.append(f"slide {i} covers no requirement: give req_ids")
        slides.append({"role": role, "purpose": purpose, "req_ids": list(dict.fromkeys(req)), "facts": refs, "visual": v})
    if slides and slides[0]["role"] != "summary":
        problems.append("slide 1 must be the summary (answer first)")
    for sid, el, sup in uncovered_scope(ctx, slides, cat):
        hint = " or ".join(x.replace("visual:", "visual ") for x in sup[:3])
        problems.append(f"scope {sid} asks for '{el}' but no slide shows it: add {hint} to a slide")
    missing = sorted(reqs - {r for s in slides for r in s["req_ids"]})
    if missing:
        how = [f"{r}: add {r} to a slide's req_ids" + (f" and fact {h}" if h else "")
               for r in missing for h in [next((k for k in cat if k.endswith("-" + r)), None)]]
        problems.append(f"requirements not covered by any slide: {missing} ({'; '.join(how)})")
    return slides, problems, notes


def default_plan(ctx):
    """Fallback storyline when the model cannot produce a valid plan. Generic: built from the RFP's own lists."""
    m, rfp = ctx.model, ctx.rfp
    con = lambda *checks: [c["id"] for c in rfp["constraints"] if c["check"] in checks]
    scope = rfp["scope"]
    pct = [k["id"] for k in m["kpis"] if k["unit"] == "%"][:5]
    plan = [{"role": "summary", "purpose": "Executive summary: the recommendation, the ask and what is realistic",
             "req_ids": [s["id"] for s in scope] + con("max_investment"),
             "facts": ["MODEL-ASK", "MODEL-UPLIFT", "MODEL-GAIN", "MODEL-REALISM"], "visual": {"type": "none"}},
            {"role": "analysis", "purpose": "Where value is lost today and the likely root causes", "req_ids": [scope[0]["id"]],
             "facts": [f"RC-{i}" for i in range(1, min(4, len(ctx.root_causes)) + 1)], "visual": {"type": "kpi_gap", "kpis": pct}},
            {"role": "analysis", "purpose": "How the client compares with external benchmarks", "req_ids": [scope[0]["id"]],
             "facts": [e for e in ctx.evidence if ctx.evidence[e].get("kpi")][:3], "visual": {"type": "benchmark_table"}}]
    for s in scope[1:-1]:
        refs = [f"LEVER-{L['id']}" for L in m["levers"] if L.get("scope") == s["key"]]
        refs += [f"COST-{c['id']}" for c in m["costs_funded"] if c.get("scope") == s["key"]] if not refs else []
        plan.append({"role": "analysis", "purpose": f"{s['name']}: {s['text']}", "req_ids": [s["id"]],
                     "facts": refs[:5] or ["MODEL-UPLIFT"], "visual": {"type": "none"}})
    plan += [{"role": "analysis", "purpose": "Which targets are realistic", "req_ids": [], "facts": ["MODEL-REALISM"], "visual": {"type": "kpi_table"}},
             {"role": "analysis", "purpose": "Business case: costs, benefits, ROI and payback", "req_ids": [scope[-1]["id"]] + con("max_investment", "no_double_count"),
              "facts": [r for r in ("MODEL-UPLIFT", "MODEL-GAIN", "MODEL-CASH", "MODEL-OVERLAP") if r in catalogue(ctx)],
              "visual": {"type": "benefit_vs_investment"}},
             {"role": "analysis", "purpose": "How the plan respects every hard constraint", "req_ids": [],
              "facts": [f"COST-{c['id']}" for c in m["costs_dropped"]][:3] or ["MODEL-ASK"], "visual": {"type": "constraint_table"}},
             {"role": "analysis", "purpose": "Roadmap with benefits inside the required window", "req_ids": [scope[-1]["id"]] + con("benefit_window"),
              "facts": ["MODEL-FIRST"], "visual": {"type": "roadmap_table"}},
             {"role": "analysis", "purpose": "Risks, assumptions and data gaps", "req_ids": [scope[-1]["id"]] + con("data_maturity", "no_harm"),
              "facts": [f"RISK-{i}" for i in range(1, min(2, len(ctx.risks)) + 1)] + [f"ASSUME-{i}" for i in range(1, min(2, len(ctx.assumptions)) + 1)]
              + (["GAP-1"] if ctx.data_gaps else []), "visual": {"type": "none"}},
             {"role": "decision", "purpose": "Decisions needed and next 90 days", "req_ids": [scope[-1]["id"]],
              "facts": ["NEXT-FUND", "NEXT-TARGETS", "NEXT-30", "NEXT-90"], "visual": {"type": "none"}}]
    return cover_scope(ctx, plan[:rfp["deliverable"]["max_slides"]])
