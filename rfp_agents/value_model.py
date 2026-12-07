"""Deterministic value model. LLMs never do the maths.

Computes lever benefits (low / p50 / high), scopes investment to the cap, applies the
no-double-counting rules and judges each RFP target as achievable / stretch / unrealistic."""
from . import figures

SCEN = {"low": 0, "p50": 1, "high": 2}


def _bases(rfp, a):
    k = {x["key"]: x for x in rfp["kpis"]}
    rev, gm = k["revenue"]["today"], k["gross_margin"]["today"] / 100
    return {"wastage": k["wastage"]["today"], "lost_sales": k["lost_sales"]["today"],
            "inventory": k["inventory"]["today"], "revenue": rev, "cogs": rev * (1 - gm),
            "shrink": rev * a["assumed_shrink_pct_of_revenue"], "gm": gm}


def scope_investment(rfp, a):
    """Greedy by priority: fund an item only if total incl. contingency stays within the cap."""
    cap = next((c["max_investment_usd_m"] for c in rfp["constraints"] if c["check"] == "max_investment"), None)
    no_hw = any(c["check"] == "no_hardware" for c in rfp["constraints"])
    funded, dropped, base = [], [], 0.0
    for c in sorted(a["costs"], key=lambda c: (c["priority"], c["usd_m"])):
        if no_hw and c["hardware"]:
            dropped.append({**c, "reason": "no new hardware constraint"})
        elif cap is not None and (base + c["usd_m"]) * (1 + a["contingency_pct"]) > cap + 1e-9:
            dropped.append({**c, "reason": "does not fit investment cap"})
        else:
            funded.append(c)
            base += c["usd_m"]
    return funded, dropped, base, cap


def compute(rfp, a, scenario="p50", funded_ids=None):
    b = _bases(rfp, a)
    i, hair = SCEN[scenario], 1 - a["execution_haircut"]
    levers, rev_up, gp_up = [], 0.0, 0.0
    waste_sav = lost_rec = cash = 0.0
    gp_waste = gp_avail = 0.0
    for L in a["levers"]:
        on = set(L["requires"]) <= funded_ids
        raw_rev = raw_gp = raw_cash = raw_phys = 0.0
        p = L["pct"][i]
        if on and L["kind"] == "cost_saving":
            raw_gp = raw_phys = b[L["basis"]] * p
        elif on and L["kind"] == "revenue_gp":
            raw_rev = b[L["basis"]] * p
            raw_gp, raw_phys = raw_rev * b["gm"], raw_rev
        elif on and L["kind"] == "gp":
            raw_gp = b[L["basis"]] * p
        elif on and L["kind"] == "cash":
            raw_cash = raw_phys = b[L["basis"]] * p
        e = {"id": L["id"], "name": L["name"], "pnl_line": L["pnl_line"], "kind": L["kind"], "funded": on,
             "revenue": raw_rev * hair, "gp": raw_gp * hair, "cash": raw_cash * hair, "phys": raw_phys * hair,
             "ttfb_months": L["ttfb_months"], "benchmark_ids": L["benchmark_ids"], "requires": L["requires"], "scope": L.get("scope")}
        levers.append(e)
        rev_up += e["revenue"]; gp_up += e["gp"]; cash += e["cash"]
        if L["id"] == "L1": waste_sav, gp_waste = e["phys"], e["gp"]
        if L["id"] == "L2": lost_rec, gp_avail = e["phys"], e["gp"]
    # Availability gains create extra waste and both levers touch the same stock: deduct overlap once.
    overlap = a["overlap_waste_availability"] * (gp_waste + gp_avail)
    net_gp = gp_up - overlap
    rev_new = b["revenue"] + rev_up
    gp0 = b["revenue"] * b["gm"]
    kp = a["kpi_pts"]
    on = lambda key: set(kp[key]["requires"]) <= funded_ids
    out = {"revenue": rev_new, "gross_margin": (gp0 + net_gp) / rev_new * 100,
           "wastage": b["wastage"] - waste_sav, "lost_sales": b["lost_sales"] - lost_rec,
           "inventory": b["inventory"] - cash,
           "forecast_accuracy": next(x for x in rfp["kpis"] if x["key"] == "forecast_accuracy")["today"] + (kp["forecast_accuracy"]["pts"][i] if on("forecast_accuracy") else 0),
           "osa": next(x for x in rfp["kpis"] if x["key"] == "osa")["today"] + (kp["osa"]["pts"][i] if on("osa") else 0),
           "otif": next(x for x in rfp["kpis"] if x["key"] == "otif")["today"] + (kp["otif"]["pts"][i] if on("otif") else 0)}
    return {"levers": levers, "kpi_out": out, "gp_gross": gp_up, "overlap": overlap, "net_gp": net_gp,
            "cash_release": cash, "revenue_uplift": rev_up}


