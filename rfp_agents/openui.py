"""v10: render the finished deck as generative UI with OpenUI (https://github.com/thesysdev/openui, MIT).

For each slide a local Ollama model writes two OpenUI Lang programs, one per column of the
16:9 two-column frame. It chooses the components: KPI tiles, chart type, table or key/value list,
steps for a roadmap, callouts for risks. Code keeps control of the content:

  * the slide's title, bullets and numbers were already written and checked by the agents;
  * a parser here checks every program: known components, argument types, references,
    every number grounded in the slide's facts (same guardrail as the slide text),
    every bullet present, no banned phrases or over-claims;
  * up to 3 tries with the problems fed back, then a deterministic layout from code.

The page loads the OpenUI browser bundle (React renderer + openuiChatLibrary) from jsDelivr,
so there is no Node build step. Ollama only: this step never calls a hosted API.
"""
import json
import os
import re
import time
from pathlib import Path

from . import config, guardrails, wording
from .llm import LLMError, OllamaLLM

BUNDLE = "https://cdn.jsdelivr.net/npm/@openuidev/browser-bundle@0.2.4/dist"

# ---------------------------------------------------------------- component subset
# Signatures copied from openuiChatLibrary.prompt() (browser bundle 0.2.4). We expose a subset
# that suits slides; (type, required) per positional argument.
TEXTY = "TextContent|MarkDownRenderer|CardHeader|TextCallout|Separator|InlineHeader|TagBlock|ListBlock|Steps"
DATA = "Table|BarChart|LineChart|AreaChart|HorizontalBarChart|EntityList|OverviewCardBlock"
LINE_V = "enum:linear|natural|step"
SPEC = {
    "Card": [("arr:" + TEXTY + "|" + DATA, True)],
    "CardHeader": [("str", False), ("str", False)],
    "TextContent": [("str", True), ("enum:small|default|large|small-heavy|large-heavy", False)],
    "MarkDownRenderer": [("str", True), ("enum:clear|card|sunk", False)],
    "TextCallout": [("enum:neutral|info|warning|success|danger", False), ("str", False), ("str", False)],
    "InlineHeader": [("str", True), ("str", False)],
    "Separator": [("enum:horizontal|vertical", False)],
    "TagBlock": [("arr:str", True), ("enum:sm|md|lg", False)],
    "ListBlock": [("arr:ListItem", True), ("enum:number|image", False), ("enum:default|small", False)],
    "ListItem": [("str", True), ("str", False)],
    "Steps": [("arr:StepsItem", True)],
    "StepsItem": [("str", True), ("str", True)],
    "Table": [("arr:Col", True)],
    "Col": [("str", True), ("arr:any", True), ("enum:string|number", False)],
    "Series": [("str", True), ("arr:num", True)],
    "BarChart": [("arr:str", True), ("arr:Series", True), ("enum:grouped|stacked", False), ("str", False), ("str", False), ("num", False)],
    "LineChart": [("arr:str", True), ("arr:Series", True), (LINE_V, False), ("str", False), ("str", False), ("num", False)],
    "AreaChart": [("arr:str", True), ("arr:Series", True), (LINE_V, False), ("str", False), ("str", False), ("num", False)],
    "HorizontalBarChart": [("arr:str", True), ("arr:Series", True), ("enum:grouped|stacked", False), ("str", False), ("str", False)],
    "EntityList": [("arr:obj", True), ("enum:small|default", False)],
    "OverviewCardBlock": [("arr:OverviewCardItem", True), ("enum:grid|carousel", False)],
    "OverviewCardItem": [("str", True), ("Text", True), ("MetricIndicatorInline", False)],
    "Text": [("enum:text|number", True), ("str", True), ("str", False)],
    "MetricIndicatorInline": [("str", True), ("str", False)],
}
CHARTS = {"BarChart", "LineChart", "AreaChart", "HorizontalBarChart"}

