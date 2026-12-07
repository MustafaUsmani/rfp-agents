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

    def test_no_invented_chart(self):
        slide = {**SLIDE, "chart": None}
        ctx = SimpleNamespace(rfp=CTX.rfp, slides=[slide], model=CTX.model)
        l, r = openui.split_reply(GOOD)
        p = " ".join(openui.check_content(ctx, slide, openui.parse(l), openui.parse(r)))
        self.assertIn("no chart data", p)

    def test_dropped_fact_is_appended_not_discarded(self):
        l, r = openui.split_reply(GOOD.replace('MetricIndicatorInline("4.1%", "target 2.5%")', 'MetricIndicatorInline("4.1%")')
                                  .replace('s2 = Series("Target (%)", [2.5])', 's2 = Series("Target (%)", [2.5])'))
        R = openui.parse(r)
        slide = {**SLIDE, "right": SLIDE["right"] + [{"text": "Overlap deducted: $0.7M"}]}
        ctx = SimpleNamespace(rfp=CTX.rfp, slides=[slide], model=CTX.model)
        miss = openui.missing_facts(slide, R)
        self.assertEqual(miss, ["Overlap deducted: $0.7M"])
        self.assertTrue(openui.add_missing_facts(R, miss))
        self.assertEqual(openui.check_program(R), [])
        self.assertEqual(openui.missing_facts(slide, R), [])

    def test_arithmetic_in_layout_is_rejected(self):
        bad = GOOD.replace('"target 2.5%"', '"$4.1M minus $2.5M = $1.0M"')
        self.assertIn("arithmetic", " ".join(self.check(bad)))

    def test_long_table_is_split_not_paged(self):
        rows = ", ".join(f'"r{i}"' for i in range(12))
        st = openui.parse(f'root = Card([t, n])\nt = Table([c])\nc = Col("Item", [{rows}])\nn = TextContent("after")')
        self.assertTrue(openui.split_tables(st))
        self.assertEqual(openui.check_program(st), [])
        kids = [x[1] for x in st["root"][2][0][1]]
        self.assertEqual(kids, ["t", "tP2", "n"])                       # order kept, all 12 rows shown
        sizes = [len(openui._resolve(st, openui._resolve(st, st[k])[2][0])[1][0][2][1][1]) for k in ("t", "tP2")]
        self.assertEqual(sizes, [10, 2])

    def test_fallback_passes_own_checks(self):
        l, r = openui.fallback(SLIDE)
        L, R = openui.parse(l), openui.parse(r)
        self.assertEqual(openui.check_program(L) + openui.check_program(R) + openui.check_content(CTX, SLIDE, L, R), [])


if __name__ == "__main__":
    unittest.main()
