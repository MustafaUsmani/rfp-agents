"""Agent 2: Strategy & Storyboarding.
1. Plans the storyline itself (LLM): number of slides, order, one message per slide, which requirements,
   facts and visual each slide uses. Code validates the plan (storyline.validate, the plan gate) and the
   Engagement Lead critiques it before any slide is written.
2. Writes action titles and the 'our view' column per slide from deterministic facts (LLM, checked)."""
import json

from .. import facts, guardrails, storyline, wording

SYSTEM = ("You are a strategy consultant writing for a CEO. Write crisp action titles and bullets. "
          "Use ONLY numbers that appear in the FACTS, with the same meaning. Do not invent sources, citations, competitors or claims. "
          "Never promise outcomes; use words like 'can', 'targets', 'expected'. "
          "A title is a so-what sentence (max 14 words), never an instruction such as 'Present...' or 'Define...'. "
          "Bullets interpret the facts; never copy a fact. Use names, never internal ids (K3, I4, BM-1). "
          "Root causes are hypotheses: word them as 'likely' or 'to be tested'. "
          "Keep every timing exactly as the facts give it. Never state what is in or out of scope unless the facts say it. "
          "Reply with ONE JSON object.")

VERIFY = ("You are a strict fact-checker. Compare each statement with the FACTS only. A statement is unfaithful if it "
          "reverses a meaning (e.g. says a removed item is the focus, says Horizon leads when it lags, calls gross 'net', "
          "turns a benchmark into a Horizon result or target, or attaches a number to a different metric). "
          "Opinions and recommendations without numbers are faithful unless they contradict the FACTS. Reply with ONE JSON object.")

PLANNER = ("You are the engagement manager planning a CEO deck that answers an RFP. You decide how many slides, their order, "
           "the single message each slide must prove, and which facts and visual it shows. You never write numbers: "
           "you reference fact ids, and code fills in the numbers. Every element the RFP scope lists (e.g. roadmap, "
           "risks, governance) must be shown by some slide's facts or visual. Purposes describe what a slide proves; "
           "root causes are hypotheses to test, not findings. Reply with ONE JSON object.")

FALLBACK_LEFT = {"exec": ["Horizon can capture a risk-adjusted share of the target inside the investment cap.", "Some RFP targets exceed benchmark ceilings and are flagged."]}


def _vis_kpis(ctx, s):
    ids = (s.get("visual") or {}).get("kpis")
    return [k for k in ctx.model["kpis"] if not ids or k["id"] in ids]


def _rule_benchmarks(ctx, s):
    left, behind, n = [], 0, 0
    for k in _vis_kpis(ctx, s):
        bms = storyline.kpi_benchmarks(ctx, k["key"])
        if not bms:
            continue
        e, n = ctx.evidence[bms[0]], n + 1
        gap = (k["today"] - e["high"]) if k["lower_is_better"] else (e["low"] - k["today"])
        behind += gap > 0
        left.append(f"{k['name']}: {k['today']:g}{k['unit']} vs {e['low']:g}-{e['high']:g}{e.get('unit', '')} for leaders, "
                    + (f"{gap:g} pts behind the leader range" if gap > 0 else "within the leader range"))
    left.append("These gaps likely share root causes, to be tested; benchmarks are illustrative until verified")
    title = (f"Horizon trails leaders on {behind} of {n} operational benchmarks" if behind
             else "Horizon is within the leader range on its core benchmarks")
    return title, left


def _rule_realism(ctx, s):
    ks = _vis_kpis(ctx, s)
    by = {st: [k["name"] for k in ks if k["status"] == st] for st in ("achievable", "stretch", "unrealistic")}
    nu, ns = len(by["unrealistic"]), len(by["stretch"])
    title = (f"{nu} of {len(ks)} targets {'is' if nu == 1 else 'are'} not realistic in 3 years; "
             f"{ns} {'is' if ns == 1 else 'are'} stretch")
    left = []
    if by["unrealistic"]: left.append("Not realistic: " + ", ".join(by["unrealistic"]))
    if by["stretch"]: left.append("Stretch, at the top of the benchmark range: " + ", ".join(by["stretch"]))
    if by["achievable"]: left.append("Achievable: " + ", ".join(by["achievable"]))
    left.append("We recommend the board commits to the realistic column and treats the RFP targets as upside")
    return title, left