def status(kpi, p50, high):
    need, got50, got_hi = (abs(kpi["target"] - kpi["today"]), abs(p50 - kpi["today"]), abs(high - kpi["today"]))
    if need <= got50 + 1e-9: return "achievable"
    if need <= got_hi + 1e-9: return "stretch"
    return "unrealistic"


def build(rfp, a):
    m = _build(rfp, a)
    m["shown"] = figures.reconcile(m)          # the rounded figures every slide shows; they add up
    return m


def _build(rfp, a):
    funded, dropped, base, cap = scope_investment(rfp, a)
    fids = {c["id"] for c in funded}
    sc = {s: compute(rfp, a, s, fids) for s in SCEN}
    p50 = sc["p50"]
    total = base * (1 + a["contingency_pct"])
    ramp, phase = a["ramp"], a["cost_phasing"]
    run = p50["net_gp"]
    ben = [run * r for r in ramp]
    cost = [total * p for p in phase]
    cum, cum_net = [], 0.0
    for b_, c_ in zip(ben, cost):
        cum_net += b_ - c_
        cum.append(cum_net)
    payback = None   # months, linear within a year
    run_net = 0.0
    for y, (b_, c_) in enumerate(zip(ben, cost)):
        if run_net + (b_ - c_) >= 0 and payback is None:
            frac = 0 if b_ - c_ == 0 else max(0.0, -run_net / (b_ - c_))
            payback = round(12 * (y + frac))
        run_net += b_ - c_
    kpis = []
    for k in rfp["kpis"]:
        o = {s: sc[s]["kpi_out"][k["key"]] for s in SCEN}
        lo, hi = (min(o["low"], o["high"]), max(o["low"], o["high"]))
        kpis.append({**k, "low": o["low"], "p50": o["p50"], "high": o["high"], "range": [lo, hi],
                     "status": status(k, o["p50"], o["high"])})
    funded_pnl = [L for L in p50["levers"] if L["funded"] and L["kind"] not in ("cash", "enabler")]
    first = min((L["ttfb_months"] for L in funded_pnl), default=None)
    return {"levers": p50["levers"], "levers_low": sc["low"]["levers"], "levers_high": sc["high"]["levers"],
            "kpis": kpis, "costs_funded": funded, "costs_dropped": dropped, "invest_base": base,
            "invest_total": total, "invest_cap": cap, "contingency_pct": a["contingency_pct"],
            "run_rate_gross_gp": p50["gp_gross"], "overlap_deduction": p50["overlap"], "run_rate_net_gp": run,
            "revenue_uplift": p50["revenue_uplift"], "cash_release": p50["cash_release"],
            "benefits_by_year": ben, "costs_by_year": cost, "cum_net_by_year": cum,
            "cum_benefit": sum(ben), "net_3yr": sum(ben) - total, "roi_x": (sum(ben) - total) / total if total else None,
            "payback_month": payback, "first_benefit_month": first,
            "net_gp_range": [sc["low"]["net_gp"], sc["high"]["net_gp"]]}