SYSTEM = """You design slide columns as generative UI. Reply ONLY with OpenUI Lang (openui-lang), no markdown fences, no prose.

FORMAT of your reply (two programs):
LEFT
root = Card([...])
...statements...
RIGHT
root = Card([...])
...statements...

openui-lang rules:
1. One statement per line: `name = Expression`. Names are camelCase. `root = Card([...])` is the first line of each program.
2. Expressions: strings "..." (backslash escapes, \\n for new line), numbers, true/false, null, arrays [...], objects {left: "...", right: "..."}, component calls Name(arg1, arg2).
3. Arguments are POSITIONAL. Never write `name: value` inside a call. Optional arguments may be omitted from the end, or passed as null.
4. Every name you define must be used by root or by something root uses; every name you use must be defined.

Components you may use (? = optional):
Card(children[]) - the column; children stack top to bottom
CardHeader(title?, subtitle?)
InlineHeader(heading, description?) - small section label
TextContent(text, size?: "small"|"default"|"large"|"small-heavy"|"large-heavy") - supports markdown
MarkDownRenderer(textMarkdown, variant?: "clear"|"card"|"sunk") - markdown, e.g. "- point one\\n- point two"
TextCallout(variant?: "neutral"|"info"|"warning"|"success"|"danger", title?, description?) - highlighted note, e.g. a risk or caveat
ListBlock(items: ListItem[], variant?: "number", size?: "default"|"small") - numbered list
ListItem(title, subtitle?)
Steps(items: StepsItem[]) - phased plan or roadmap
StepsItem(title, details)
TagBlock(tags: string[], size?: "sm"|"md"|"lg")
Separator()
Table(columns: Col[]) - column-oriented table
Col(label, data: array, type?: "string"|"number") - one column with its own data array
BarChart(labels: string[], series: Series[], variant?: "grouped"|"stacked", xLabel?, yLabel?) - compare categories
LineChart(labels: string[], series: Series[], variant?: "linear"|"natural"|"step", xLabel?, yLabel?) - trend over time
AreaChart(labels: string[], series: Series[], variant?: "linear"|"natural"|"step", xLabel?, yLabel?) - cumulative totals over time
Series(category, values: number[])
EntityList(rows: {left, right}[], size?: "small"|"default") - two-column label/value list
OverviewCardBlock(items: OverviewCardItem[], layout?: "grid") - KPI tiles, 2 per row
OverviewCardItem(id, top: Text, bottom?: MetricIndicatorInline) - one KPI tile
Text("text", value, subtext?) - label line inside a tile
MetricIndicatorInline(value, subtext?) - headline number inside a tile

Design rules:
- LEFT column = "Our view": present EVERY bullet you are given, word for word (you may group them under InlineHeader labels, use a numbered ListBlock, Steps for phases, or a TextCallout for a bullet that is a caveat or risk). The frame already prints the column labels "Our view" and "Evidence and numbers": do not add them. Show each bullet once. No tables, charts, tiles or key-value lists in LEFT: they go in RIGHT.
- RIGHT column = "Evidence and numbers": pick the components that make the data clearest: charts for series, Table or EntityList for rows, OverviewCardBlock tiles for 2-4 headline numbers, TextCallout for warnings. Keep every number exactly as given; if a chart is given, draw it with the same labels and values. Draw a chart ONLY when the slide gives "chart" data; never build one from the facts. Never add, subtract or total figures yourself: every total you show must be one given in the facts (they already add up).
- Use ONLY the text and numbers provided. Never invent numbers, sources, percentages or targets.
- Slides are 16:9: keep each column compact (no more than about 6 components; short labels).
"""

EXAMPLE = """Example reply shape (content is illustrative only):
LEFT
root = Card([view, risk])
view = ListBlock([p1, p2], "number")
p1 = ListItem("First bullet exactly as given")
p2 = ListItem("Second bullet exactly as given")
risk = TextCallout("warning", "Caveat", "Third bullet exactly as given")
RIGHT
root = Card([tiles, chart, notes])
tiles = OverviewCardBlock([t1, t2], "grid")
t1 = OverviewCardItem("t1", Text("text", "Investment"), MetricIndicatorInline("$4.7M"))
t2 = OverviewCardItem("t2", Text("text", "Payback"), MetricIndicatorInline("Month 20"))
chart = BarChart(["Year 1", "Year 2"], [s1], "grouped", null, "$M")
s1 = Series("Net benefit ($M)", [1.5, 6.3])
notes = MarkDownRenderer("- Fact one as given\\n- Fact two as given", "clear")
"""


# ---------------------------------------------------------------- parser
TOK = re.compile(r'(?P<str>"(?:[^"\\\n]|\\.)*")|(?P<num>-?\d+(?:\.\d+)?)|(?P<id>[A-Za-z_][A-Za-z0-9_]*)'
                 r'|(?P<p>[()\[\]{},:=])|(?P<nl>\n)|(?P<ws>[ \t\r]+)|(?P<bad>.)')


class ParseError(ValueError):
    pass


def _tokens(src):
    for m in TOK.finditer(src):
        k = m.lastgroup
        if k == "ws":
            continue
        if k == "bad":
            raise ParseError(f"unexpected character {m.group()!r}")
        yield k, m.group()


class _P:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else ("eof", "")

    def take(self, val=None):
        k, v = self.peek()
        if val is not None and v != val:
            raise ParseError(f"expected {val!r}, got {v!r}")
        self.i += 1
        return k, v

    def skip_nl(self):
        while self.peek()[0] == "nl":
            self.i += 1

    def expr(self):
        self.skip_nl()
        k, v = self.take()
        if k == "str":
            return ("str", json.loads(v))
        if k == "num":
            return ("num", float(v))
        if k == "id":
            if v in ("true", "false"):
                return ("bool", v == "true")
            if v == "null":
                return ("null", None)
            if self.peek()[1] == "(":
                self.take("(")
                return ("call", v, self.items(")"))
            return ("ref", v)
        if v == "[":
            return ("arr", self.items("]"))
        if v == "{":
            obj = {}
            self.skip_nl()
            while self.peek()[1] != "}":
                key = self.take()[1].strip('"')
                self.take(":")
                obj[key] = self.expr()
                self.skip_nl()
                if self.peek()[1] == ",":
                    self.take(","); self.skip_nl()
            self.take("}")
            return ("obj", obj)
        raise ParseError(f"unexpected {v!r}")

    def items(self, close):
        out = []
        self.skip_nl()
        while self.peek()[1] != close:
            if self.peek()[0] == "eof":
                raise ParseError(f"missing {close!r}")
            if self.peek()[1] == ":":
                raise ParseError("named arguments (name: value) are not allowed; arguments are positional")
            nxt = self.t[self.i + 1] if self.i + 1 < len(self.t) else ("eof", "")
            if close == ")" and self.peek()[0] == "id" and nxt[1] == "=":
                self.i += 2              # Table(columns=[...]) -> Table([...]): kept in written order, then type-checked
            out.append(self.expr())
            self.skip_nl()
            if self.peek()[1] == ",":
                self.take(","); self.skip_nl()
            elif self.peek()[1] == ":":
                raise ParseError("named arguments (name: value) are not allowed; arguments are positional")
        self.take(close)
        return out