def _rule_constraints(ctx, s=None):
    cons = ctx.rfp["constraints"]
    broken = guardrails.check_model(ctx.rfp, ctx.model)
    title = (f"The plan meets all {len(cons)} hard constraints" if not broken
             else f"The plan breaks {len(broken)} hard constraint(s) and needs rework")
    dropped = [c["name"].split(" (")[0] for c in ctx.model["costs_dropped"]]
    left = [("Removed to stay inside the envelope: " + ", ".join(dropped)) if dropped
            else "Every investment item fits inside the cap; nothing was removed",
            "An availability floor at today's level is a stop-the-line gate for any stock cut",
            "Each benefit is counted on one P&L line; cash release is reported separately"]
    return title, left


# Slides whose message is a strict logical judgement are written by rules, not the LLM (8B models invert these).
# Planned decks: chosen by the slide's visual. Legacy decks (fixed PLAN): chosen by slide key.
RULE_VISUALS = {"benchmark_table": _rule_benchmarks, "kpi_table": _rule_realism, "constraint_table": _rule_constraints}
RULE_SLIDES = {"benchmarks": _rule_benchmarks, "realism": _rule_realism, "constraints": _rule_constraints}


def rule_writer(s):
    if "fact_refs" in s:
        return RULE_VISUALS.get((s.get("visual") or {}).get("type"))
    return RULE_SLIDES.get(s["key"])


def _fact_ids(raw) -> list:
    """Accept [1, 2], ["F1", "2"] or a single value; ignore anything else."""
    raw = raw if isinstance(raw, list) else [raw]
    return [int(str(i).strip().lstrip("Ff")) for i in raw
            if not isinstance(i, bool) and str(i).strip().lstrip("Ff").isdigit()]


