"""Offline tests: every figure a slide shows adds up (rounding reconciled) and the arithmetic guardrail catches text that does not."""
import json
import unittest
from pathlib import Path

from rfp_agents import figures, guardrails, value_model
from rfp_agents.mcp_templates.client import McpClient

ROOT = Path(__file__).resolve().parent.parent
load = lambda p: json.loads((ROOT / p).read_text(encoding="utf-8"))


class Arithmetic(unittest.TestCase):
    def setUp(self):
        a = McpClient().call("benchmarks", "get_lever_assumptions")
        self.models = {p: value_model.build(load(p), a) for p in ("inputs/rfp.json", "inputs/rfp_revised.json")}

    def test_shown_figures_add_up_and_stay_close(self):
        for name, m in self.models.items():
            s = m["shown"]
            self.assertEqual(figures.identities(s), [], name)
            self.assertEqual(s["warnings"], [], name)
            for k in ("invest_total", "run_rate_net_gp", "net_3yr", "cum_benefit", "run_rate_gross_gp"):
                self.assertLessEqual(abs(s[k] - m[k]), 0.1 + 1e-9, (name, k))

    def test_base_case_was_inconsistent_before(self):
        m = self.models["inputs/rfp.json"]
        naive = round(m["cum_benefit"], 1) - round(m["invest_total"], 1)
        self.assertNotAlmostEqual(naive, round(m["net_3yr"], 1))         # 20.8 - 7.9 != 12.8: the bug this fixes
        s = m["shown"]
        self.assertAlmostEqual(s["cum_benefit"] - s["invest_total"], s["net_3yr"])

    def test_half_up_and_largest_remainder(self):
        self.assertEqual(figures.r1(4.05), 4.1)
        self.assertEqual(figures.r1(2.25), 2.3)
        parts = figures.largest_remainder([3.564, 2.772, 1.584], 7.9)
        self.assertAlmostEqual(sum(parts), 7.9)
        self.assertTrue(all(abs(a - b) <= 0.1 for a, b in zip(parts, [3.564, 2.772, 1.584])))

    def test_equation_checker(self):
        S = {"net_3yr": 12.8, "invest_total": 7.9}
        self.assertTrue(guardrails.equation_errors("benefits $20.8M minus investment $7.9M = $12.8M", S))
        self.assertEqual(guardrails.equation_errors("benefits $20.7M minus investment $7.9M = $12.8M; ROI 1.6x", S), [])
        self.assertEqual(guardrails.equation_errors("Gross $12.9M less $0.7M overlap = $12.2M a year net", S), [])
        self.assertTrue(guardrails.equation_errors("ROI 2.1x", S))
        self.assertEqual(guardrails.equation_errors("Months 0-6, then 6-18", S), [])


if __name__ == "__main__":
    unittest.main()
