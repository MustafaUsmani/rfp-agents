"""Generic wording checks for text a model writes on a slide.

Nothing here knows the client or the deck: every check reads the slide's own facts, the RFP and the
model, so it works for any RFP. Used by the Strategy writer (retry with the problem), the deterministic
guardrails (violations the Engagement Lead routes back) and the OpenUI composer.

- humanize_ids / id_leaks: internal ids (K3, I4, BM-1, RFP-K6) never reach body text; names do
- hypothesis_problems: causes shown as hypotheses are worded as hypotheses, not as proven
- scope_claim_problems: 'excludes X' / 'limited to X' only when X appears in the facts or the RFP
- restates: a 'view' bullet that only copies a fact adds nothing
- title_problems: a title is a short so-what sentence, not the planner's instruction
- duration_problems: 'pilot in 30 days' when the facts tie the pilot to 90 days
"""
import re

STOP = set("""a an the and or of to in on for with by at from as is are was were be been being this that these those it its
we our you your they their them he she his her not no nor but if then than so such into onto over under about across per
via vs within without before after during each every all any some more most less least very can could may might will would
should must shall do does did done has have had also only just yet still first next new one two three year years month
months week weeks day days""".split())

UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "twelve": 12, "eighteen": 18, "thirty": 30, "sixty": 60, "ninety": 90}
DURATION = re.compile(r"\b(\d+|" + "|".join(WORDNUM) + r")[\s-]*(day|week|month|year)s?\b", re.I)


def _stem(w):
    w = w.lower().strip("'\".,;:()[]")
    for suf, rep in (("ies", "y"), ("es", ""), ("s", "")):
        if len(w) > 4 and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)] + rep
    return w


def content_words(text) -> list:
    return [_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z-]+", text) if len(w) > 2 and w.lower() not in STOP]


def _norm(s):
    return re.sub(r"[^a-z0-9$.%]+", " ", str(s).lower()).strip()


# --- internal ids -> names --------------------------------------------------------------------------
ID = re.compile(r"\b(?:[A-Z]{2,6}-)?[A-Z]{1,3}-?\d{1,2}\b")


def id_names(ctx) -> dict:
    """id -> readable name ('' = drop the id). Built from the RFP, the model and the evidence ledger."""
    m, rfp, names = getattr(ctx, "model", None) or {}, getattr(ctx, "rfp", None) or {}, {}
    for k in rfp.get("kpis", []):
        for p in ("", "RFP-", "KPI-"):
            names[p + k["id"]] = k["name"].split(" (")[0]
    for s in rfp.get("scope", []):
        names[s["id"]] = s["name"]
    for c in rfp.get("constraints", []):
        names[c["id"]] = names["CON-" + c["id"]] = ""
    for c in m.get("costs_funded", []) + m.get("costs_dropped", []):
        names[c["id"]] = names["COST-" + c["id"]] = c["name"]
    for L in m.get("levers", []):
        short = L["name"].split(" (")[0]
        names[L["id"]] = names["LEVER-" + L["id"]] = names["MODEL-" + L["id"]] = short
    for e, ev in (getattr(ctx, "evidence", None) or {}).items():             # benchmark / model / practice ids: the footer traces them
        names.setdefault(e, "the benchmark" if ev.get("kind") == "benchmark" else "")
    return names


