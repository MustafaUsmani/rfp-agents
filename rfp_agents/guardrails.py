"""Deterministic guardrails. These run alongside the LLM critics and cannot be talked round.

Violation = {rule, severity: blocker|major|minor, slide, detail}"""
import re

NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
OVERPROMISE = re.compile(r"\bguarantee[sd]?\b|\bwill (definitely|certainly|surely)\b|\b100\s?%|\beliminat(e|es|ed|ing)\b|"
                         r"\bzero (waste|stockouts?)\b|\brisk[- ]free\b|\bno risk\b", re.I)
SCOPE_CREEP = re.compile(r"replac(e|es|ing|ement of)\s+(the\s+|your\s+|our\s+)?(erp|pos)\b|\bnew (erp|pos)\b|e-?commerce|"
                         r"loyalty (app|programme|program)|\bnew stores?\b|acquisition|\bm&a\b", re.I)
NEGATION = re.compile(r"\b(no|not|without|never|avoid|rather than|out of scope)\b", re.I)


def numbers(text: str):
    out = []
    for m in NUM.finditer(text):
        s = m.group().replace(",", "")
        try:
            v = float(s)
        except ValueError:
            continue
        tail = text[m.end():m.end() + 2]
        head = text[max(0, m.start() - 1):m.start()]
        small_plain = v == int(v) and v <= 12 and not tail.strip().startswith(("%", "M", "pt")) and head != "$"
        if not small_plain:
            out.append(v)
    return out


GLOBAL_SLIDES = ("exec", "next", "summary", "decision")   # summary slides may cite numbers from anywhere in the deck


def allowed_numbers(ctx, slide=None) -> list:
    """Numbers an LLM-written sentence may use: RFP figures plus this slide's own facts
    (summary slides: every slide's facts). Tight pools stop a model reusing a number out of context."""
    pool = numbers(str(ctx.rfp.get("kpis")) + str(ctx.rfp.get("profile")) + str(ctx.rfp.get("constraints")))
    for s in ctx.slides:
        if slide is not None and slide["key"] not in GLOBAL_SLIDES and s["id"] != slide["id"]:
            continue
        for f in s.get("right", []):
            pool += numbers(f["text"])
        for row in s.get("table", []) or []:
            for cell in row:
                pool += numbers(str(cell))
        for vals in (s.get("chart") or {}).get("series", {}).values():
            pool += [float(x) for x in vals]
    return pool


def ungrounded(text: str, pool) -> list:
    bad = []
    for v in numbers(text):
        if not any(abs(v - p) <= max(0.051, 0.005 * abs(p)) for p in pool):
            bad.append(v)
    return bad


INVENTED_CITE = re.compile(r"\((source|fact|per)\b[^)]*\)|\bsource:|\bF\d{1,2}\b")   # invented citations or leaked fact labels


def banned_phrases(text: str) -> list:
    hits = [m.group() for m in OVERPROMISE.finditer(text)] + [m.group() for m in INVENTED_CITE.finditer(text)]
    for sent in re.split(r"[.;\n]", text):
        if SCOPE_CREEP.search(sent) and not NEGATION.search(sent):
            hits.append(SCOPE_CREEP.search(sent).group())
    return hits


CLAIM = re.compile(r"\b(hit|hits|achieve|achieves|reach|reaches|deliver|delivers|meet|meets|attain)\b[^.;]{0,40}?(\$?\d[\d,]*(?:\.\d+)?)", re.I)


def overclaims(ctx, text: str) -> list:
    """Honesty check: claiming to hit an RFP target that the value model rates stretch/unrealistic."""
    bad_targets = [k for k in ctx.model.get("kpis", []) if k["status"] != "achievable"]
    hits = []
    for m in CLAIM.finditer(text):
        v = float(m.group(2).lstrip("$").replace(",", ""))
        for k in bad_targets:
            if abs(v - k["target"]) < 1e-6:
                hits.append(f"claims to {m.group(1)} {k['name']} target {k['target']} rated {k['status']}")
    return hits


