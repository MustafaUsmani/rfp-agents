"""Agent 3: Engagement Lead & QA.
Pulls standards and client context through MCP templates, critiques the deck as Partner and as client CEO,
combines that with deterministic guardrails and decides whether the quality gate passes."""
import re
from statistics import mean

from .. import guardrails, storyline

SYSTEM = ("You are a demanding reviewer. Judge ONLY what is written. Be concrete: name the slide id and the fix. "
          "Reply with ONE JSON object.")


MATH_CLAIM = re.compile(r"\b(sum|sums|summing|adds? up|add up|subtotal|totals?|arithmetic|math|calculation)\b[^.]*\d"
                        r"|\d[\d.]*\s*(?:\+\s*\d[\d.]*\s*){2,}|\bis \$?\d[\d.,]*\w*,? not \$?\d", re.I)


def _flat(t):
    return re.sub(r"\s+", " ", str(t).lower()).strip()


class LeadAgent:
    name = "lead"

    def __init__(self, llm, mcp):
        self.llm, self.mcp = llm, mcp

    def prepare(self, ctx):
        """Kick-off: fetch standards + client context via MCP and brief the other agents."""
        c = ctx.mcp_context
        pb = self.mcp.call("engagement", "get_playbook")
        c["house_rules"], c["red_lines"] = pb["house_rules"], pb["red_lines"]
        c["rubric"] = self.mcp.call("engagement", "get_qa_rubric")
        c["policy"] = self.mcp.call("engagement", "get_gate_policy")
        c["past"] = self.mcp.call("engagement", "search_past_engagements")
        c["client"] = self.mcp.call("lead", "get_client_profile")
        c["stakeholders"] = self.mcp.call("lead", "get_stakeholders")
        c["partner"] = self.mcp.call("lead", "get_partner_profile")
        ctx.handoff("lead", "research+strategy", "brief",
                    f"house rules ({len(c['house_rules'])}), red lines, CEO profile and gate policy loaded via MCP")

    def _deck_text(self, ctx):
        out = []
        for s in ctx.slides:
            right = " | ".join(f["text"][:150] for f in s["right"])
            out.append(f"[{s['id']}] {s['title']}\n  VIEW: {' / '.join(s['left'])}\n  EVIDENCE: {right}"
                       + ("\n  TABLE: " + "; ".join(" ".join(map(str, r)) for r in s["table"][:10]) if s["table"] else ""))
        return "\n".join(out)

    def _persona(self, ctx, who):
        c = ctx.mcp_context
        dims = list(c["rubric"]["dimensions"])
        if who == "partner":
            role = (f"You are the engagement PARTNER. Pet peeves: {c['partner']['pet_peeves']}. Questions you ask: {c['partner']['asks']}. "
                    f"House rules: {c['house_rules']}. Red lines: {c['red_lines']}.")
        else:
            role = (f"You are the client CEO. Priorities: {c['client']['ceo_priorities']}. Red lines: {c['client']['ceo_red_lines']}. "
                    f"Style: {c['client']['ceo_style']}. CFO cares about: {c['stakeholders'][0]['cares_about']}. "
                    f"Lessons from similar work: {[p['lesson'] for p in c['past']]}.")
        rubric = "\n".join(f"- {k}: {v}" for k, v in c["rubric"]["dimensions"].items())
        valid_ids = [s["id"] for s in ctx.slides]
        try:
            out = self._ask(SYSTEM + " " + role, f"""Review this deck draft. Score 1-5 on each dimension ({c['rubric']['scale']}):\n{rubric}
Check that every number in VIEW keeps the meaning it has in EVIDENCE (e.g. gross vs net, benchmark vs Horizon target, waste vs inventory); a changed meaning is a major issue.
Known and already disclosed (footer and data-gap slide): benchmarks are illustrative mock values pending verification. Do not raise that alone; raise it only if a slide presents them as verified fact or as Horizon's own result.
Only raise issues you can point to in the text below: the 'problem' must quote 3-10 words from the slide. Pet peeves are a checklist, not findings. At most 3 issues; return none if the slide is fine. severity: blocker (must fix before sending), major, minor.
target: "strategy" (wording/structure) or "research" (missing evidence, assumption or data gap).
Valid slide ids: {valid_ids}
DECK:\n{self._deck_text(ctx)}
JSON: {{"scores":{{{', '.join(f'"{d}":4' for d in dims)}}},"would_sign":true,"issues":[{{"slide":"s3","severity":"major","target":"strategy","problem":"...","fix":"..."}}]}}""")
        except Exception as e:          # critic unavailable: recorded, and the gate cannot pass (see review)
            out = {"scores": {}, "would_sign": False, "issues": [], "error": str(e)}
        scores = {d: min(5, max(1, int(out.get("scores", {}).get(d, 3)))) for d in dims
                  if str(out.get("scores", {}).get(d, 3)).lstrip("-").isdigit()}
        scores = scores or {d: 3 for d in dims}
        issues = []
        for i in out.get("issues", [])[:4]:
            if i.get("slide") in valid_ids and i.get("severity") in ("blocker", "major", "minor"):
                issues.append({"who": who, "slide": i["slide"], "severity": i["severity"],
                               "target": i.get("target") if i.get("target") in ("strategy", "research") else "strategy",
                               "problem": str(i.get("problem", ""))[:300], "fix": str(i.get("fix", ""))[:300]})
        return {"who": who, "scores": scores, "would_sign": bool(out.get("would_sign")), "issues": issues,
                "error": out.get("error")}

    def review_storyline(self, ctx):
        """Partner reviews the PLAN before slides are written: cheaper to fix the story than 13 slides."""
        c, plan = ctx.mcp_context, ctx.storyline["plan"]
        cat = storyline.catalogue(ctx)
        lines = "\n".join(f"{i}. [{p['role']}] {p['purpose']} | visual: {p['visual']['type']} | facts: "
                          + "; ".join(cat[r]["text"][:70] for r in p["facts"]) for i, p in enumerate(plan, 1))
        role = (f"You are the engagement PARTNER. Pet peeves: {c['partner']['pet_peeves']}. "
                f"The CEO's priorities: {c['client']['ceo_priorities']}; style: {c['client']['ceo_style']}.")
        try:
            out = self._ask(SYSTEM + " " + role, f"""Review this STORYLINE (slide plan) before any slide is written.
Does it answer first, flow logically, give each slide one message, avoid repeating slides, and address the CEO's priorities?
Only raise issues about the plan itself; the numbers are computed separately. At most 4 issues; severity major or minor;
slide is the slide number (0 = whole deck).
STORYLINE ({len(plan)} slides):
{lines}
JSON: {{"approve":true,"issues":[{{"slide":2,"severity":"major","problem":"...","fix":"..."}}]}}""")
        except Exception as e:
            out = {"approve": None, "issues": [], "error": str(e)[:200]}
        issues = [{"slide": i.get("slide"), "severity": i.get("severity"), "problem": str(i.get("problem", ""))[:300],
                   "fix": str(i.get("fix", ""))[:300]} for i in out.get("issues", [])[:4]
                  if isinstance(i, dict) and i.get("severity") in ("major", "minor")]
        rec = {"approve": out.get("approve"), "issues": issues, "error": out.get("error")}
        ctx.storyline.setdefault("critique", []).append(rec)
        majors = [i for i in issues if i["severity"] == "major"]
        ctx.handoff("lead", "strategy", "storyline_critique",
                    f"{'approved' if not majors else str(len(majors)) + ' major issue(s)'} on the {len(plan)}-slide plan")
        return majors

    def _ask(self, system, user):
        return self.llm.json(system, user)

    def review(self, ctx, round_no):
        pol = ctx.mcp_context["policy"]
        det = guardrails.run_all(ctx)
        partner, ceo = self._persona(ctx, "partner"), self._persona(ctx, "ceo")
        llm_issues = partner["issues"] + ceo["issues"]
        # code owns arithmetic: a critic's "does not add up" on a slide whose sums the code verified is dismissed, not gated
        bad_math = {v["slide"] for v in det if v["rule"].startswith("arithmetic") and v["severity"] in ("blocker", "major")}
        # only about text code wrote (table rows, facts); a claim about the model's own title or bullets stays open
        model_text = {s["id"]: _flat(" ".join([s.get("title", "")] + s.get("left", []))) for s in ctx.slides}
        dismissed = [] if None in bad_math else [
            i for i in llm_issues if MATH_CLAIM.search(i["problem"] + " " + i["fix"]) and i["slide"] not in bad_math
            and _flat(i["problem"])[:40] not in model_text.get(i["slide"], "")]
        llm_issues = [i for i in llm_issues if i not in dismissed]
        all_scores = [v for p in (partner, ceo) for v in p["scores"].values()]
        avg, lo = mean(all_scores), min(all_scores)
        det_block = [v for v in det if v["severity"] in ("blocker", "major")]
        llm_block = [i for i in llm_issues if i["severity"] == "blocker"]
        llm_major = [i for i in llm_issues if i["severity"] == "major"]
        critic_errors = [f"{p['who']}: {p['error'][:160]}" for p in (partner, ceo) if p.get("error")]
        passed = (not critic_errors and not det_block and len(llm_block) <= pol["blockers_allowed"]
                  and len(llm_major) <= pol.get("max_major_issues", 99)
                  and avg >= pol["min_avg_score"] and lo >= pol["min_dim_score"])
        gate = {"round": round_no, "passed": passed, "critic_errors": critic_errors, "avg_score": round(avg, 2), "min_score": lo,
                "ceo_would_sign": ceo["would_sign"], "deterministic_violations": det,
                "llm_issues": llm_issues, "dismissed_issues": [dict(i, reason="arithmetic verified by code") for i in dismissed],
                "partner": partner, "ceo": ceo}
        ctx.reviews.append(gate)
        ctx.gate = gate
        ctx.handoff("lead", "strategy", "critique",
                    f"round {round_no}: passed={passed}, avg={avg:.2f}, det_blockers/majors={len(det_block)}, llm_blockers={len(llm_block)}", round_no)
        return gate

    @staticmethod
    def route(gate, rule_slides=()):
        """Split issues into per-slide strategy feedback and research challenges.
        Rule-written slides cannot be reworded, so issues on them go to Research (evidence / data gaps)."""
        strategy, research = {}, []
        for v in gate["deterministic_violations"]:
            if v["slide"] and v["severity"] in ("blocker", "major"):
                strategy.setdefault(v["slide"], []).append(f"[{v['rule']}] {v['detail']}")
        for i in gate["llm_issues"]:
            if i["severity"] == "minor":
                continue
            if i["target"] == "research" or i["slide"] in rule_slides:
                research.append(i)
            else:
                strategy.setdefault(i["slide"], []).append(f"[{i['who']}] {i['problem']} Fix: {i['fix']}")
        return strategy, research