def parse(src: str) -> dict:
    """OpenUI Lang program -> {name: node}. Raises ParseError."""
    p, stmts = _P(list(_tokens(src))), {}
    while True:
        p.skip_nl()
        k, v = p.peek()
        if k == "eof":
            return stmts
        if k != "id":
            raise ParseError(f"statement must start with a name, got {v!r}")
        p.take()
        p.take("=")
        stmts[v] = p.expr()
        if p.peek()[0] not in ("nl", "eof"):
            raise ParseError(f"one statement per line (after {v})")


def split_reply(raw: str):
    raw = re.sub(r"```[a-zA-Z-]*", "", raw)
    m = re.search(r"^\W*LEFT\W*$(.*?)^\W*RIGHT\W*$(.*)", raw, re.S | re.M | re.I)
    if not m:
        raise ParseError("reply must contain a LEFT program and a RIGHT program, each on its own marker line")
    return m.group(1).strip(), m.group(2).strip()


# ---------------------------------------------------------------- checks
def _walk(stmts, node, seen, visit):
    """Depth-first over a node, following references. visit(node) for every non-ref node."""
    kind = node[0]
    if kind == "ref":
        if node[1] in seen:
            return
        seen.add(node[1])
        if node[1] in stmts:
            _walk(stmts, stmts[node[1]], seen, visit)
        return
    visit(node)
    kids = node[2] if kind == "call" else node[1] if kind == "arr" else node[1].values() if kind == "obj" else []
    for k in kids:
        _walk(stmts, k, seen, visit)


def _resolve(stmts, node, depth=0):
    while node[0] == "ref" and node[1] in stmts and depth < 20:
        node, depth = stmts[node[1]], depth + 1
    return node


def _type_ok(stmts, node, t):
    node = _resolve(stmts, node)
    if t == "any":
        return True
    if t == "str":
        return node[0] == "str"
    if t == "num":
        return node[0] == "num"
    if t == "obj":
        return node[0] == "obj"
    if t.startswith("enum:"):
        return node[0] == "str" and node[1] in t[5:].split("|")
    if t.startswith("arr:"):
        return node[0] == "arr" and all(_type_ok(stmts, x, t[4:]) for x in node[1])
    return node[0] == "call" and node[1] in t.split("|")


def dump_node(n) -> str:
    k = n[0]
    if k == "str":
        return json.dumps(n[1], ensure_ascii=False)
    if k == "num":
        return _num(n[1])
    if k == "bool":
        return "true" if n[1] else "false"
    if k == "null":
        return "null"
    if k == "ref":
        return n[1]
    if k == "arr":
        return "[" + ", ".join(dump_node(x) for x in n[1]) + "]"
    if k == "obj":
        return "{" + ", ".join(f"{key}: {dump_node(v)}" for key, v in n[1].items()) + "}"
    return f"{n[1]}(" + ", ".join(dump_node(x) for x in n[2]) + ")"


def dump(stmts) -> str:
    """AST -> OpenUI Lang, root first (the order the spec recommends for streaming)."""
    order = ["root"] + [k for k in stmts if k != "root"]
    return "\n".join(f"{k} = {dump_node(stmts[k])}" for k in order if k in stmts)


TABLE_PAGE = 10      # the library's Table shows 10 rows and pages the rest behind arrows, which a PDF cannot click


def split_tables(stmts) -> list:
    """Page-safe tables: a Table longer than TABLE_PAGE rows becomes consecutive Tables of at most TABLE_PAGE rows."""
    done = []
    for name in [k for k, v in stmts.items() if v[0] == "call" and v[1] == "Table"]:
        node = stmts[name]
        if not node[2] or _resolve(stmts, node[2][0])[0] != "arr":
            continue
        cols = [_resolve(stmts, c) for c in _resolve(stmts, node[2][0])[1]]
        if not cols or any(c[:2] != ("call", "Col") or len(c[2]) < 2 or _resolve(stmts, c[2][1])[0] != "arr" for c in cols):
            continue
        data = [_resolve(stmts, c[2][1])[1] for c in cols]
        n = max(len(d) for d in data)
        if n <= TABLE_PAGE:
            continue
        parts = []
        for i, start in enumerate(range(0, n, TABLE_PAGE)):
            part = f"{name}P{i + 1}" if i else name
            stmts[part] = ("call", "Table", [("arr", [("call", "Col", [c[2][0], ("arr", d[start:start + TABLE_PAGE])] + c[2][2:])
                                                       for c, d in zip(cols, data)])])
            parts.append(part)
        for v in stmts.values():                       # put the extra parts right after the original in every list
            for arr in ([v] if v[0] == "arr" else [a for a in (v[2] if v[0] == "call" else []) if a[0] == "arr"]):
                items = arr[1]
                for j in range(len(items) - 1, -1, -1):
                    if items[j] == ("ref", name):
                        items[j + 1:j + 1] = [("ref", p) for p in parts[1:]]
        done.append(f"split {name} ({n} rows) into {len(parts)} tables")
    if done:                                           # the original Col statements are now inlined copies
        used = set()
        _walk(stmts, ("ref", "root"), used, lambda n: None)
        for k in [k for k in stmts if k not in used and k != "root"]:
            del stmts[k]
    return done