def check_model(rfp, m) -> list:
    v = []
    cap = next((c for c in rfp["constraints"] if c["check"] == "max_investment"), None)
    if cap and m["invest_total"] > cap["max_investment_usd_m"] + 1e-9:
        v.append(dict(rule="max_investment", severity="blocker", slide=None,
                      detail=f"Investment {m['invest_total']:.2f}M exceeds cap {cap['max_investment_usd_m']}M"))
    win = next((c for c in rfp["constraints"] if c["check"] == "benefit_window"), None)
    if win and (m["first_benefit_month"] is None or m["first_benefit_month"] > win["benefits_within_months"]):
        v.append(dict(rule="benefit_window", severity="blocker", slide=None,
                      detail=f"First measurable benefit at month {m['first_benefit_month']}, limit {win['benefits_within_months']}"))
    lines = [L["pnl_line"] for L in m["levers"] if L["funded"] and (L["gp"] or L["revenue"]) and L["kind"] != "cash"]
    if len(lines) != len(set(lines)):
        v.append(dict(rule="no_double_count", severity="blocker", slide=None, detail="Two levers share one P&L line"))
    if any(L["kind"] == "cash" and L["gp"] for L in m["levers"]):
        v.append(dict(rule="no_double_count", severity="blocker", slide=None, detail="Cash release counted as P&L benefit"))
    recon = sum(L["gp"] for L in m["levers"]) - m["overlap_deduction"]
    if abs(recon - m["run_rate_net_gp"]) > 1e-6:
        v.append(dict(rule="no_double_count", severity="blocker", slide=None, detail="Lever sum does not reconcile to net benefit"))
    if any(c["check"] == "no_hardware" for c in rfp["constraints"]) and any(c["hardware"] for c in m["costs_funded"]):
        v.append(dict(rule="no_hardware", severity="blocker", slide=None, detail="Hardware item funded"))
    return v


def check_slides(ctx) -> list:
    v = []
    req_ids = set(ctx.req_ids())
    n, lim = len(ctx.slides), ctx.rfp["deliverable"]
    from . import wording
    names = wording.id_names(ctx)
    if not lim["min_slides"] <= n <= lim["max_slides"]:
        v.append(dict(rule="slide_count", severity="blocker", slide=None, detail=f"{n} slides, need {lim['min_slides']}-{lim['max_slides']}"))
    for s in ctx.slides:
        sid = s["id"]
        pool = allowed_numbers(ctx, s)
        llm_text = " ".join([s.get("title", "")] + s.get("left", []))
        # rule-written slides compute their numbers (e.g. gaps) from the model, so only LLM text is grounding-checked
        for x in ([] if s.get("generated_by") == "rule" else ungrounded(llm_text, pool)):
            v.append(dict(rule="ungrounded_number", severity="major", slide=sid, detail=f"{x} not found in evidence or model"))
        for p in banned_phrases(llm_text + " " + " ".join(f["text"] for f in s.get("right", []))):
            v.append(dict(rule="overpromise_or_scope_creep", severity="blocker", slide=sid, detail=p))
        for p in overclaims(ctx, llm_text):
            v.append(dict(rule="overclaim_target", severity="blocker", slide=sid, detail=p))
        if not s.get("req_ids"):
            v.append(dict(rule="traceability", severity="major", slide=sid, detail="slide cites no requirement"))
        for r in s.get("req_ids", []):
            if r not in req_ids:
                v.append(dict(rule="traceability", severity="major", slide=sid, detail=f"unknown requirement {r}"))
        for e in s.get("ev_ids", []):
            if e not in ctx.evidence:
                v.append(dict(rule="traceability", severity="major", slide=sid, detail=f"unknown evidence {e}"))
        if not s.get("ev_ids") and s["key"] not in GLOBAL_SLIDES:
            v.append(dict(rule="traceability", severity="major", slide=sid, detail="slide cites no evidence"))
        # wording: so-what titles, hypotheses as hypotheses, no invented scope claims, timings as in the facts, names not ids
        bullets = [] if s.get("generated_by") == "fallback" else s.get("left", [])
        for p in wording.slide_text_problems(ctx, s, s.get("title", ""), bullets, names):
            v.append(dict(rule="wording", severity="minor" if p.startswith("title has") else "major", slide=sid, detail=p))
        if len(s.get("left", [])) > 4 or len(s.get("right", [])) > 7:
            v.append(dict(rule="density", severity="minor", slide=sid, detail="too many bullets"))
    covered = {r for s in ctx.slides for r in s.get("req_ids", [])}
    for r in req_ids - covered:
        v.append(dict(rule="requirement_coverage", severity="major", slide=None, detail=f"requirement {r} not covered by any slide"))
    return v


# --- arithmetic: everything a reader can add up must add up ----------------------------------------
_AMT = r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(?:M|m|million)?"
_W = r"(?:\s+[A-Za-z][\w-]*){0,3}"
EQUATION = re.compile(_AMT + _W + r"\s+(minus|less|plus|[-−+])" + _W + r"\s+" + _AMT + _W
                      + r"\s*(?:=|equals|leaves|leaving|gives|giving|makes|making)\s*" + _AMT)
ROI = re.compile(r"\bROI\b(?:\s+of)?\s+(\d+(?:\.\d+)?)\s?x", re.I)


