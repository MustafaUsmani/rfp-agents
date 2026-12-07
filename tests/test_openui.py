"""Offline tests for the v10 OpenUI composer: parser, structural checks, content guardrails, fallback layout."""
import unittest
from types import SimpleNamespace

from rfp_agents import openui

SLIDE = {"id": "s2", "key": "analysis", "title": "t", "req_ids": ["S1"], "ev_ids": [],
         "left": ["Waste is 4.1% of fresh sales.", "Fix replenishment first."],
         "right": [{"text": "Fresh waste: today 4.1%, target 2.5%"}],
         "table": None,
         "chart": {"type": "kpi_gap", "categories": ["Fresh waste"], "series": {"Today (%)": [4.1], "Target (%)": [2.5]}}}
CTX = SimpleNamespace(rfp={"kpis": [], "profile": {}, "constraints": []}, slides=[SLIDE], model={"kpis": []})

GOOD = """LEFT
root = Card([view])
view = ListBlock([a, b], "number")
a = ListItem("Waste is 4.1% of fresh sales.")
b = ListItem("Fix replenishment first.")
RIGHT
root = Card([tile, chart])
tile = OverviewCardBlock([t1], "grid")
t1 = OverviewCardItem("t1", Text("text", "Fresh waste today"), MetricIndicatorInline("4.1%", "target 2.5%"))
chart = BarChart(["Fresh waste"], [s1, s2], "grouped", null, "%")
s1 = Series("Today (%)", [4.1])
s2 = Series("Target (%)", [2.5])
"""


class OpenUITests(unittest.TestCase):
    def check(self, raw):
        l, r = openui.split_reply(raw)
        L, R = openui.parse(l), openui.parse(r)
        return openui.check_program(L) + openui.check_program(R) or openui.check_content(CTX, SLIDE, L, R)

    def test_good_reply_passes(self):
        self.assertEqual(self.check(GOOD), [])

    def test_structure_errors(self):
        p = openui.check_program(openui.parse('root = Card([a, b])\na = Foo("x")\nc = TextContent("y")\nd = Series("x", "y")'))
        joined = " ".join(p)
        for want in ("unknown component Foo", "`b` is used but never defined", "`c` is defined but not reachable"):
            self.assertIn(want, joined)
        with self.assertRaises(openui.ParseError):
            openui.parse('root = Card([TextContent(text: "x")])')
        self.assertIn("argument 2 should be", " ".join(openui.check_program(openui.parse('root = Card([s])\ns = TextContent("x", "huge")'))))

    def test_invented_number_and_dropped_bullet(self):
        bad = GOOD.replace('"target 2.5%"', '"saves $9.9M"').replace('b = ListItem("Fix replenishment first.")', 'b = ListItem("Fix it.")')
        p = " ".join(self.check(bad))
        self.assertIn("numbers not in the slide's facts", p)
        self.assertIn("bullet missing", p)

    def test_chart_data_must_survive(self):
        p = " ".join(self.check(GOOD.replace("[2.5]", "[3.3]")))
        self.assertIn("numbers not in the slide's facts", p)
        self.assertIn("chart value 2.5", p)

    def test_fallback_passes_own_checks(self):
        l, r = openui.fallback(SLIDE)
        L, R = openui.parse(l), openui.parse(r)
        self.assertEqual(openui.check_program(L) + openui.check_program(R) + openui.check_content(CTX, SLIDE, L, R), [])


if __name__ == "__main__":
    unittest.main()
