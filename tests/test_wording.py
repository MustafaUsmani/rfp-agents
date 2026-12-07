"""Generic wording checks and scope coverage: ids become names, hypotheses stay hypotheses, no invented scope
claims, so-what titles, timings as the facts give them, every RFP scope element shown, no point shown twice."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from rfp_agents import openui, orchestrator, storyline, wording
from rfp_agents.context import Context

ROOT = Path(__file__).resolve().parent.parent

CTX = SimpleNamespace(
    rfp={"summary": "Grocer with fresh waste and stockouts", "kpis": [{"id": "K3", "name": "Product wastage", "unit": "$M"}],
         "scope": [{"id": "S6", "name": "Business case", "text": "Benefits, costs, roadmap"}], "constraints": []},
    model={"costs_funded": [], "costs_dropped": [{"id": "I4", "name": "Supplier portal"}], "levers": []},
    evidence={"BM-2": {"kind": "benchmark"}, "MODEL-ROI": {"kind": "model"}})
NAMES = wording.id_names(CTX)
RC_SLIDE = {"fact_refs": ["RC-1"], "right": [{"text": "Hypothesis [medium]: manual orders miss fresh volatility"}]}
PLAIN = {"fact_refs": ["MODEL-ASK"], "right": [{"text": "Next 90 days: first pilot live on the cleanest sites"},
                                               {"text": "Next 30 days: data access, KPI baselines"}], "purpose": ""}


class Wording(unittest.TestCase):
    def test_ids_become_names(self):
        self.assertEqual(wording.humanize_ids("Revisit later: I4", NAMES), "Revisit later: Supplier portal")
        self.assertEqual(wording.humanize_ids("Waste is high (K3, BM-2).", NAMES), "Waste is high.")
        self.assertEqual(wording.humanize_ids("K3 wastage of $15M", NAMES), "Product wastage of $15M")
        self.assertIn("the benchmark suggests", wording.humanize_ids("while BM-2 suggests a cut", NAMES))
        self.assertEqual(wording.id_leaks("see I4 and Q4", NAMES), ["I4"])           # only ids the data knows

    def test_causes_are_hypotheses(self):
        bad = wording.hypothesis_problems(["Manual ordering causes the waste, indicating model failure"], RC_SLIDE)
        self.assertTrue(bad)
        self.assertEqual(wording.hypothesis_problems(["Manual ordering likely causes part of the waste; to be tested"], RC_SLIDE), [])
        self.assertEqual(wording.hypothesis_problems(["Overlap causes double counting"], PLAIN), [])   # not a hypothesis slide

    def test_unsupported_scope_claim(self):
        self.assertTrue(wording.scope_claim_problems(["Scope excludes non-fresh categories"], CTX, PLAIN))
        self.assertEqual(wording.scope_claim_problems(["The plan is limited to fresh waste"], CTX, PLAIN), [])

    def test_titles(self):
        self.assertTrue(wording.title_problems("Present the funded investment envelope and what is excluded"))
        self.assertTrue(wording.title_problems("One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"))
        purpose = "Investment pays back by month 15 with the gain shown"
        self.assertTrue(wording.title_problems(purpose, purpose))
        self.assertEqual(wording.title_problems("Investment pays back by month 15"), [])

    def test_duration_must_match_facts(self):
        facts = [f["text"] for f in PLAIN["right"]]
        bad = wording.duration_problems(["Data access, baselines and pilot launch within 30 days"], facts)
        self.assertTrue(any("'pilot'" in p for p in bad), bad)
        self.assertEqual(wording.duration_problems(["First pilot live within 90 days on clean sites"], facts), [])

    def test_restating_a_fact(self):
        self.assertTrue(wording.restates("Next 90 days: first pilot live on the cleanest sites.", [PLAIN["right"][0]["text"]]))
        self.assertFalse(wording.restates("Start where data is cleanest so the pilot proves value fast", [PLAIN["right"][0]["text"]]))


class _Stub:
    """Minimal offline run to get a real context (model, catalogue, practices) without Ollama."""
    @staticmethod
    def context(rfp="inputs/rfp_revised.json"):
        from tests.test_pipeline_offline import StubLLM
        with mock.patch.object(orchestrator, "get_llm", lambda role: StubLLM(role, "stub")):
            out = Path(tempfile.mkdtemp())
            orchestrator.run(str(ROOT / rfp), str(out), log=lambda *_: None)
        d = json.loads((out / "context.json").read_text(encoding="utf-8"))
        return Context(**{k: v for k, v in d.items() if k in Context.__dataclass_fields__})


class ScopeCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = _Stub.context()

    def test_practices_come_from_mcp_by_scope_words(self):
        ids = {p["id"] for p in self.ctx.practices}
        self.assertTrue(ids, "governance/integration practices should be pulled for the scope")
        sup = storyline.scope_support(self.ctx)
        gov = next(v for (sid, el), v in sup.items() if el.lower() == "governance")
        self.assertTrue(any(r in ids for r in gov))

    def test_plan_without_roadmap_is_rejected(self):
        plan = [p for p in storyline.default_plan(self.ctx) if p["visual"].get("type") != "roadmap_table"]
        for p in plan:
            p["facts"] = [r for r in p["facts"] if not r.startswith("PHASE-")]
        _, problems, _ = storyline.validate(self.ctx, plan)
        self.assertTrue(any("'roadmap'" in p for p in problems), problems)

    def test_default_plan_covers_every_supported_element(self):
        for rfp in ("inputs/rfp.json", "inputs/rfp_revised.json"):
            ctx = self.ctx if rfp.endswith("revised.json") else _Stub.context(rfp)
            slides, problems, _ = storyline.validate(ctx, storyline.default_plan(ctx))
            self.assertEqual(problems, [], rfp)
            self.assertTrue(any(s["visual"].get("type") == "roadmap_table" for s in slides))

    def test_unsupported_elements_are_disclosed_not_invented(self):
        missing = storyline.unsupported_scope(self.ctx)
        if missing:
            self.assertTrue(any("No evidence yet on these scope items" in g for g in self.ctx.data_gaps))

    def test_catalogue_has_no_internal_ids(self):
        names = wording.id_names(self.ctx)
        for ref, f in storyline.catalogue(self.ctx).items():
            self.assertEqual(wording.id_leaks(f["text"], names), [], ref)


SLIDE = {"id": "s12", "key": "decision", "title": "t", "req_ids": ["S6"], "ev_ids": [], "left": ["Approve the first year now."],
         "right": [{"text": "Decision: approve Year 1 funding and name a sponsor"}], "table": None, "chart": None}
OCTX = SimpleNamespace(rfp={"kpis": [], "profile": {}, "constraints": [], "scope": []}, slides=[SLIDE], model={"kpis": []}, evidence={})


class OpenUIOnePointOnePlace(unittest.TestCase):
    def check(self, left, right):
        return openui.check_content(OCTX, SLIDE, openui.parse(left), openui.parse(right))

    def test_fact_in_left_and_duplicate_box(self):
        left = ('root = Card([v, w])\nv = ListBlock([a], "number")\na = ListItem("Approve the first year now.")\n'
                'w = TextCallout("warning", "Caveat", "Decision: approve Year 1 funding and name a sponsor")')
        right = 'root = Card([c])\nc = TextCallout("info", "Decision", "Decision: approve Year 1 funding and name a sponsor")'
        p = " ".join(self.check(left, right))
        self.assertIn("both show", p)
        self.assertIn("belongs in the RIGHT column", p)

    def test_invented_scope_claim_in_layout(self):
        left = ('root = Card([v, w])\nv = ListBlock([a], "number")\na = ListItem("Approve the first year now.")\n'
                'w = TextContent("Scope excludes non-fresh categories")')
        right = 'root = Card([c])\nc = TextContent("Decision: approve Year 1 funding and name a sponsor")'
        self.assertIn("scope claim", " ".join(self.check(left, right)))


if __name__ == "__main__":
    unittest.main()


class SmallModelTolerance(unittest.TestCase):
    def test_named_argument_is_read_positionally(self):
        p = openui.parse('root = Card([t])\nt = Table(columns=[c])\nc = Col("KPI", ["a"])')
        self.assertEqual(p["t"], ("call", "Table", [("arr", [("ref", "c")])]))

    def test_critic_math_claim_is_recognised(self):
        from rfp_agents.agents.lead import MATH_CLAIM
        self.assertTrue(MATH_CLAIM.search("The sum of the items (0.9+1.4+1.5) is 7.3, not 7.2"))
        self.assertFalse(MATH_CLAIM.search("The title is vague; state the ask"))

    def test_loose_list_item_and_unused_names_are_repaired(self):
        st = openui.parse('root = Card([a, b])\na = ListBlock([x], "number")\nx = ListItem("one")\n'
                          'b = ListItem("two")\nz = TextContent("never used")')
        fixed = openui.repair(st)
        self.assertEqual(openui.check_program(st), [])
        self.assertNotIn("z", st)
        self.assertTrue(any("ListItem" in f for f in fixed))

    def test_stems_from_needs_a_hedge(self):
        self.assertTrue(wording.hypothesis_problems(["Profit erosion stems from forecasting gaps"], RC_SLIDE))

    def test_label_titles_and_driving_wording(self):
        self.assertTrue(wording.title_problems("Sales growth"))
        self.assertTrue(wording.hypothesis_problems(["Forecasting gaps are driving waste"], RC_SLIDE))
        self.assertTrue(wording.hypothesis_problems(["Forecasting is the primary driver of waste"], RC_SLIDE))

    def test_hedged_or_hyphenated_wording_is_fine(self):
        self.assertEqual(wording.hypothesis_problems(["ML-driven forecasting can drive gross profit growth"], RC_SLIDE), [])
        self.assertEqual(wording.hypothesis_problems(["Root cause analysis"], RC_SLIDE), [])

    def test_near_number_is_not_grounded(self):
        from rfp_agents import guardrails
        self.assertEqual(guardrails.ungrounded("Total investment of $7.3M", [7.2, 7.92]), [7.3])
        self.assertEqual(guardrails.ungrounded("Total investment of $7.9M", [7.92]), [])