def repair(stmts) -> list:
    """Deterministic fixes for known positional slips; the content is untouched. Returns what was fixed."""
    fixed = []

    def visit(n):
        if n[0] == "call" and n[1] in ("Text", "BoldText") and n[2]:
            first = n[2][0]
            if first[0] == "str" and first[1] not in ("text", "number"):
                n[2].insert(0, ("str", "text"))
                fixed.append(f"{n[1]}: added the missing variant argument")
    for node in stmts.values():
        _walk(stmts, node, set(), visit)
    # the frame already prints the column labels: drop headings that only repeat them
    frame = {"our view", "evidence and numbers"}
    drop = {k for k, v in stmts.items() if k != "root" and v[0] == "call" and v[1] in ("InlineHeader", "CardHeader")
            and v[2] and v[2][0][0] == "str" and _norm(v[2][0][1]) in frame}
    if drop:
        for v in stmts.values():
            if v[0] == "call" and v[1] == "Card" and v[2] and v[2][0][0] == "arr":
                v[2][0][1][:] = [x for x in v[2][0][1] if not (x[0] == "ref" and x[1] in drop)]
        for k in drop:
            del stmts[k]
        fixed.append(f"removed heading(s) repeating the column label: {sorted(drop)}")
    # a bare ListItem among a Card's children: join the list just before it, or wrap it in its own list
    for v in list(stmts.values()):
        if v[0] == "call" and v[1] == "Card" and v[2] and v[2][0][0] == "arr":
            kids, out = v[2][0][1], []
            for x in kids:
                n = _resolve(stmts, x)
                if n[0] == "call" and n[1] == "ListItem":
                    prev = _resolve(stmts, out[-1]) if out else None
                    if prev and prev[0] == "call" and prev[1] == "ListBlock" and prev[2] and prev[2][0][0] == "arr":
                        prev[2][0][1].append(x)
                    else:
                        out.append(("call", "ListBlock", [("arr", [x]), ("str", "number")]))
                    fixed.append("moved a loose ListItem into a ListBlock")
                else:
                    out.append(x)
            kids[:] = out
    # names defined but never used would not render; drop them (a dropped bullet is still caught by check_content)
    if "root" in stmts:
        used = set()
        _walk(stmts, ("ref", "root"), used, lambda n: None)          # the seen-set collects every reachable name
        dead = [k for k in stmts if k != "root" and k not in used]
        for k in dead:
            del stmts[k]
        if dead:
            fixed.append(f"removed unused definitions: {dead}")
    return fixed


def check_program(stmts) -> list:
    """Structural problems: root, unknown components, argument types, dangling or unused names."""
    probs = []
    if "root" not in stmts:
        return ["no `root = Card([...])` statement"]
    if _resolve(stmts, stmts["root"])[:2] != ("call", "Card"):
        probs.append("root must be Card([...])")
    used, refs = set(), set()

    def visit(n):
        if n[0] == "call":
            name, args = n[1], n[2]
            spec = SPEC.get(name)
            if spec is None:
                probs.append(f"unknown component {name} (use only the listed components)")
                return
            if len(args) > len(spec):
                probs.append(f"{name} takes at most {len(spec)} arguments, got {len(args)}")
            for i, (t, req) in enumerate(spec):
                if i >= len(args):
                    if req:
                        probs.append(f"{name} is missing required argument {i + 1}")
                    continue
                a = _resolve(stmts, args[i])
                if a[0] == "null" and not req:
                    continue
                if not _type_ok(stmts, args[i], t):
                    probs.append(f"{name} argument {i + 1} should be {t.replace('arr:', 'array of ').replace('enum:', 'one of ')}")
    _walk(stmts, ("ref", "root"), used, visit)
    # dangling references
    for node in stmts.values():
        def find_refs(n):
            if n[0] == "ref":
                refs.add(n[1]); return
            kids = n[2] if n[0] == "call" else n[1] if n[0] == "arr" else n[1].values() if n[0] == "obj" else []
            for k in kids:
                find_refs(k)
        find_refs(node)
    for r in sorted(refs - set(stmts)):
        probs.append(f"`{r}` is used but never defined")
    for name in sorted(set(stmts) - used - {"root"}):
        probs.append(f"`{name}` is defined but not reachable from root (it would not render)")
    return list(dict.fromkeys(probs))


def _strings_and_data(stmts):
    """All string literals and all numbers inside arrays (chart/table data), reachable from root."""
    strs, data = [], []

    def visit(n):
        if n[0] == "str":
            strs.append(n[1])
        elif n[0] == "arr":
            data.extend(_resolve(stmts, x)[1] for x in n[1] if _resolve(stmts, x)[0] == "num")
    _walk(stmts, ("ref", "root"), set(), visit)
    return strs, data


def _norm(s):
    return re.sub(r"[\s*_`#>-]+", " ", s).strip().lower()


