"""Shown figures: one reconciled set of rounded numbers so that everything on a slide adds up.

Rounding each number on its own breaks the arithmetic a reader checks, e.g. "benefits $20.8M minus investment $7.9M
= $12.8M" (20.75 - 7.92 = 12.83, but 20.8 - 7.9 = 12.9), or year costs 3.6 + 2.8 + 1.6 = 8.0 against a $7.9M total.
Here the headline totals are rounded half-up to one decimal, and the parts are rounded with the largest-remainder
method so they sum exactly to their shown total. Every shown value stays within one rounding step (0.1) of the exact
value; if an identity cannot be met inside that, plain rounding is used and a warning is recorded.

Identities that hold on every slide (all in $M):
  sum(investment items) = base;  base + contingency = investment;  sum(year costs) = investment
  sum(funded lever gross profit) = gross;  gross - overlap = net (Year-3 run rate)
  sum(year benefits) = 3-year benefits;  last year benefit = net
  3-year benefits - investment = cumulative gain = last cumulative position;  ROI = gain / investment
"""
from decimal import ROUND_HALF_UP, Decimal

STEP = 0.1


def r1(x):
    """Round half-up to one decimal (Python's round() sends 4.05 to 4.0)."""
    return float(Decimal(repr(round(x, 9))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _units(x):
    return int(round(x / STEP))


def largest_remainder(values, total):
    """Round values to STEP so that they sum exactly to total (itself on the STEP grid)."""
    if not values:
        return []
    scaled = [round(v / STEP, 9) for v in values]     # 4.05/0.1 is 40.4999...: compare remainders cleanly
    base = [int(s // 1) for s in scaled]
    need = _units(total) - sum(base)
    order = sorted(range(len(values)), key=lambda i: -(scaled[i] - base[i]))
    if need >= 0:
        for i in order[:need]:
            base[i] += 1
    else:                                   # total below the floors: take from the smallest remainders
        for i in list(reversed(order))[:-need]:
            base[i] -= 1
    return [round(b * STEP, 10) for b in base]


def reconcile(m) -> dict:
    """Value model -> the figures every slide shows. Exact values stay in m for the gate and the summary."""
    warn = []

    def close(name, shown, exact):
        if abs(shown - exact) > STEP + 1e-9:
            warn.append(f"{name}: shown {shown} is more than {STEP} from {exact:.3f}")
        return shown

    s = {}
    items = [c["usd_m"] for c in m["costs_funded"]]
    s["invest_base"] = r1(m["invest_base"])
    s["cost_items"] = dict(zip([c["id"] for c in m["costs_funded"]], largest_remainder(items, s["invest_base"])))
    s["invest_total"] = r1(m["invest_total"])
    s["contingency"] = close("contingency", round(s["invest_total"] - s["invest_base"], 10), m["invest_total"] - m["invest_base"])
    s["costs_by_year"] = largest_remainder(m["costs_by_year"], s["invest_total"])

    s["run_rate_net_gp"] = r1(m["run_rate_net_gp"])
    s["run_rate_gross_gp"] = r1(m["run_rate_gross_gp"])
    s["overlap_deduction"] = close("overlap", round(s["run_rate_gross_gp"] - s["run_rate_net_gp"], 10), m["overlap_deduction"])
    pnl = [L for L in m["levers"] if L["funded"] and L["gp"]]
    s["lever_gp"] = dict(zip([L["id"] for L in pnl], largest_remainder([L["gp"] for L in pnl], s["run_rate_gross_gp"])))

    s["net_3yr"] = r1(m["net_3yr"])
    s["cum_benefit"] = close("3-year benefits", round(s["net_3yr"] + s["invest_total"], 10), m["cum_benefit"])
    ben = m["benefits_by_year"]
    if ben and abs(ben[-1] - m["run_rate_net_gp"]) < 1e-9:        # the last year runs at the full run rate
        s["benefits_by_year"] = largest_remainder(ben[:-1], round(s["cum_benefit"] - s["run_rate_net_gp"], 10)) + [s["run_rate_net_gp"]]
    else:
        s["benefits_by_year"] = largest_remainder(ben, s["cum_benefit"])
    cum, run = [], 0.0
    for b, c in zip(s["benefits_by_year"], s["costs_by_year"]):
        run = round(run + b - c, 10)
        cum.append(run)
    s["cum_net_by_year"] = cum
    s["roi_x"] = s["net_3yr"] / s["invest_total"] if s["invest_total"] else None

    for name in ("costs_by_year", "benefits_by_year", "cum_net_by_year"):
        for i, (a, b) in enumerate(zip(s[name], m[name])):
            close(f"{name}[{i}]", a, b)
    for L in pnl:
        close(f"lever {L['id']}", s["lever_gp"][L["id"]], L["gp"])
    if warn:                                # cannot reconcile inside one step: show plain rounding, say so
        s = {**s, "costs_by_year": [r1(x) for x in m["costs_by_year"]], "benefits_by_year": [r1(x) for x in ben],
             "cum_net_by_year": [r1(x) for x in m["cum_net_by_year"]]}
    s["warnings"] = warn
    return s


def shown(m) -> dict:
    """Reconciled figures for a model (saved runs from before this module get them computed on the fly)."""
    if "shown" not in m:
        m["shown"] = reconcile(m)
    return m["shown"]


def identities(s) -> list:
    """Arithmetic that must hold between shown figures; returns the broken ones (empty = adds up)."""
    eq = lambda a, b: abs(a - b) < 1e-6
    out = []
    checks = [
        ("investment items sum to the base", sum(s["cost_items"].values()), s["invest_base"]),
        ("base plus contingency is the investment", s["invest_base"] + s["contingency"], s["invest_total"]),
        ("year costs sum to the investment", sum(s["costs_by_year"]), s["invest_total"]),
        ("funded levers sum to the gross", sum(s["lever_gp"].values()), s["run_rate_gross_gp"]),
        ("gross less overlap is the net run rate", s["run_rate_gross_gp"] - s["overlap_deduction"], s["run_rate_net_gp"]),
        ("year benefits sum to the 3-year benefits", sum(s["benefits_by_year"]), s["cum_benefit"]),
        ("3-year benefits less investment is the cumulative gain", s["cum_benefit"] - s["invest_total"], s["net_3yr"]),
        ("last cumulative position is the cumulative gain", s["cum_net_by_year"][-1] if s["cum_net_by_year"] else s["net_3yr"], s["net_3yr"]),
    ]
    for name, a, b in checks:
        if not eq(a, b):
            out.append(f"{name}: {a:.2f} vs {b:.2f}")
    return out