def equation_errors(text: str, shown=None) -> list:
    """Sums and differences written out in text ('$20.7M minus $7.9M = $12.8M') and the ROI quoted."""
    out = []
    for m in EQUATION.finditer(text):
        a, op, b, c = float(m.group(1).replace(",", "")), m.group(2), float(m.group(3).replace(",", "")), float(m.group(4).replace(",", ""))
        want = a + b if op in ("plus", "+") else a - b
        if abs(want - c) > 0.051:
            out.append(f"'{m.group(0)}' does not add up ({want:.1f})")
    if shown and shown.get("invest_total"):
        roi = shown["net_3yr"] / shown["invest_total"]
        for m in ROI.finditer(text):
            if abs(float(m.group(1)) - roi) > 0.051:
                out.append(f"ROI {m.group(1)}x but gain / investment = {shown['net_3yr']:.1f} / {shown['invest_total']:.1f} = {roi:.1f}x")
    return out


def _cell_num(x):
    try:
        return float(str(x).replace("$", "").replace("M", "").replace(",", "").strip())
    except ValueError:
        return None


def check_arithmetic(ctx) -> list:
    from .figures import identities, shown
    S = shown(ctx.model)
    v = [dict(rule="arithmetic", severity="blocker", slide=None, detail=d) for d in identities(S)]
    v += [dict(rule="arithmetic", severity="minor", slide=None, detail=f"rounding: {w}") for w in S.get("warnings", [])]
    for s in ctx.slides:
        texts = [s.get("title", "")] + s.get("left", []) + [f["text"] for f in s.get("right", [])]
        texts += [" ".join(map(str, r)) for r in (s.get("table") or [])]
        for d in equation_errors(" | ".join(texts), S):
            v.append(dict(rule="arithmetic", severity="major", slide=s["id"], detail=d))
        rows = s.get("table") or []
        lab = {str(r[0]).lower(): r for r in rows[1:]}
        sub, cont, tot = (next((r for k, r in lab.items() if k.startswith(p)), None) for p in ("funded items subtotal", "contingency", "total investment"))
        if sub and tot:
            items = [_cell_num(r[1]) for r in rows[1:] if len(r) > 2 and r[2] == "Funded"]
            if abs(sum(x for x in items if x is not None) - _cell_num(sub[1])) > 1e-6:
                v.append(dict(rule="arithmetic", severity="blocker", slide=s["id"], detail="cost items do not sum to the subtotal"))
            if cont and abs(_cell_num(sub[1]) + _cell_num(cont[1]) - _cell_num(tot[1])) > 1e-6:
                v.append(dict(rule="arithmetic", severity="blocker", slide=s["id"], detail="subtotal plus contingency is not the total"))
        ch = s.get("chart") or {}
        ser = ch.get("series", {})
        if ch.get("type") == "benefit_vs_investment":
            b, c = list(ser.values())[:2]
            if abs(sum(b) - S["cum_benefit"]) > 1e-6 or abs(sum(c) - S["invest_total"]) > 1e-6:
                v.append(dict(rule="arithmetic", severity="blocker", slide=s["id"], detail="chart years do not sum to the totals in the text"))
        if ch.get("type") == "cumulative_position":
            last = list(ser.values())[0][-1]
            if abs(last - S["net_3yr"]) > 1e-6:
                v.append(dict(rule="arithmetic", severity="blocker", slide=s["id"], detail="cumulative chart does not end at the stated gain"))
    return v


def run_all(ctx) -> list:
    return check_model(ctx.rfp, ctx.model) + check_slides(ctx) + check_arithmetic(ctx)


# --- terminology normaliser -------------------------------------------------------------------
# "net benefit" is ambiguous: the deck has an ANNUAL Year-3 uplift and a CUMULATIVE 3-year gain.
# The number in the sentence tells us which one is meant, so the wording is rewritten from it.
_H = r"[-‐‑‒–\s]"
_NET = re.compile(rf"(?:(?:3|three){_H}*year{_H}+)?(?:cumulative{_H}+)?(?:annual{_H}+|run{_H}*rate{_H}+)?net{_H}+(?:benefits?|returns?|gains?)", re.I)


def normalise_terms(text: str, model: dict) -> str:
    if not model or not _NET.search(text):
        return text
    vals = numbers(text)
    near = lambda x: any(abs(v - round(x, 1)) < 0.051 for v in vals)
    if near(model["net_3yr"]):
        return _NET.sub("cumulative 3-year gain", text)
    if near(model["run_rate_net_gp"]):
        return _NET.sub("annual gross-profit uplift", text)
    return text