def check_content(ctx, slide, left, right) -> list:
    """Content guardrails: bullets kept, numbers grounded, data kept, no banned phrases or over-claims."""
    probs = []
    pool = guardrails.allowed_numbers(ctx, slide)
    names = wording.id_names(ctx)
    # text the agents already wrote and checked; only what the composer adds is checked again
    known = sorted({*slide["left"], *(f["text"] for f in slide["right"]),
                    *(str(c) for row in (slide.get("table") or []) for c in row)}, key=len, reverse=True)
    for col, stmts in (("LEFT", left), ("RIGHT", right)):
        strs, data = _strings_and_data(stmts)
        new = []
        for x in strs:
            for k in known:
                if len(k) > 3:
                    x = x.replace(k, " ")
            new.append(x)
        text = " | ".join(new)
        bad = guardrails.ungrounded(text, pool)
        bad += [v for v in data if not (v == int(v) and 0 <= v <= 12)          # same small-count allowance as text
                and not any(abs(v - p) <= max(0.051, 0.005 * abs(p)) for p in pool)]
        if bad:
            probs.append(f"{col}: numbers not in the slide's facts: {sorted(set(bad))[:6]}")
        seen = {}
        for x in strs:
            key = _norm(x)
            if len(key) > 25:
                seen[key] = seen.get(key, 0) + 1
        dup = [k for k, c in seen.items() if c > 1]
        if dup:
            probs.append(f"{col}: the same text appears twice; show each point once: {dup[0][:60]!r}")
        decided = re.findall(r"(?<!not )(?<!un)\b(approved|signed off|agreed|secured)\b", text, re.I)
        if decided:
            probs.append(f"{col}: {decided[0]!r} claims a client decision that has not been made; the deck asks for it")
        hits = guardrails.banned_phrases(text) + guardrails.overclaims(ctx, text)
        if hits:
            probs.append(f"{col}: banned or over-claiming wording: {hits[:3]}")
        added = [x for x in new if x.strip()]
        for p in wording.scope_claim_problems(added, ctx, slide) + wording.hypothesis_problems(added, slide):
            probs.append(f"{col}: {p}")
        leaks = wording.id_leaks(text, names)
        if leaks:
            probs.append(f"{col}: internal ids {leaks} in text; use the names instead")
    # one point, one place: a fact sits in RIGHT only, and nothing is shown in both columns
    lstrs = _strings_and_data(left)[0]
    rkeys = {_norm(x) for x in _strings_and_data(right)[0] if len(_norm(x)) > 25}
    cross = [x for x in lstrs if len(_norm(x)) > 25 and _norm(x) in rkeys]
    if cross:
        probs.append(f"LEFT and RIGHT both show {cross[0][:60]!r}; show each point once")
    bullets, ljoined = {_norm(b) for b in slide["left"]}, _norm(" ".join(lstrs))
    placed = [f["text"] for f in slide["right"] if _norm(f["text"]) not in bullets and _norm(f["text"]) in ljoined]
    if placed:
        probs.append(f"LEFT: {placed[0][:60]!r} is a fact; it belongs in the RIGHT column only")
    ltext = _norm(" ".join(_strings_and_data(left)[0]))
    for b in slide["left"]:
        if _norm(b) not in ltext:
            probs.append(f"LEFT: bullet missing or reworded: {b[:70]!r}")
    rstrs, rdata = _strings_and_data(right)
    rnums = guardrails.numbers(" ".join(rstrs)) + rdata
    for f in missing_facts(slide, right):
        probs.append(f"{DROPPED}{f!r}")
    from .figures import shown
    S = shown(ctx.model) if "invest_total" in (ctx.model or {}) else None
    for col, stmts in (("LEFT", left), ("RIGHT", right)):
        for d in guardrails.equation_errors(" | ".join(_strings_and_data(stmts)[0]), S):
            probs.append(f"{col}: arithmetic: {d}; use the figures exactly as given, do not compute new totals")
    in_left = sorted({n[1] for n in _calls(left) if n[1] in DATA.split("|")})
    if in_left:
        probs.append(f"LEFT: {in_left[0]} belongs in the RIGHT column; LEFT is the written view only (lists, steps, callouts, text)")
    drawn = [n[1] for n in _calls(left) + _calls(right) if n[0] == "call" and n[1] in CHARTS]
    if drawn and not slide.get("chart"):
        # a chart built from loose facts invents a shape (a timeline, a trend) the value model never produced
        probs.append(f"{drawn[0]}: this slide has no chart data; do not draw a chart, use tiles, a table or text")
    if slide.get("chart"):
        has_chart = any(n[0] == "call" and n[1] in CHARTS for n in _calls(right))
        if not has_chart:
            probs.append("RIGHT: the slide has chart data; draw it with a chart component")
        for c in slide["chart"]["categories"]:
            if _norm(str(c)) not in _norm(" ".join(rstrs)):
                probs.append(f"RIGHT: chart label {c!r} missing")
        for name, vals in slide["chart"]["series"].items():
            for v in vals:
                if not any(abs(float(v) - x) <= 1e-6 + 0.005 * abs(float(v)) for x in rdata):   # drawn, not just mentioned
                    probs.append(f"RIGHT: chart value {v} of series {name!r} missing")
                    break
    if slide.get("table"):
        rt = _norm(" ".join(rstrs))
        for row in slide["table"][1:]:
            if not any(_norm(str(c)) in rt for c in row[:2] if str(c).strip()):     # a row is named by its id or its label
                probs.append(f"RIGHT: table row {str(row[0])[:40]!r} missing")
    return probs


DROPPED = "RIGHT: fact dropped or its numbers changed; include it word for word: "


def missing_facts(slide, right) -> list:
    """Right-column facts whose numbers do not all appear in the RIGHT program."""
    rstrs, rdata = _strings_and_data(right)
    rnums = guardrails.numbers(" ".join(rstrs)) + rdata
    return [f["text"] for f in slide["right"]
            if any(not any(abs(v - x) <= 1e-6 + 0.005 * abs(v) for x in rnums) for v in guardrails.numbers(f["text"]))]


