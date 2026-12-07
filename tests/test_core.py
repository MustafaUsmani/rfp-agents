"""Offline tests: value model, guardrails and MCP templates. No LLM needed.  python -m unittest"""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from rfp_agents import guardrails, value_model
from rfp_agents.mcp_templates.client import McpClient

ROOT = Path(__file__).resolve().parent.parent
load = lambda p: json.loads((ROOT / p).read_text(encoding="utf-8"))


class Tests(unittest.TestCase):
    def setUp(self):
        self.a = McpClient().call("benchmarks", "get_lever_assumptions")

    def test_base_within_cap_and_window(self):
        rfp = load("inputs/rfp.json")
        m = value_model.build(rfp, self.a)
        self.assertLessEqual(m["invest_total"], 8.0)
        self.assertLessEqual(m["first_benefit_month"], 6)
        self.assertEqual(guardrails.check_model(rfp, m), [])

    def test_revised_descopes_and_stays_in_cap(self):
        rfp = load("inputs/rfp_revised.json")
        m = value_model.build(rfp, self.a)
        self.assertLessEqual(m["invest_total"], 5.0)
        self.assertTrue(m["costs_dropped"])
        self.assertEqual(guardrails.check_model(rfp, m), [])

    def test_no_double_counting(self):
        m = value_model.build(load("inputs/rfp.json"), self.a)
        self.assertAlmostEqual(sum(L["gp"] for L in m["levers"]) - m["overlap_deduction"], m["run_rate_net_gp"])
        self.assertTrue(all(L["gp"] == 0 for L in m["levers"] if L["kind"] == "cash"))

    def test_honest_verdicts(self):
        m = value_model.build(load("inputs/rfp.json"), self.a)
        v = {k["key"]: k["status"] for k in m["kpis"]}
        self.assertEqual(v["gross_margin"], "unrealistic")

    def test_number_grounding_and_phrases(self):
        self.assertTrue(guardrails.ungrounded("Saves $99.0M", [7.9, 12.2]))
        self.assertFalse(guardrails.ungrounded("Saves $7.9M", [7.9, 12.2]))
        self.assertTrue(guardrails.banned_phrases("We guarantee zero waste"))
        self.assertTrue(guardrails.banned_phrases("We will replace the ERP"))
        self.assertFalse(guardrails.banned_phrases("No ERP or POS replacement"))
        self.assertTrue(guardrails.banned_phrases("Cuts waste (source: internal data)"))
        self.assertTrue(guardrails.banned_phrases("targeting 80% using F1"))

    def test_overclaim_guard(self):
        rfp = load("inputs/rfp.json")
        ctx = SimpleNamespace(model=value_model.build(rfp, self.a))
        self.assertTrue(guardrails.overclaims(ctx, "Invest $1.4M to hit 85% accuracy"))       # stretch target
        self.assertFalse(guardrails.overclaims(ctx, "Invest $1.4M to lift accuracy towards 80%"))

    def test_normalise_benefit_terms(self):
        m = {"net_3yr": 12.8, "run_rate_net_gp": 12.2}
        n = guardrails.normalise_terms
        self.assertEqual(n("Targets $12.2M net benefit by Year 3", m), "Targets $12.2M annual gross-profit uplift by Year 3")
        self.assertEqual(n("3-year net benefits $12.8M, ROI 1.6x", m), "cumulative 3-year gain $12.8M, ROI 1.6x")
        self.assertEqual(n("Three‑year cumulative net benefit $12.8M", m), "cumulative 3-year gain $12.8M")
        self.assertEqual(n("run-rate net benefit $12.2M", m), "annual gross-profit uplift $12.2M")
        self.assertEqual(n("delivering $12.8 M net gain", m), "delivering $12.8 M cumulative 3-year gain")
        self.assertEqual(n("No numbers here", m), "No numbers here")

    def test_plan_gate(self):
        from rfp_agents import storyline
        from rfp_agents.agents.research import ResearchAgent
        from rfp_agents.context import Context

        class NoLLM:
            def json(self, *a, **k):
                return {}
        ctx = Context(rfp=json.loads((ROOT / "inputs/rfp.json").read_text(encoding="utf-8")))
        ResearchAgent(NoLLM(), McpClient()).run(ctx)
        slides, problems, _ = storyline.validate(ctx, storyline.default_plan(ctx))
        self.assertEqual(problems, [])                                  # the fallback storyline passes its own gate
        bad = {"slides": [{"role": "analysis", "purpose": "x", "req_ids": ["S1"], "facts": ["KPI-K99"],
                           "visual": {"type": "kpi_gap", "kpis": ["K1", "K2"]}},
                          {"role": "analysis", "purpose": "y", "req_ids": ["S2"], "facts": ["MODEL-ASK"], "visual": {"type": "pie"}}]}
        slides, problems, notes = storyline.validate(ctx, bad)
        text = " ".join(problems)
        for expect in ("2 slides", "unknown fact ids", "unknown visual", "must be the summary", "not covered"):
            self.assertIn(expect, text)
        self.assertIn("mixed units", " ".join(notes))                    # fixed by code, not a rejection
        self.assertEqual(slides[0]["visual"]["type"], "kpi_table")       # one KPI per unit left: a table, not a chart

    def test_mcp_tools(self):
        c = McpClient()
        self.assertTrue(c.call("engagement", "get_gate_policy")["max_rounds"])
        self.assertTrue(c.call("lead", "get_client_profile")["ceo_priorities"])


if __name__ == "__main__":
    unittest.main()