def humanize_ids(text: str, names: dict) -> str:
    """Replace known internal ids with names; drop bracketed id lists such as '(K3, BM-1)'."""
    if not text or not names:
        return text

    def bracket(mt):
        inner = mt.group(1)
        rest = ID.sub(lambda x: "" if x.group(0) in names else x.group(0), inner)
        return "" if not re.sub(r"[\s,;/&+]|\b(and|see|per|ref|refs|cf)\b", "", rest, flags=re.I) else mt.group(0)

    text = re.sub(r"\s*[(\[]([^()\[\]]{1,80})[)\]]", bracket, text)

    def one(mt):
        i = mt.group(0)
        if i not in names:
            return i
        name = names[i]
        before, after = text[max(0, mt.start() - 60):mt.start()].lower(), text[mt.end():mt.end() + 60].lower()
        if not name or before.rstrip(" :-(").endswith(name.lower()) or after.lstrip(" :-(").startswith(name.lower()):
            return ""
        nw, nxt = name.split(), re.findall(r"[a-z][a-z-]*", after)[:3]
        pre = lambda w: w.lower()[:4]
        if nxt and len(nw[-1]) > 3 and pre(nxt[0]) == pre(nw[-1]):      # 'K6 accuracy' -> 'Forecast accuracy'
            return " ".join(nw[:-1])
        if len(nw) <= 2 and any(pre(w) == pre(x) for w in nw if len(w) > 3 for x in nxt):
            return ""                                                     # 'BM-1 leader benchmark' -> 'leader benchmark'
        return name

    text = ID.sub(one, text)
    text = re.sub(r"\b(per|see|from|in|via)\s+(?=[,.;:)]|$)", "", text)
    text = re.sub(r"\(\s*[,;]?\s*\)|\[\s*\]", "", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"([,;])\s*(?=[,;.])", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ,;")
    return text


def id_leaks(text: str, names: dict) -> list:
    return sorted({i for i in ID.findall(text or "") if i in names})


# --- hypotheses ------------------------------------------------------------------------------------
CERTAIN = re.compile(r"(?<!-)\b(indicat(?:e|es|ing|ed)|(?<!root )caus(?:e|es|ed|ing)|due to|because|failures?|fails?|"
                     r"driv(?:e|es|en|ing|ers?)|(?:primary|main|key) (?:causes?|drivers?|reasons?)|"
                     r"results? in|leads? to|proves?|shows? that|root causes? (?:is|are)|stems? from|stemming from|"
                     r"(?:is|are) (?:caused|explained) by|comes? from|is the reason)\b", re.I)
HEDGE = re.compile(r"\b(likely|unlikely|may|might|could|can|would|possibl[ey]|hypothes\w*|suggests?|appears?|seems?|"
                   r"to be (?:tested|confirmed|validated)|to test|to validate|probabl[ey]|potential(?:ly)?|"
                   r"test(?:s|ed|ing)?|validat\w*|we expect|we think|we believe|candidate)\b", re.I)


def shows_hypotheses(slide) -> bool:
    return any(str(r).startswith("RC-") for r in slide.get("fact_refs", [])) or \
        any(f.get("text", "").lower().startswith("hypothesis") for f in slide.get("right", []))


def hypothesis_problems(texts, slide) -> list:
    """On a slide that shows root-cause hypotheses, causal wording needs a hedge."""
    if not shows_hypotheses(slide):
        return []
    out = []
    for t in texts:
        m = CERTAIN.search(t or "")
        if m and not HEDGE.search(t):
            out.append(f"'{t[:60]}' states a cause as proven ({m.group(0)!r}); the facts are hypotheses: "
                       "say 'likely', 'may' or 'to be tested'")
    return out


# --- claims about scope ----------------------------------------------------------------------------
SCOPE_CLAIM = re.compile(r"\b(exclud(?:e|es|ed|ing)|out of scope|outside (?:the )?scope|limited to|only (?:covers?|includes?)|"
                         r"not (?:in|within) (?:the )?scope|in scope|scope (?:is|covers?|includes?))\b([^.;:|]{0,60})", re.I)


def support_text(ctx, slide) -> str:
    parts = [f.get("text", "") for f in slide.get("right", [])] + [str(c) for row in (slide.get("table") or []) for c in row]
    rfp = getattr(ctx, "rfp", None) or {}
    parts += [str(rfp.get("summary", ""))] + [f"{s['name']} {s['text']}" for s in rfp.get("scope", [])]
    parts += [c["text"] for c in rfp.get("constraints", [])] + [k["name"] for k in rfp.get("kpis", [])]
    parts += [str(x) for x in rfp.get("out_of_scope", [])] if isinstance(rfp.get("out_of_scope"), list) else []
    return " ".join(parts)


GENERIC = set("scope item area due constraint requirement rfp budget cap envelope plan programme program reason "
              "phase stage now later initially".split())


def scope_claim_problems(texts, ctx, slide) -> list:
    """'Scope excludes non-fresh categories' needs those words in the facts or the RFP; otherwise it is invented."""
    sup = set(content_words(support_text(ctx, slide))) | {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]+", support_text(ctx, slide))}
    out = []
    for t in texts:
        for m in SCOPE_CLAIM.finditer(t or ""):
            obj = [w for w in content_words(m.group(2)) if w not in GENERIC][:4]
            missing = [w for w in obj if w not in sup]
            if obj and missing:
                out.append(f"'{m.group(0).strip()[:60]}' is a scope claim with no support in the facts or the RFP "
                           f"({', '.join(missing)}); remove it or use the RFP's own scope")
    return out


# --- restating a fact ------------------------------------------------------------------------------
def restates(bullet: str, facts) -> bool:
    b = set(content_words(bullet))
    if len(b) < 3:
        return False
    for f in facts:
        fw = set(content_words(f))
        if _norm(bullet) == _norm(f) or (fw and len(b & fw) / len(b | fw) >= 0.8):
            return True
    return False


# --- titles ----------------------------------------------------------------------------------------
INSTRUCTION = re.compile(r"^\s*(present|define|show|demonstrate|identify|outline|summari[sz]e|highlight|explain|describe|"
                         r"detail|list|provide|review|establish|propose|introduce|discuss|illustrate|quantify|"
                         r"compare|assess|analy[sz]e|map)\b", re.I)
TITLE_WORDS = 14


def title_problems(title: str, purpose: str = "") -> list:
    t = (title or "").strip()
    if not t:
        return ["missing title"]
    out = []
    n = len(t.split())
    if n < 4:
        out.append(f"title '{t}' is a label; write a so-what sentence")
    if n > TITLE_WORDS:
        out.append(f"title has {n} words; max {TITLE_WORDS}")
    if INSTRUCTION.match(t):
        out.append(f"title '{t[:50]}' is an instruction ({INSTRUCTION.match(t).group(1)!r}); state the so-what instead")
    if purpose and (_norm(t) == _norm(purpose) or (len(t) > 30 and _norm(t) in _norm(purpose))):
        out.append("title copies the slide purpose; state the so-what instead")
    return out


# --- durations tied to the same subject ------------------------------------------------------------
def _days(num, unit):
    n = int(num) if num.isdigit() else WORDNUM[num.lower()]
    return n * UNIT_DAYS[unit.lower()]


def _clauses(text):
    return [c for c in re.split(r"[.;!?\n|]|,\s(?=[a-z])", text or "") if c.strip()]


def duration_map(facts) -> dict:
    """content word -> set of durations (days) the facts tie it to; only clauses with exactly one duration count."""
    out = {}
    for f in facts:
        for seg in re.split(r"[.;\n]", f):
            ds = {_days(n, u) for n, u in DURATION.findall(seg)}
            if len(ds) == 1:
                for w in content_words(DURATION.sub(" ", seg)):
                    out.setdefault(w, set()).update(ds)
    return out


def duration_problems(texts, facts) -> list:
    dm, out = duration_map(facts), []
    for t in texts:
        for c in _clauses(t):
            ds = {_days(n, u) for n, u in DURATION.findall(c)}
            if len(ds) != 1:
                continue
            d = ds.pop()
            wrong = [w for w in content_words(DURATION.sub(" ", c)) if w in dm and d not in dm[w]]
            if wrong:
                w = wrong[0]
                want = sorted(dm[w])[0]
                out.append(f"'{c.strip()[:60]}' ties '{w}' to {d} days but the facts say {want} days; use the facts' timing")
    return out


# --- one call for the writer and the guardrails -----------------------------------------------------
def slide_text_problems(ctx, slide, title, bullets, names=None) -> list:
    """Wording problems in text the model wrote for one slide (title + view bullets)."""
    facts = [f.get("text", "") for f in slide.get("right", [])]
    texts = [title] + list(bullets)
    p = title_problems(title, slide.get("purpose", ""))
    p += hypothesis_problems(texts, slide)
    p += scope_claim_problems(texts, ctx, slide)
    p += duration_problems(texts, facts)
    p += [f"'{b[:50]}' restates a fact from the right column; give the so-what instead" for b in bullets if restates(b, facts)]
    names = id_names(ctx) if names is None else names
    leaks = id_leaks(" ".join(texts), names)
    if leaks:
        p.append(f"internal ids {leaks} in text; use the names instead")
    return p