def add_missing_facts(right, facts) -> bool:
    """Deterministic repair: keep the model's layout and append the facts it left out, word for word."""
    root = _resolve(right, right.get("root", ("null", None)))
    if root[:2] != ("call", "Card") or not root[2] or root[2][0][0] != "arr":
        return False
    name = "keptFacts"
    while name in right:
        name += "X"
    right[name] = ("call", "MarkDownRenderer", [("str", "\n".join(f"- {f}" for f in facts)), ("str", "clear")])
    root[2][0][1].append(("ref", name))
    return True


def _calls(stmts):
    out = []
    _walk(stmts, ("ref", "root"), set(), lambda n: out.append(n) if n[0] == "call" else None)
    return out


# ---------------------------------------------------------------- deterministic layout
def _q(s):
    return json.dumps(str(s), ensure_ascii=False)


def _num(v):
    v = float(v)
    return str(int(v)) if v == int(v) else repr(round(v, 4))


def fallback(slide):
    """Layout from code, used when the model's programs fail the checks three times."""
    left = ["root = Card([view])",
            "view = MarkDownRenderer(" + _q("\n".join(f"- {b}" for b in slide["left"])) + ', "clear")']
    kids, lines = [], []
    if slide.get("chart"):
        ch = slide["chart"]
        comp = {"cumulative_position": "LineChart"}.get(ch.get("type"), "BarChart")
        names = []
        for i, (name, vals) in enumerate(ch["series"].items()):
            names.append(f"s{i}")
            lines.append(f"s{i} = Series({_q(name)}, [{', '.join(_num(v) for v in vals)}])")
        tail = ", null, null, null, 220"   # compact height for 16:9
        lines.insert(0, f"chart = {comp}([{', '.join(_q(c) for c in ch['categories'])}], [{', '.join(names)}]{tail})")
        kids.append("chart")
    if slide.get("table"):
        hdr, rows = slide["table"][0], slide["table"][1:]
        cols = []
        for j, h in enumerate(hdr):
            cols.append(f"c{j}")
            lines.append(f"c{j} = Col({_q(h)}, [{', '.join(_q(r[j]) for r in rows)}])")
        lines.insert(0, f"table = Table([{', '.join(cols)}])")
        kids.append("table")
    if slide["right"]:
        lines.append("facts = MarkDownRenderer(" + _q("\n".join(f"- {f['text']}" for f in slide["right"])) + ', "clear")')
        kids.append("facts")
    right = [f"root = Card([{', '.join(kids)}])"] + lines
    return "\n".join(left), "\n".join(right)


# ---------------------------------------------------------------- composer
def _slide_brief(ctx, s):
    d = {"title": s["title"], "role": s.get("role", s["key"]), "purpose": s.get("purpose", ""),
         "left_bullets": s["left"], "facts": [f["text"] for f in s["right"]]}
    if s.get("chart"):
        d["chart"] = {"kind": s["chart"].get("type"), "labels": s["chart"]["categories"], "series": s["chart"]["series"]}
    if s.get("table"):
        d["table"] = {"header": s["table"][0], "rows": s["table"][1:]}
    return d


def compose_slide(ctx, slide, llm, tries=3, log=print):
    brief = json.dumps(_slide_brief(ctx, slide), ensure_ascii=False, indent=1)
    base = f"{EXAMPLE}\nSLIDE (title is shown above the two columns by the frame; do not repeat it):\n{brief}\n\nWrite the LEFT and RIGHT programs."
    prompt, attempts = base, []
    for n in range(1, tries + 1):
        t0, raw = time.time(), ""
        try:
            raw = llm.chat(SYSTEM, prompt, fmt=None)
            llm._trace(SYSTEM, prompt, raw)
            lsrc, rsrc = split_reply(raw)
            left, right = parse(lsrc), parse(rsrc)
            if repair(left) + repair(right):
                lsrc, rsrc = dump(left), dump(right)
            probs = [f"LEFT: {p}" for p in check_program(left)] + [f"RIGHT: {p}" for p in check_program(right)]
            if not probs:
                probs = check_content(ctx, slide, left, right)
            if probs and all(p.startswith(DROPPED) for p in probs) and add_missing_facts(right, missing_facts(slide, right)):
                if not check_program(right) and not check_content(ctx, slide, left, right):
                    rsrc, probs = dump(right), []
                    attempts.append({"try": n, "seconds": round(time.time() - t0), "problems": [], "repaired": "appended dropped facts"})
                    return {"left": lsrc, "right": rsrc, "source": f"llm{'' if n == 1 else f'-retry{n - 1}'}+facts", "attempts": attempts}
        except (ParseError, LLMError) as e:
            lsrc, rsrc, probs = "", "", [f"{type(e).__name__}: {e}"]
        attempts.append({"try": n, "seconds": round(time.time() - t0), "problems": probs})
        if not probs:
            return {"left": lsrc, "right": rsrc, "source": "llm" if n == 1 else f"llm-retry{n - 1}", "attempts": attempts}
        log(f"           {slide['id']} try {n}: {len(probs)} problem(s), e.g. {probs[0][:110]}")
        prompt = base + "\n\nYour previous reply had these problems; fix them and reply again in full:\n- " + "\n- ".join(probs[:8])
    lsrc, rsrc = fallback(slide)
    return {"left": lsrc, "right": rsrc, "source": "fallback", "attempts": attempts}