class StrategyAgent:
    name = "strategy"

    def __init__(self, llm):
        self.llm = llm

    # 1. storyline planning (LLM proposes, code validates, Lead critiques) ---------------------------
    def _plan_prompt(self, ctx, problems=None, critique=None, previous=None):
        lim, c = ctx.rfp["deliverable"], ctx.mcp_context
        cat = storyline.catalogue(ctx)
        reqs = "\n".join(f"{r['id']} ({r['type']}): {r['text']}" for r in ctx.requirements)
        facts_menu = "\n".join(f"{k}: {v['text'][:170]}" for k, v in cat.items())
        vis = "\n".join(f"{k}: {v}" for k, v in storyline.VISUALS.items())
        kpis = ", ".join(f"{k['id']}={k['name']} ({k['unit']})" for k in ctx.model["kpis"])
        fb = ""
        if previous:
            fb += "\nYOUR PREVIOUS PLAN:\n" + json.dumps(previous)[:6000]
        if problems:
            fb += "\nTHE PLAN GATE REJECTED IT; FIX ALL OF THESE:\n" + "\n".join(f"- {p}" for p in problems)
        if critique:
            fb += "\nTHE ENGAGEMENT PARTNER REVIEWED IT; ADDRESS THESE:\n" + "\n".join(f"- slide {i['slide']}: {i['problem']} Fix: {i['fix']}" for i in critique)
        return f"""Plan the storyline for this RFP response.
CLIENT: {ctx.rfp.get('client')}. {ctx.rfp.get('summary', '')}
CEO priorities: {c.get('client', {}).get('ceo_priorities')}. CEO style: {c.get('client', {}).get('ceo_style')}
REQUIREMENTS (every id must be covered by at least one slide; showing a KPI-, CON-, LEVER- or COST- fact covers its requirement):
{reqs}
FACTS you may show (reference ids only; the right-hand column prints these texts):
{facts_menu}
VISUALS (one per slide; KPI ids: {kpis}):
{vis}
RULES:
- Between {lim['min_slides']} and {lim['max_slides']} slides: choose the number the story needs, not the maximum.
- Slide 1 role "summary" (answer first). Last slide role "decision". Others "analysis".
- One message per slide, stated as the purpose (what the slide must prove, max 25 words). 2-6 facts per slide.
- Pick the visual that best proves the message; use each visual at most once.{fb}
JSON: {{"slides":[{{"role":"summary","purpose":"...","req_ids":["S1"],"facts":["MODEL-ASK","KPI-K2"],"visual":{{"type":"none"}}}},
{{"role":"analysis","purpose":"...","req_ids":[],"facts":["RC-1"],"visual":{{"type":"kpi_gap","kpis":["K6","K7"]}}}}]}}"""

    def plan(self, ctx, critique=None, tries=3):
        """Propose a storyline; retry with the plan gate's problems; fall back to the default storyline."""
        prev = ctx.storyline.get("raw") if critique else None
        problems, attempts = None, []
        for n in range(1, tries + 1):
            try:
                raw = self.llm.json(PLANNER, self._plan_prompt(ctx, problems, critique, prev))
            except Exception as e:                       # transient LLM/JSON failure: use the remaining tries
                attempts.append({"attempt": n, "error": str(e)[:200]}); continue
            slides, problems, notes = storyline.validate(ctx, raw)
            attempts.append({"attempt": n, "slides": len(slides), "problems": problems, "notes": notes})
            if not problems:
                ctx.storyline = {"source": "llm" if not critique else "llm-revised", "raw": raw, "plan": slides,
                                 "attempts": ctx.storyline.get("attempts", []) + attempts, "critique": ctx.storyline.get("critique", [])}
                ctx.handoff("strategy", "lead", "storyline_plan", f"{len(slides)} slides planned by the model (attempt {n})")
                return True
            prev = raw
        if critique and ctx.storyline.get("plan"):     # keep the earlier valid plan rather than a worse one
            ctx.storyline["attempts"] += attempts
            ctx.handoff("strategy", "lead", "storyline_plan", "revision failed the plan gate; kept the previous valid plan")
            return False
        slides, problems, _ = storyline.validate(ctx, storyline.default_plan(ctx))
        ctx.storyline = {"source": "fallback", "plan": slides, "attempts": attempts, "fallback_problems": problems, "critique": []}
        ctx.handoff("strategy", "lead", "storyline_plan", f"model plan failed the plan gate {len(attempts)}x; default storyline used")
        return False

    def build_from_plan(self, ctx):
        ctx.slides = []
        for i, p in enumerate(ctx.storyline["plan"], 1):
            ctx.slides.append({"id": f"s{i}", "key": p["role"], "role": p["role"], "purpose": p["purpose"],
                               "title": p["purpose"].split(":")[0][:120], "left": [], "right": [], "table": None, "chart": None,
                               "fact_refs": p["facts"], "visual": p["visual"], "req_ids": p["req_ids"], "ev_ids": [], "feedback": []})
        self.refresh_facts(ctx)

    def refresh_facts(self, ctx):
        cat = storyline.catalogue(ctx) if any("fact_refs" in s for s in ctx.slides) else {}
        for s in ctx.slides:
            if "fact_refs" in s:                           # planned deck: resolve references
                refs = list(s["fact_refs"])
                if any(r.startswith("GAP-") for r in refs) and ctx.data_gaps:
                    refs.append(f"GAP-{len(ctx.data_gaps)}")      # newest data gap from Research reaches the slide
                refs = list(dict.fromkeys(r for r in refs if r in cat))[:7]
                F = [dict(cat[r], ref=r) for r in refs]
                table, chart, vev, _ = storyline.build_visual(ctx, s["visual"])
                ev = [e for f in F for e in f["ev"]] + vev
            else:                                          # legacy deck (fixed plan, v1-v4)
                F, table, chart = facts.build(ctx, s["key"])
                ev = [e for f in F for e in f["ev"]]
                if s["key"] == "realism": ev += [f"RFP-{k['id']}" for k in ctx.model["kpis"]]
                if s["key"] == "constraints": ev += ["MODEL-COST", "MODEL-ROI"]
            s["right"], s["table"], s["chart"] = F, table, chart
            s["ev_ids"] = [e for e in dict.fromkeys(ev) if e in ctx.evidence]
            if s["key"] in ("exec", "next"): s["ev_ids"] = []      # legacy summary slides cite via other slides
            # keep LLM wording consistent with the fact labels (annual uplift vs cumulative gain)
            names = wording.id_names(ctx)
            s["title"] = wording.humanize_ids(guardrails.normalise_terms(s["title"], ctx.model), names)
            s["left"] = [wording.humanize_ids(guardrails.normalise_terms(t, ctx.model), names) for t in s["left"]]

    # LLM writing -------------------------------------------------------------------------------
    def write_slide(self, ctx, s, feedback=None):
        rule = rule_writer(s)
        if rule:                                            # deterministic so-what, recomputed from the model
            s["title"], s["left"] = rule(ctx, s)
            s["generated_by"] = "rule"
            return
        pool = guardrails.allowed_numbers(ctx, s)          # title may use any number on this slide
        facts_txt = "\n".join(f"F{i}: {f['text']}" for i, f in enumerate(s["right"], 1)) or "(table slide)"
        table_nums = [n for row in (s["table"] or []) for c in row for n in guardrails.numbers(str(c))]
        if s.get("chart"):                                   # the chart is on the slide too: describe it and allow its numbers
            ch = s["chart"]
            facts_txt += "\nCHART (" +", ".join(ch["categories"]) + "): " + "; ".join(f"{k} = {v}" for k, v in ch["series"].items())
            table_nums += [float(x) for v in ch["series"].values() for x in v]
        if s.get("table"):
            facts_txt += "\nTABLE: " +" / ".join(" | ".join(map(str, r)) for r in s["table"][:9])
        extra = ""
        q = [q for t in ctx.issue_tree if t["scope_id"] in s["req_ids"] for q in t["questions"]]
        if q and s.get("role", "analysis") == "analysis" and len(q) <= 6:
            extra = "Questions this slide answers: " + " | ".join(q)
        rules = "\n".join(f"- {r}" for r in ctx.mcp_context.get("house_rules", []))
        fb = ("\nFIX THESE ISSUES FROM REVIEW:\n" + "\n".join(f"- {x}" for x in feedback)) if feedback else ""
        user = f"""Slide purpose: {s['purpose']}
FACTS (the right column shows these):\n{facts_txt}\n{extra}
House rules:\n{rules}{fb}
Rules for numbers: a bullet may only use numbers from the facts it cites, with the SAME meaning
(a waste benchmark is not an inventory target; gross is not net; a benchmark is not a Horizon target).
Example of a good bullet (a so-what, not a restatement): "Start where stockouts and waste interact, in fresh, so one forecast fix pays twice."
Write: "title" (one sentence stating the so-what, max 14 words) and "left" (3 bullets, max 22 words each, each citing the fact numbers it relies on; [] if it uses no numbers).
JSON: {{"title":"...","left":[{{"text":"...","facts":[1]}},{{"text":"...","facts":[]}}]}}"""

        def bullet_pool(b):
            cited = [s["right"][i - 1] for i in b["facts"] if 1 <= i <= len(s["right"])]
            return [n for f in cited for n in guardrails.numbers(f["text"])] + table_nums

        names = wording.id_names(ctx)
        facts_list = [f["text"] for f in s["right"]]

        def problems_of(text, p, title=False):
            out = []
            if title:
                out += wording.title_problems(text, s.get("purpose", ""))
            elif wording.restates(text, facts_list):
                out.append(f"'{text[:40]}...' restates a fact; give the so-what instead")
            out += wording.hypothesis_problems([text], s) + wording.scope_claim_problems([text], ctx, s)
            out += wording.duration_problems([text], facts_list)
            if wording.id_leaks(text, names):
                out.append(f"'{text[:40]}...' uses internal ids {wording.id_leaks(text, names)}; use names")
            bad = guardrails.ungrounded(text, p)
            if bad: out.append(f"'{text[:40]}...' uses numbers {bad} not in the facts it cites; "
                               "copy numbers exactly as the facts give them, never add up or compute new ones")
            bp = guardrails.banned_phrases(text) + guardrails.overclaims(ctx, text)
            if bp: out.append(f"banned wording: {bp}")
            return out

        problems, best = [], []
        for _ in range(3):
            try:
                out = self.llm.json(SYSTEM, user + ("\nPrevious attempt rejected: " + "; ".join(problems) if problems else ""))
            except Exception as e:                    # LLM unavailable or malformed: fall back
                problems = [str(e)]
                break
            title = wording.humanize_ids(str(out.get("title", "")).strip(), names)
            left = []
            for b in out.get("left", [])[:4]:
                if isinstance(b, str):                 # tolerate plain strings: they may then use no numbers
                    b = {"text": b, "facts": []}
                if isinstance(b, dict) and str(b.get("text", "")).strip():
                    left.append({"text": wording.humanize_ids(str(b["text"]).strip(), names), "facts": _fact_ids(b.get("facts", []))})
            problems = problems_of(title, pool, title=True) if title else ["missing title"]
            good = []
            for b in left:
                pb = problems_of(b["text"], bullet_pool(b))
                problems += pb
                if not pb: good.append(b)
            if title and left and not problems:
                problems = self.verify(s, facts_txt, title, left)     # LLM faithfulness check (claim vs facts)
                good = [b for b in left if not any(p.startswith(f"'{b['text'][:40]}") for p in problems)]
            if title and left and not problems:
                s["title"], s["left"], s["left_facts"], s["generated_by"] = title, [b["text"] for b in left], [b["facts"] for b in left], "llm"
                return
            # keep only clean bullets so the final attempt still degrades gracefully
            title_ok = title and not problems_of(title, pool, title=True) and not any(p.startswith(f"'{title[:40]}") for p in problems)
            if title_ok and good:
                s["title"], s["left"], s["left_facts"], s["generated_by"] = title, [b["text"] for b in good], [b["facts"] for b in good], "llm-filtered"
                return
            if len(good) >= len(best):
                best = good
        if best:                                       # clean bullets but no clean title: keep the bullets
            s["left"], s["left_facts"], s["generated_by"] = [b["text"] for b in best], [b["facts"] for b in best], "llm-filtered"
        elif not s["left"]:                            # deterministic fallback
            s["left"] = FALLBACK_LEFT.get(s["key"], [f["text"] for f in s["right"][:2]] or [s["purpose"]])
            s["generated_by"] = "fallback"
        if problems_of(s["title"], pool, title=True):  # never leave the planner's instruction or a bad title on the slide
            s["title"] = self.title_only(s, problems_of, pool, names) or s["title"]

    def title_only(self, s, problems_of, pool, names):
        """Last resort: one short call for a title with no numbers, checked like any title."""
        try:
            view = " / ".join(s["left"])
            out = self.llm.json(SYSTEM, f"Slide purpose: {s['purpose']}\nOur view: {view}\n"
                                        "Write the action title: one so-what sentence, max 12 words, NO numbers, not an instruction. "
                                        'JSON: {"title":"..."}')
        except Exception:
            return None
        t = wording.humanize_ids(str(out.get("title", "")).strip(), names)
        return t if t and not problems_of(t, pool, title=True) else None

    def verify(self, s, facts_txt, title, left):
        """Second-pass self-check: small models judge faithfulness far better than they write it."""
        stmts = [title] + [b["text"] for b in left]
        try:
            numbered = "\n".join(f"{i}: {t}" for i, t in enumerate(stmts))
            out = self.llm.json(VERIFY, f"FACTS:\n{facts_txt}\nSTATEMENTS:\n{numbered}\n"
                                        'JSON: {"checks":[{"i":0,"faithful":true,"reason":""}]}')
        except Exception:
            return []                                   # verifier unavailable: deterministic checks still apply
        problems = []
        for c in out.get("checks", []):
            i = c.get("i")
            if isinstance(i, int) and 0 <= i < len(stmts) and c.get("faithful") is False:
                problems.append(f"'{stmts[i][:40]}...' is unfaithful to the facts: {str(c.get('reason', ''))[:120]}")
        s.setdefault("verifier_rejections", []).extend(problems)
        return problems

    def run(self, ctx):
        if not ctx.storyline.get("plan"):
            self.plan(ctx)
        self.build_from_plan(ctx)
        for s in ctx.slides:
            self.write_slide(ctx, s)
        ctx.handoff("strategy", "lead", "storyline", f"{len(ctx.slides)} slides drafted ({sum(1 for s in ctx.slides if s['generated_by']=='llm')} clean LLM drafts)")

    def revise(self, ctx, issues_by_slide: dict, round_no):
        self.refresh_facts(ctx)
        for sid, items in issues_by_slide.items():
            s = next((x for x in ctx.slides if x["id"] == sid), None)
            if s:
                s["feedback"] = items
                self.write_slide(ctx, s, feedback=items)
        ctx.handoff("strategy", "lead", "revised_storyline", f"revised {sorted(issues_by_slide)}", round_no)
