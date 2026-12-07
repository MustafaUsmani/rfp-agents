"""Render the slides (16:9, two columns) with python-pptx, plus the traceability matrix."""
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_TICK_LABEL_POSITION
from pptx.util import Inches, Pt

NAVY, GREY, ACC = RGBColor(0x12, 0x2B, 0x4A), RGBColor(0x66, 0x66, 0x66), RGBColor(0x1F, 0x7A, 0x8C)
STATUS = {"ACHIEVABLE": RGBColor(0x2E, 0x7D, 0x32), "STRETCH": RGBColor(0xE0, 0x8E, 0x00), "UNREALISTIC": RGBColor(0xC6, 0x28, 0x28)}


def _size(items, big=16):
    n = sum(len(i) for i in items)
    return Pt(big if n < 450 else big - 2 if n < 650 else big - 4 if n < 850 else big - 6)


def _text(slide, x, y, w, h, bullets, size, color=RGBColor(0x22, 0x22, 0x22), bold=False, bullet="• "):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame; tf.word_wrap = True
    for i, b in enumerate(bullets):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        r = p.add_run(); r.text = (bullet if bullet else "") + b
        r.font.size, r.font.bold, r.font.color.rgb = size, bold, color
        p.space_after = Pt(6)
    return tb


def _table(slide, rows, x, y, w, h):
    t = slide.shapes.add_table(len(rows), len(rows[0]), Inches(x), Inches(y), Inches(w), Inches(h)).table
    # column widths proportional to the longest cell, so short ID columns stay narrow
    # (+4 so short columns such as IDs and amounts still fit on one line)
    lens = [min(40, max(len(str(r[c])) for r in rows)) + 4 for c in range(len(rows[0]))]
    for c, n in enumerate(lens):
        t.columns[c].width = Inches(w * n / sum(lens))
    longest = max(len(str(v)) for row in rows for v in row)
    size = Pt(9 if longest > 45 or len(rows) > 7 else 11)
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = t.cell(r, c); cell.text = str(val)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.margin_left = cell.margin_right = Inches(0.05)
            para = cell.text_frame.paragraphs[0]
            if not para.runs:                     # empty cell (e.g. a subtotal row's status)
                para.add_run()
            para.runs[0].font.size = size
            if r == 0:
                para.runs[0].font.bold = True; para.runs[0].font.color.rgb = RGBColor(255, 255, 255)
                cell.fill.solid(); cell.fill.fore_color.rgb = NAVY
            elif str(val) in STATUS:
                para.runs[0].font.bold = True; para.runs[0].font.color.rgb = STATUS[str(val)]


def render(ctx, path):
    prs = Presentation(); prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]
    unverified_ids = {k for k, e in ctx.evidence.items() if e["mock"] or not e["verified"] and e["kind"] == "benchmark"}
    for n, s in enumerate(ctx.slides, 1):
        sl = prs.slides.add_slide(blank)
        _text(sl, 0.5, 0.3, 12.3, 1.0, [s["title"]], Pt(26), NAVY, True, bullet="")
        bar = sl.shapes.add_shape(1, Inches(0.5), Inches(1.32), Inches(12.3), Inches(0.04))
        bar.fill.solid(); bar.fill.fore_color.rgb = ACC; bar.line.fill.background()
        _text(sl, 0.5, 1.45, 5.9, 0.3, ["OUR VIEW"], Pt(11), ACC, True, bullet="")
        _text(sl, 0.5, 1.8, 5.9, 4.9, s["left"], _size(s["left"], 17))
        _text(sl, 6.9, 1.45, 5.9, 0.3, ["EVIDENCE AND NUMBERS"], Pt(11), ACC, True, bullet="")
        facts = [f["text"] for f in s["right"]]
        if s["table"]:
            rows = len(s["table"])
            _table(sl, s["table"], 6.9, 1.8, 5.9, min(0.4 * rows, 3.6))
            _text(sl, 6.9, 1.9 + min(0.4 * rows, 3.6) + 0.15, 5.9, 1.2, facts, Pt(11))
        elif s["chart"]:
            cd = CategoryChartData(); cd.categories = s["chart"]["categories"]
            for name, vals in s["chart"]["series"].items(): cd.add_series(name, vals)
            kind = XL_CHART_TYPE.BAR_CLUSTERED if s["chart"].get("type") == "lever_value" else XL_CHART_TYPE.COLUMN_CLUSTERED
            bar = s["chart"].get("type") == "lever_value"
            h = 2.9 if bar else 2.4
            ch = sl.shapes.add_chart(kind, Inches(6.9), Inches(1.8), Inches(5.9), Inches(h), cd).chart
            ch.font.size = Pt(10 if bar else 11)
            ch.plots[0].vary_by_categories = False             # one colour per series, not per bar
            for ser in ch.plots[0].series:
                ser.invert_if_negative = False                   # negative bars keep their colour
            ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
            if len(s["chart"]["series"]) > 1:
                ch.has_legend = True; ch.legend.position = XL_LEGEND_POSITION.BOTTOM; ch.legend.include_in_layout = False
            else:
                ch.has_legend = False; ch.has_title = True
                ch.chart_title.text_frame.text = next(iter(s["chart"]["series"]))
                ch.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(11)
            if bar:
                ch.category_axis.reverse_order = True              # largest lever first, top to bottom
                ch.category_axis.tick_labels.font.size = Pt(9)
            _text(sl, 6.9, 1.9 + h, 5.9, 4.9 - h, facts, Pt(11))
        else:
            _text(sl, 6.9, 1.8, 5.9, 4.9, facts, _size(facts, 13))
        flags = []
        if any(e in unverified_ids for e in s["ev_ids"]): flags.append("Benchmarks are illustrative (mock data) and unverified")
        if any(e.startswith("MODEL") for e in s["ev_ids"]): flags.append("Model outputs depend on stated assumptions")
        foot = f"Trace: {' '.join(s['req_ids'])}  |  Evidence: {' '.join(s['ev_ids']) or 'see slides cited'}" + (f"  |  {'; '.join(flags)}" if flags else "")
        _text(sl, 0.5, 6.95, 11.8, 0.4, [foot], Pt(9), GREY, bullet="")
        _text(sl, 12.3, 6.95, 0.6, 0.4, [str(n)], Pt(9), GREY, bullet="")
    prs.save(path)


def traceability(ctx):
    rows = []
    for r in ctx.requirements:
        sl = [s for s in ctx.slides if r["id"] in s["req_ids"]]
        ev = list(dict.fromkeys(e for s in sl for e in s["ev_ids"]))
        rows.append({"requirement": r["id"], "type": r["type"], "text": r["text"],
                     "slides": [s["id"] for s in sl], "evidence": ev,
                     "unverified": [e for e in ev if ctx.evidence[e]["mock"] or not ctx.evidence[e]["verified"]]})
    md = ["# Traceability: requirement -> evidence -> slide\n", "| Req | Requirement | Slides | Evidence | Unverified |", "|---|---|---|---|---|"]
    for x in rows:
        md.append(f"| {x['requirement']} | {x['text']} | {', '.join(x['slides']) or 'NOT COVERED'} | {', '.join(x['evidence'])} | {len(x['unverified'])} |")
    return rows, "\n".join(md)