def compose(ctx, out: Path, log=print, only=None) -> dict:
    """Write openui.json and deck.html into out. Always uses the local Ollama model (OLLAMA_MODEL).
    only: slide ids to recompose; the others keep their saved layout from openui.json."""
    llm = OllamaLLM("ui", config.UI_MODEL)
    llm.trace_path = out / "llm_trace.jsonl"
    log(f"[ui]       OpenUI composer on Ollama {llm.model}")
    prev = {}
    if only and (out / "openui.json").exists():
        prev = {x["id"]: x for x in json.loads((out / "openui.json").read_text(encoding="utf-8"))["slides"]}
    t0, slides = time.time(), []
    for s in ctx.slides:
        if s["id"] in prev and s["id"] not in only:
            slides.append(prev[s["id"]])
            continue
        r = compose_slide(ctx, s, llm, log=log)
        log(f"           {s['id']}: {r['source']}")
        slides.append({"id": s["id"], **r})
    doc = {"model": llm.model, "bundle": BUNDLE, "seconds": round(time.time() - t0), "slides": slides}
    (out / "openui.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "deck.html").write_text(html(ctx, doc), encoding="utf-8")
    pdf = export_pdf(out)
    log(f"[ui]       {'PDF: ' + str(pdf) if pdf else 'no Edge/Chrome found: open deck.html and print to PDF'}")
    return {"ui_model": llm.model, "ui_seconds": doc["seconds"], "ui_pdf": pdf.name if pdf else None,
            "ui_sources": {k: sum(1 for x in slides if x["source"] == k) for k in sorted({x["source"] for x in slides})}}


def render_saved(ctx, out: Path):
    """Rebuild deck.html and the PDF from a saved openui.json (no LLM calls)."""
    doc = json.loads((out / "openui.json").read_text(encoding="utf-8"))
    (out / "deck.html").write_text(html(ctx, doc), encoding="utf-8")
    return export_pdf(out)


BROWSERS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"]


def export_pdf(out: Path):
    """deck.html -> deck_openui.pdf, one fixed 16:9 page per slide (headless Edge/Chrome, no new install).
    Returns the PDF path, or None if no Chromium browser is found."""
    import shutil
    import subprocess
    import tempfile
    exe = os.getenv("CHROME_PATH") or next((b for b in BROWSERS if Path(b).exists()), None) \
        or shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chromium")
    if not exe:
        return None
    pdf = (out / "deck_openui.pdf").resolve()
    pdf.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as prof:      # throwaway profile: never touches the user's browser
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={prof}",
                        "--no-pdf-header-footer", "--virtual-time-budget=30000", "--run-all-compositor-stages-before-draw",
                        f"--print-to-pdf={pdf}", (out / "deck.html").resolve().as_uri()],
                       capture_output=True, timeout=180)
    return pdf if pdf.exists() else None


# ---------------------------------------------------------------- page
def html(ctx, doc) -> str:
    unverified = {k for k, e in ctx.evidence.items() if e["mock"] or not e["verified"] and e["kind"] == "benchmark"}
    by_id = {x["id"]: x for x in doc["slides"]}
    data = []
    for n, s in enumerate(ctx.slides, 1):
        u = by_id[s["id"]]
        flags = []
        if any(e in unverified for e in s["ev_ids"]):
            flags.append("Benchmarks are illustrative (mock data) and unverified")
        if any(e.startswith("MODEL") for e in s["ev_ids"]):
            flags.append("Model outputs depend on stated assumptions")
        # The library's HorizontalBarChart folds rows behind a "show more" toggle, which a fixed page cannot show.
        # Same positional arguments as BarChart, so draw it vertically.
        u = {**u, **{k: re.sub(r"\bHorizontalBarChart\(", "BarChart(", u[k]) for k in ("left", "right")}}
        for k in ("left", "right"):                 # deterministic repairs also apply to saved layouts
            try:
                st = parse(u[k])
                if repair(st) + split_tables(st):
                    u[k] = dump(st)
            except ParseError:
                pass
        data.append({"n": n, "id": s["id"], "title": s["title"], "left": u["left"], "right": u["right"],
                     "source": u["source"], "req": s["req_ids"], "ev": s["ev_ids"], "flags": flags})
    client = ctx.rfp.get("client", {})
    name = client.get("name", "Client") if isinstance(client, dict) else str(client)
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return (PAGE.replace("__BUNDLE__", doc["bundle"]).replace("__TITLE__", f"{name}: proposal (OpenUI)")
            .replace("__MODEL__", doc["model"]).replace("__DATA__", payload))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="__BUNDLE__/openui-styles.css">
