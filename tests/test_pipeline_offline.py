"""End-to-end pipeline test with a stub LLM (no Ollama needed). Checks the deck, gate and trace are produced."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pptx import Presentation

from rfp_agents import orchestrator
from rfp_agents.llm import BaseLLM

ROOT = Path(__file__).resolve().parent.parent


PLAN = {"slides": [
    {"role": "summary", "purpose": "Approve the capped programme; part of the targets is realistic", "req_ids": ["S1", "S2", "S3", "S4", "S5", "S6"],
     "facts": ["MODEL-ASK", "MODEL-UPLIFT", "MODEL-GAIN", "MODEL-REALISM"], "visual": {"type": "none"}},
    {"role": "analysis", "purpose": "Operations lag leaders", "facts": ["RC-1", "KPI-K6", "KPI-K8"], "visual": {"type": "kpi_gap", "kpis": ["K6", "K7", "K8"]}},
    {"role": "analysis", "purpose": "Where the value comes from", "facts": ["LEVER-L1", "LEVER-L2", "LEVER-L5", "LEVER-L7"], "visual": {"type": "lever_value"}},
    {"role": "analysis", "purpose": "Which targets are realistic", "facts": ["MODEL-REALISM"], "visual": {"type": "kpi_table"}},
    {"role": "analysis", "purpose": "The programme pays back", "req_ids": ["S6", "C6"], "facts": ["MODEL-GAIN", "MODEL-OVERLAP"], "visual": {"type": "cumulative_position"}},
    {"role": "analysis", "purpose": "What we fund", "facts": ["COST-I1", "COST-I2", "DP-1"], "visual": {"type": "cost_table"}},
    {"role": "analysis", "purpose": "Benefits start early", "facts": ["MODEL-FIRST", "PHASE-1"], "visual": {"type": "roadmap_table"}},
    {"role": "analysis", "purpose": "Risks are managed", "req_ids": ["C4", "C5"], "facts": ["RISK-1", "RISK-2", "GAP-4"], "visual": {"type": "none"}},
    {"role": "analysis", "purpose": "Every constraint is met", "facts": ["CON-C1"], "visual": {"type": "constraint_table"}},
    {"role": "decision", "purpose": "Decisions for the board", "req_ids": ["S6"], "facts": ["NEXT-FUND", "NEXT-30"], "visual": {"type": "none"}}]}


class StubLLM(BaseLLM):
    name = "stub"
    plan = PLAN

    def chat(self, system, user):
        if "Plan the storyline" in user:
            return json.dumps(self.plan)
        if "Review this STORYLINE" in user:
            return json.dumps({"approve": True, "issues": []})
        if "issue tree" in user:
            return json.dumps({"issue_tree": [{"scope_id": f"S{i}", "questions": ["Where is the gap?", "What drives it?"]} for i in range(1, 7)]})
        if "root-cause" in user:
            return json.dumps({"root_causes": [{"area": "forecasting", "cause": "Store orders rely on manual judgement for fresh items",
                                                "evidence_ids": ["RFP-K6", "BM-1"], "confidence": "medium", "validate": "compare orders to sales"}]})
        if "Slide purpose" in user:
            return json.dumps({"title": "Focus first where stockouts and waste interact", "left": ["Start with fresh categories.", "Keep humans in the loop."]})
        if "Review this deck" in user:
            return json.dumps({"scores": {"so_what": 4, "evidence": 4, "realism": 4, "constraint_compliance": 4, "actionability": 4},
                               "would_sign": True, "issues": []})
        return json.dumps({"assumptions": [], "data_gaps": []})


class OfflinePipeline(unittest.TestCase):
    def _run(self, rfp):
        with mock.patch.object(orchestrator, "get_llm", lambda role: StubLLM(role, "stub")):
            out = Path(tempfile.mkdtemp())
            s = orchestrator.run(str(ROOT / rfp), str(out), log=lambda *_: None)
        return s, out

    def test_base(self):
        s, out = self._run("inputs/rfp.json")
        self.assertTrue(s["gate_passed"], s["open_violations"])
        prs = Presentation(out / "deck.pptx")
        self.assertTrue(10 <= len(prs.slides) <= 15)
        self.assertAlmostEqual(prs.slide_width / prs.slide_height, 16 / 9, places=2)
        trace = json.loads((out / "traceability.json").read_text())
        self.assertTrue(all(r["slides"] for r in trace), "every requirement must reach a slide")

    def test_revised(self):
        s, _ = self._run("inputs/rfp_revised.json")
        self.assertTrue(s["gate_passed"], s["open_violations"])
        self.assertLessEqual(s["invest_total_usd_m"], 5.0)
        self.assertLessEqual(s["first_benefit_month"], 4)


class ModelPlannedStoryline(unittest.TestCase):
    def test_model_plan_is_used(self):
        s, out = OfflinePipeline()._run("inputs/rfp.json")
        self.assertEqual(s["storyline_source"], "llm")
        self.assertEqual(s["slides"], 10)                       # the model chose 10, not the old fixed 13
        self.assertTrue(s["gate_passed"], s["open_violations"])
        ctx = json.loads((out / "context.json").read_text(encoding="utf-8"))
        charts = {sl["chart"]["type"] for sl in ctx["slides"] if sl["chart"]}
        self.assertEqual(charts, {"kpi_gap", "lever_value", "cumulative_position"})
        model = ctx["model"]
        cum = next(sl for sl in ctx["slides"] if sl["visual"]["type"] == "cumulative_position")["chart"]
        series = cum["series"]["Cumulative benefit minus investment ($M)"]
        self.assertEqual(series, model["shown"]["cum_net_by_year"])      # chart = the reconciled figures
        self.assertAlmostEqual(series[-1], model["shown"]["net_3yr"])      # ends at the gain the text states
        for a, b in zip(series, model["cum_net_by_year"]):
            self.assertLessEqual(abs(a - b), 0.1 + 1e-9)                     # within one rounding step of exact

    def test_invalid_plan_falls_back(self):
        class BadPlanner(StubLLM):
            plan = {"slides": PLAN["slides"][:3]}               # too few slides, requirements uncovered
        with mock.patch.object(orchestrator, "get_llm", lambda role: BadPlanner(role, "stub")):
            out = Path(tempfile.mkdtemp())
            s = orchestrator.run(str(ROOT / "inputs/rfp.json"), str(out), log=lambda *_: None)
        self.assertEqual(s["storyline_source"], "fallback")
        ctx = json.loads((out / "context.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ctx["storyline"]["attempts"]), 3)
        self.assertTrue(any("not covered" in p for p in ctx["storyline"]["attempts"][0]["problems"]))
        self.assertTrue(s["gate_passed"], s["open_violations"])


class CriticFailure(unittest.TestCase):
    def test_failed_critic_blocks_gate(self):
        class HalfBroken(StubLLM):
            def chat(self, system, user):
                if "Review this deck" in user and "PARTNER" in system:
                    raise RuntimeError("quota exhausted")
                return super().chat(system, user)
        with mock.patch.object(orchestrator, "get_llm", lambda role: HalfBroken(role, "stub")):
            s = orchestrator.run(str(ROOT / "inputs/rfp.json"), tempfile.mkdtemp(), log=lambda *_: None)
        self.assertFalse(s["gate_passed"])
        self.assertTrue(any("critic unavailable" in e for e in s["escalated_to_human"]))


if __name__ == "__main__":
    unittest.main()