<style>
 body{margin:0;background:#e9edf2;font-family:Segoe UI,Arial,sans-serif;color:#222}
 header.top{max-width:1280px;margin:16px auto 0;padding:0 8px;display:flex;justify-content:space-between;align-items:baseline;font-size:13px;color:#555}
 header.top label{cursor:pointer}
 .slide{width:1280px;height:720px;margin:16px auto;background:#fff;box-shadow:0 2px 10px rgba(0,0,0,.12);
        display:grid;grid-template-rows:auto 1fr auto;padding:22px 34px 10px;box-sizing:border-box;overflow:hidden}
 .slide h1{margin:0 0 6px;font-size:28px;color:#14284b;line-height:1.15}
 .slide .rule{height:3px;background:#e07a10;margin-bottom:10px}
 .cols{display:grid;grid-template-columns:1fr 1fr;gap:28px;min-height:0}
 .col{min-height:0;overflow:hidden;display:flex;flex-direction:column}
 .mount{transform-origin:top left}
 .mount td,.mount th{white-space:normal!important;overflow-wrap:break-word}
 .mount table{width:100%!important;table-layout:auto}
 .col .lab{font-size:11px;font-weight:700;letter-spacing:.06em;color:#e07a10;margin-bottom:4px}
 .col.over{outline:2px dashed #c0392b}
 .foot{display:flex;justify-content:space-between;font-size:11px;color:#777;padding-top:6px;gap:12px}
 .err{color:#a00;font-size:12px;white-space:pre-wrap}
 details.src{display:none;max-width:1280px;margin:-10px auto 16px;font-size:12px}
 body.showsrc details.src{display:block}
 details.src pre{background:#f6f8fa;padding:8px;overflow:auto;max-height:300px}
 @page{size:1280px 720px;margin:0}
 @media print{body{background:#fff}header.top,details.src{display:none!important}.slide{margin:0;box-shadow:none;break-after:page;page-break-after:always}.col.over{outline:none}}
</style></head>
<body>
<header class="top"><span><b>__TITLE__</b>: slide layouts composed by Ollama <code>__MODEL__</code> in OpenUI Lang</span>
<label><input type="checkbox" id="showsrc"> show OpenUI source</label></header>
<main id="deck"></main>
<script src="__BUNDLE__/openui-bundle.min.js"></script>
<script>
const SLIDES = __DATA__;
const deck = document.getElementById('deck');
window.__openuiErrors = [];
document.getElementById('showsrc').onchange = e => document.body.classList.toggle('showsrc', e.target.checked);
function esc(s){return String(s).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'})[c]);}
if (!window.__OpenUI) {
  deck.innerHTML = '<p class="err">Could not load the OpenUI browser bundle from jsDelivr (offline?). The PowerPoint deck in this folder has the same content.</p>';
} else {
  const { React, createRoot, Renderer, openuiChatLibrary } = window.__OpenUI;
  for (const s of SLIDES) {
    const el = document.createElement('section');
    el.className = 'slide'; el.id = s.id;
    el.innerHTML = `<div><h1>${esc(s.title)}</h1><div class="rule"></div></div>
      <div class="cols"><div class="col" data-col="left"><div class="lab">OUR VIEW</div><div class="mount"></div></div>
      <div class="col" data-col="right"><div class="lab">EVIDENCE AND NUMBERS</div><div class="mount"></div></div></div>
      <div class="foot"><span>Trace: ${esc(s.req.join(' '))} | Evidence: ${esc(s.ev.join(' ') || 'see slides cited')}${s.flags.length ? ' | ' + esc(s.flags.join('; ')) : ''}</span>
      <span>${s.n}</span></div>`;
    deck.appendChild(el);
    const src = document.createElement('details'); src.className = 'src';
    src.innerHTML = `<summary>${s.id} OpenUI source (${esc(s.source)})</summary><pre>LEFT\\n${esc(s.left)}\\n\\nRIGHT\\n${esc(s.right)}</pre>`;
    deck.appendChild(src);
    for (const side of ['left', 'right']) {
      const mount = el.querySelector(`[data-col="${side}"] .mount`);
      const onError = errs => { if (errs && errs.length) { window.__openuiErrors.push({slide: s.id, side, errs: errs.map(e => e.message || e.code || String(e))});
        mount.insertAdjacentHTML('beforeend', `<div class="err">${esc(errs.map(e => e.message || e.code).join('\\n'))}</div>`); } };
      createRoot(mount).render(React.createElement(Renderer, { response: s[side], library: openuiChatLibrary, isStreaming: false, onError }));
    }
  }
  // Fit every column inside its fixed 16:9 frame: shrink (CSS zoom) until nothing would need scrolling.
  window.__fit = [];
  function fit() {
    // a slide cannot scroll: unfold any scroll box inside a component (long bar charts, wide tables)
    for (const e of document.querySelectorAll('.mount *')) {
      const cs = getComputedStyle(e);
      if (/(auto|scroll)/.test(cs.overflowY + cs.overflowX) && (e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2)) {
        e.style.overflow = 'visible'; e.style.maxHeight = 'none'; e.style.height = 'auto';
      }
    }
    for (const col of document.querySelectorAll('.col')) {
      const m = col.querySelector('.mount'), lab = col.querySelector('.lab');
      const room = col.clientHeight - lab.offsetHeight - 4;
      let z = 1; m.style.zoom = 1;
      const h = () => m.getBoundingClientRect().height;
      if (h() < room * 0.8) { z = Math.min(1.2, Math.floor(room / h() * 100) / 100 - 0.02); m.style.zoom = z; }  // short column: use the page
      while (h() > room && z > 0.5) { z = Math.round((z - 0.04) * 100) / 100; m.style.zoom = z; }
      const over = h() > room + 2;
      col.classList.toggle('over', over);
      const hidden = [...m.querySelectorAll('*')].filter(e => { const cs = getComputedStyle(e);
        return /(auto|scroll|hidden)/.test(cs.overflowY + cs.overflowX) && (e.scrollHeight > e.clientHeight + 4 || e.scrollWidth > e.clientWidth + 4); }).length;
      window.__fit.push({slide: col.closest('.slide').id, side: col.dataset.col, zoom: z, over, hidden});
    }
    window.__fitDone = true;
  }
  setTimeout(fit, 2500);       // after charts have laid out
}
</script>
</body></html>
"""
