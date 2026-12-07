# Architecture, method and AI techniques

How the multi-agent RFP response system is built (architecture), the steps it follows from RFP to deck (method), and the
AI techniques it uses to keep LLM output useful and honest. Results per model version are in
[IMPLEMENTATION.md](IMPLEMENTATION.md); ideas for later are in [NEXT_STEPS.md](NEXT_STEPS.md).

**Design principle: the model chooses and words, code computes and checks.** LLMs decide the storyline, the chart for each
slide, the wording and the critique. Every number, every chart value, every table and every pass/fail decision comes from
deterministic code. Where a sentence is a strict logical judgement (are we behind the benchmark? is this target realistic?
are the constraints met?), code writes it too.

---

## 1. Architecture

### 1.1 System view

![Architecture](figures/architecture.png)

**Figure 1. Architecture.** An RFP is answered by three agents that share one audited context. (a) Research decomposes the RFP, gathers mock benchmarks over MCP, proposes root-cause hypotheses and builds a deterministic value model whose shown figures reconcile. (b) Strategy plans the storyline, which a plan gate checks for coverage of every requirement and scope item before a partner review; slides are written by the model or, for judgement slides, by rules, and every sentence passes wording checks and an LLM-as-judge. (c) The Engagement Lead combines deterministic guardrails with partner and CEO personas; a failed gate routes issues back (at most three rounds). (d) Rendering: code supplies every number, the model only lays out the slide in OpenUI Lang, which is parsed, type-checked and content-checked before printing to fixed 16:9 pages. Orange: model calls; blue: code; green: checks; purple: data. Vector versions: [SVG](figures/architecture.svg), [PDF](figures/architecture.pdf); regenerate with `python docs/figures/make_architecture.py`.

```mermaid
flowchart LR
    RFP[inputs/rfp.json<br/>or rfp_revised.json] --> ORCH
    subgraph MCP[MCP templates, mock data]
        ENG[engagement_server<br/>playbook, rubric, gate policy, past work]
        LEADS[lead_server<br/>CEO profile, stakeholders, partner]
        BM[benchmarks_server<br/>benchmarks, levers, costs]
    end
    subgraph AGENTS[Agents]
        L[03 Engagement Lead & QA]
        R[01 Research & Analysis]
        S[02 Strategy & Storyboarding]
    end
    ORCH[orchestrator.py] --> L & R & S
    L <--> ENG & LEADS
    R <--> BM
    L & R & S <--> CTX[(Context<br/>shared state)]
    L & R & S --> LLM[llm.py<br/>Ollama / Gemini / Groq]
    CTX --> DET[value_model, storyline,<br/>facts, guardrails]
    CTX --> OUT[deck.pptx, traceability, context.json,<br/>handoffs.json, llm_trace.jsonl, run_summary.json]
    CTX -. "--ui openui (v10)" .-> UI[openui.py<br/>deck.html]
```

### 1.2 Components
| Module | Responsibility | LLM? |
|---|---|---|
| `orchestrator.py` | Runs the pipeline: brief, research, plan, storyline review, drafts, critique rounds, render | no |
| `context.py` | `Context` dataclass: the one shared state all agents read and write; saved as `context.json` | no |
| `agents/research.py` | Agent 01: requirements, issue tree, evidence via MCP, root-cause hypotheses, value model, answers challenges | partly |
| `agents/strategy.py` | Agent 02: plans the storyline, writes slide titles and "our view" bullets, self-checks them, revises on feedback | partly |
| `agents/lead.py` | Agent 03: kick-off brief via MCP, storyline review, Partner and CEO critique, quality gate, issue routing | partly |
| `value_model.py` | Lever benefits (low / p50 / high), investment scoping to the cap, overlap rules, ROI, payback, KPI verdicts | no |
| `storyline.py` | Fact catalogue, visual types and their data, plan gate (`validate`), fallback storyline | no |
| `facts.py` | Fixed 13-slide fact builder, kept so v1-v4 runs still render | no |
| `guardrails.py` | Number grounding, banned phrases, scope creep, over-claims, constraint checks, traceability, terminology | no |
| `deck.py` | python-pptx renderer (16:9, two columns, native charts and tables) and the traceability matrix | no |
| `openui.py` | v10: generative-UI composer (OpenUI Lang), parser and checks, `deck.html` | yes (Ollama only) |
| `llm.py` | Provider layer: `llm.json(system, user) -> dict` for Ollama, Gemini, Groq; JSON extraction, retries, trace | — |
| `mcp_templates/` | Three mock MCP servers plus a client that calls them in-process or over stdio | no |
| `config.py`, `cli.py` | `.env` loading, per-agent models; commands `run`, `render`, `review`, `openui`, `compare`, `models` | no |

No agent framework is used: agents are plain Python classes, orchestration is an explicit loop, and the only external
runtime dependencies are `python-pptx` and (for `MCP_MODE=stdio`) the `mcp` SDK. LLM providers are called with the
standard library.

### 1.3 Agents
| Agent | Reads | Writes | LLM calls | Deterministic |
|---|---|---|---|---|
| 01 Research & Analysis | RFP, benchmarks MCP | `requirements`, `evidence`, `issue_tree`, `root_causes`, `model`, `assumptions`, `data_gaps`, `risks` | issue tree; root-cause hypotheses; reply to evidence challenges | requirement IDs, evidence ledger, value model, descoping |
| 02 Strategy & Storyboarding | requirements, evidence, model, house rules | `storyline`, `slides` | storyline plan (and re-plan); slide title + bullets; faithfulness check | plan gate, fact texts, chart and table data, rule-written judgement slides, fallbacks |
| 03 Engagement Lead & QA | engagement and lead MCP, slides, storyline | `mcp_context`, `storyline.critique`, `reviews`, `gate` | storyline review; Partner critique; CEO critique | guardrails, gate decision, issue routing |

### 1.4 Shared context
Agents never message each other directly; they read and write one `Context` object and log a hand-off record for each
exchange. Fields: `rfp`, `requirements`, `evidence`, `issue_tree`, `root_causes`, `model`, `assumptions`, `data_gaps`,
`risks`, `storyline`, `slides`, `reviews`, `handoffs`, `mcp_context`, `gate`. The whole object is dumped to `context.json`,
so a run can be re-rendered (`render`), re-gated (`review`) or re-composed as UI (`openui`) without repeating LLM work.

Hand-off types in `handoffs.json`, in pipeline order:

| From → to | Type | Carries |
|---|---|---|
| lead → research+strategy | `brief` | house rules, red lines, CEO profile, gate policy loaded via MCP |
| research → strategy | `evidence_pack` | counts of requirements, evidence, root causes; investment total |
| strategy → lead | `storyline_plan` | plan accepted (attempt n), kept, or fallback used |
| lead → strategy | `storyline_critique` | approved, or number of major issues |
| strategy → lead | `storyline` | slides drafted, how many clean LLM drafts |
| lead → strategy | `critique` | round, passed, average score, blocker counts |
| lead → research | `challenge` | evidence challenges from the critics |
| lead → strategy | `revision_request` | slide IDs to rewrite, with the issues |
| strategy → lead | `revised_storyline` | slides revised in this round |
| lead → human | `escalation` | issues no agent can fix (unverified data, critic unavailable, a decision) |

### 1.5 LLM provider layer (`llm.py`)
- One contract for all agents: `llm.json(system, user)` returns a dict. Providers implement `chat()`; JSON extraction,
  retry and tracing are shared in `BaseLLM`.
- Providers: **Ollama** (local; `format=json`, `think=false`, temperature 0.2, 8k context), **Gemini** (REST
  `generateContent`, JSON response mode, thought parts skipped), **Groq** (OpenAI-compatible endpoint, JSON mode,
  `reasoning_effort=low` for gpt-oss).
- Per-agent models: `RESEARCH_MODEL`, `STRATEGY_MODEL`, `LEAD_MODEL` (one provider per run). The v10 UI composer always uses
  local Ollama (`OLLAMA_UI_MODEL`).
- Resilience: `<think>` blocks and code fences stripped before parsing; invalid JSON re-asked up to twice; 429 / 5xx
  retried with back-off or `retry-after`; daily-quota errors fail fast instead of waiting.
- Every prompt and raw reply is appended to `llm_trace.jsonl`.

`OLLAMA_JSON_FORMAT=0` asks for JSON in the prompt instead of Ollama's grammar-constrained JSON mode, which hangs some
models (gemma4); `OLLAMA_NUM_PREDICT` caps the reply length so a runaway generation cannot stall a run.

### 1.6 MCP layer (`mcp_templates/`)
Three servers expose tools over mock JSON data (`data/*.json`); each record names a `suggested_source` for the real system.

| Server | Tools | Used by |
|---|---|---|
| `engagement_server` | playbook (house rules, red lines), QA rubric, gate policy, past engagements; delivery practices (governance, integration, adoption) matched to the RFP's scope words | Lead; Research (practices) |
| `lead_server` | client CEO profile, stakeholders, partner profile | Lead |
| `benchmarks_server` | benchmarks; lever assumptions (levers, cost catalogue, ramp, haircut, risks) | Research |

`McpClient.call(server, tool, **args)` runs in-process (`MCP_MODE=inprocess`, default) or launches each template as a real
stdio MCP server (`MCP_MODE=stdio`). Every call is logged. Tools are called by agent code at fixed steps, not chosen by
the model: the data each agent needs is known in advance, and this keeps runs reproducible.

### 1.7 Rendering and outputs
- `deck.pptx`: python-pptx, 16:9, action title, left column "Our view" (LLM or rule text), right column "Evidence and
  numbers" (deterministic facts, native chart or table), footer with requirement IDs, evidence IDs and an
  "illustrative / unverified" flag wherever mock benchmarks are used.
- `traceability.md/json`: requirement → evidence → slide matrix.
- `deck.html` (v10, `--ui openui`): the same slides composed as OpenUI components, rendered in the browser by the OpenUI
  React bundle from jsDelivr; each slide shows whether its layout came from the model or the code fallback.
- `deck_openui.pdf` (v10): `deck.html` printed to fixed 16:9 pages, one slide per page, nothing to scroll.
- `run_summary.json`: models used, gate result, open issues, escalations, storyline, headline numbers, timing.

---

## 2. Method

The orchestrator runs these steps in order (`orchestrator.run`):

```
0 Kick-off ─ 1 Decompose ─ 2 Evidence ─ 3 Root causes ─ 4 Value model ─ 5 Plan storyline ─ 6 Plan gate
     ─ 7 Storyline review ─ 8 Write slides ─ 9 Critique + gate ─┬─ passed ──────────────────────────────┬─ 11 Render ─ 12 OpenUI (optional)
                                                               └─ 10 Route: rewrite / challenge / escalate ┘  (max 3 rounds)
```

| # | Step | Agent | How |
|---|---|---|---|
| 0 | Kick-off | Lead | Pulls house rules, red lines, rubric, gate policy, past engagements, CEO and partner profiles via MCP; briefs the others |
| 1 | Decompose | Research | Code turns RFP KPIs, scope and constraints into requirement IDs (`K*`, `S*`, `C*`) and client-data evidence (`RFP-K*`). LLM builds an issue tree: two diagnostic questions per scope item |
| 2 | Evidence | Research | Benchmarks from the benchmarks MCP enter the evidence ledger flagged `mock`, `verified=false`, with metric, low/high range and linked KPI |
| 3 | Root causes | Research | LLM proposes 4 hypotheses citing evidence IDs with confidence and a validation test; any with ungrounded numbers or banned wording is dropped |
| 4 | Value model | Research | Deterministic: lever × client baseline × benchmark range, 10% execution haircut, overlap deduction, one P&L line per lever, cash release outside ROI, greedy investment scoping to the cap, KPI verdicts. Assumptions and data gaps are written out |
| 5 | Plan storyline | Strategy | LLM picks slide count (within the RFP's range), order, one message per slide, requirements covered, fact IDs and one visual type per slide |
| 6 | Plan gate | code | Validates the plan (section 3.2); on failure the reasons go back to the model, up to 3 tries, then a default storyline built from the RFP's own lists |
| 7 | Storyline review | Lead | Partner persona critiques the plan (answer first, flow, one message, redundancy, CEO priorities). Major issues trigger one re-plan, which must pass the gate again or the earlier valid plan is kept |
| 8 | Write slides | Strategy | Code fills the right column, chart and table from the catalogue. For each slide the LLM writes an action title and up to 3 bullets citing fact numbers; checks, verifier and retries apply (section 3.3). Judgement slides are written by rules |
| 9 | Critique + gate | Lead | Deterministic guardrails, then Partner and CEO critiques scored on the rubric. Pass needs no deterministic blocker/major, no critic blocker or major, average ≥ 3.8, every dimension ≥ 3, and both critics available |
| 10 | Route | Lead | Wording issues → Strategy rewrites those slides; evidence issues, and issues on rule-written slides → Research adds assumptions or data gaps; nothing rewordable left → escalate to a human. Repeat 9-10 up to `max_rounds` (3) |
| 11 | Render | code | Final fact refresh and terminology normalisation, `deck.pptx`, traceability, context, summary |
| 12 | OpenUI (optional) | composer | Per slide, local model writes two OpenUI Lang programs; parsed and checked; up to 3 tries, then a code layout (section 3.6) |

**Changed requirements.** The revised RFP (cap $5M, benefit within 4 months, no hardware) goes through the same steps.
Nothing is patched by hand: the value model re-scopes investment, levers whose enablers are dropped switch off, KPI
verdicts and constraint checks are recomputed, and the planner builds a new storyline from the new fact catalogue.
`python run.py compare` diffs the two `run_summary.json` files.

---

## 3. AI techniques

### 3.1 Overview
| Technique | Where | What it prevents |
|---|---|---|
| Facts-vs-voice split | value model, catalogue, `deck.py` | invented or miscalculated numbers |
| Reference-only planning (constrained choice) | `storyline.py`, Strategy planner | charts or facts the data cannot support |
| Validate-and-retry with feedback | plan gate, slide checks, OpenUI checks, JSON parsing | silently accepting bad output |
| Claim-level grounding | `write_slide`, `guardrails.ungrounded` | numbers used out of context |
| LLM-as-judge self-check | `StrategyAgent.verify` | reversed meanings the number check misses |
| Rule-written judgement slides | `RULE_VISUALS` in `strategy.py` | small models inverting logical conclusions |
| Multi-persona critique on a rubric | `LeadAgent._persona` | one-sided review; vague feedback |
| Generator-critic loop with routing | orchestrator, `LeadAgent.route` | fixing the wrong thing; endless loops |
| Graceful degradation | every LLM step | a run that crashes or ships empty slides |
| Human escalation | orchestrator, `review` command | a "pass" that only means the critic was down |
| Context engineering via MCP | `LeadAgent.prepare`, prompts | generic critique; ignoring client red lines |
| Generative UI through a checked DSL | `openui.py` (v10) | layouts that drop or change content |
| Full audit trail | `context.json`, `handoffs.json`, `llm_trace.jsonl` | untraceable claims and decisions |

### 3.2 Controlling what the model can say
- **Facts-vs-voice split.** The value model computes every figure; the catalogue turns it into fact texts; the renderer
  prints them in the right column. The LLM only writes the title and the left column, and never does arithmetic.
- **Reference-only planning.** The planner sees about 70 fact IDs generated from the RFP, evidence ledger and value
  model (`MODEL-ASK`, `MODEL-UPLIFT`, `KPI-K3`, `LEVER-L1`, `CON-C7`, `COST-*`, `RC-*`, `RISK-*`, `GAP-*`, `PHASE-*`,
  `NEXT-*`, ...) and 10 visual types (`benefit_vs_investment`, `cumulative_position`, `lever_value`, `kpi_gap`,
  `kpi_table`, `benchmark_table`, `constraint_table`, `cost_table`, `roadmap_table`, `none`). It can only reference
  them. Code builds each chart and table from the value model, so a chart cannot show a number the model wrote. Because
  the menu is generated from the RFP's lists, a different RFP yields a different menu and a different deck.
- **Plan gate** (`storyline.validate`). Slide count within the RFP's limits; slide 1 is the summary; every fact ID and
  visual exists; `kpi_gap` gets 2-5 KPIs with one unit; `benchmark_table` has at least one KPI with a benchmark; every
  slide shows something and covers a requirement; every requirement is covered somewhere (showing a `KPI-`, `CON-`,
  `LEVER-` or `COST-` fact covers its requirement).
- **Rule-written judgement slides.** Slides whose visual is `benchmark_table`, `kpi_table` or `constraint_table` get
  their title and bullets from code, wherever the planner puts them. In testing, an 8B model wrote "Horizon outperforms
  benchmarks" and "focus on the descoped items" and these survived the verifier and three critique rounds. Issues the
  critics raise on these slides go to Research (evidence, data gaps), not to rewording.
- **Prompting for honesty.** System prompts require using only given numbers with the same meaning, no invented
  sources, hedged language ("can", "targets", "expected"), hypotheses labelled as hypotheses. A worked example of a good
  so-what bullet is included. Temperature is 0.2.

### 3.3 Checking what the model said
- **Structured output with schema repair.** Every agent call asks for one JSON object; `extract_json` strips reasoning
  and fences; invalid JSON is re-asked. Parsed fields are then validated: unknown slide, scope, requirement or evidence
  IDs are discarded, enum fields are clamped, lists are capped.
- **Claim-level grounding.** Each bullet cites the facts it uses (`F1`, `F2`, ...) and may only use numbers from those
  facts (plus the slide's chart and table). Titles may use any number on the slide; summary and decision slides any
  number in the deck. Numbers match within a small tolerance; small plain counts are ignored. `left_facts` in
  `context.json` records bullet → facts.
- **Wording guardrails.** Banned phrases (guarantee, eliminate, 100%, zero waste, risk-free), invented citations,
  leaked fact labels, scope creep (ERP/POS replacement, e-commerce, new stores, M&A, with negations allowed), and
  over-claims (saying a stretch or unrealistic target will be hit or delivered).
- **LLM-as-judge faithfulness check.** After the code checks pass, a second LLM call with a fact-checker prompt judges
  each statement against its facts as yes/no: reversed meaning, gross vs net, a benchmark presented as a Horizon result,
  a number attached to a different metric. Small models judge faithfulness better than they write it. Rejections are
  stored as `verifier_rejections`.
- **Retry with the reason.** A rejected draft is retried with the rejection reasons appended (3 tries). The same pattern
  is used by the plan gate and the OpenUI composer.
- **Arithmetic that adds up.** Rounding each figure on its own made the base deck say "benefits $20.8M minus
  investment $7.9M = $12.8M" and show year costs of 3.6 + 2.8 + 1.6 against a $7.9M total. `figures.py` now produces
  one set of shown figures: totals rounded half-up, parts rounded by largest remainder so they sum exactly, each within
  0.1 of the exact value (else plain rounding plus a warning). Text, charts and tables all use it, and the cost table
  carries subtotal, contingency and total rows. `guardrails.check_arithmetic` blocks a broken identity and flags any
  "$A minus/plus $B = $C" or ROI on a slide that does not compute; the OpenUI composer applies the same check to layouts.
  Exact values stay in the model for the gate and `run_summary.json`.
- **Wording checks (`wording.py`).** Generic, data-driven checks on everything a model writes: so-what titles (not an
  instruction, not the planner's purpose, max 14 words); hedged causes on slides that show hypotheses; scope claims
  ("excludes X", "limited to X") only when X appears in the facts or the RFP; a timing tied to a subject must match the
  facts; no bullet that copies a fact; internal ids replaced by names (`humanize_ids`) and flagged if any remain. The
  writer retries on them, `check_slides` reports them for routing, and the OpenUI composer checks the text it adds, plus
  "one point, one place": no fact in the left column, no text in both columns.
- **Scope-element coverage.** The plan gate splits each RFP scope line into its items (e.g. "Benefits, costs, ROI,
  risks, roadmap") and requires every item the evidence supports to be shown by a slide's facts or visual (matched on
  the item's head noun and on topic tags of facts and visuals). Items with no support become a stated data gap, not
  invented content. The default storyline adds what is missing to the slide for that scope item.
- **Terminology normalisation.** `guardrails.normalise_terms` rewrites ambiguous labels such as "net benefit" or "net
  gain" to "annual gross-profit uplift" or "cumulative 3-year gain", choosing by the number the sentence cites.

### 3.4 Critique, routing and the gate
- **Two personas, different context.** The Partner gets pet peeves, the questions they always ask, house rules and red
  lines; the CEO gets their priorities, red lines and style, the CFO's concerns and lessons from past engagements. Both
  score the same rubric from the engagement MCP (1-5 per dimension) and say whether they would sign.
- **Evidence-bound critique.** Each issue must name a valid slide ID and quote 3-10 words from it, carry a severity
  (blocker / major / minor) and a target (`strategy` for wording, `research` for evidence). At most 3 issues per critic;
  known, already disclosed caveats (mock benchmarks) are not to be raised on their own.
- **Storyline critique before writing.** The Partner reviews the plan first, because fixing the story costs one call
  while fixing written slides costs many.
- **Deterministic gate, LLM input.** The gate decision is code: guardrail violations, critic blockers and majors,
  average and minimum scores, all thresholds from the gate policy MCP. A critic call that fails blocks the gate and is
  recorded as `critic_errors`, so an outage can never look like approval.
- **Routing.** Deterministic violations and wording issues go to Strategy, which rewrites only the named slides with the
  issues as feedback. Evidence challenges go to Research, which adds stated assumptions and data gaps (no new numbers);
  the risks slide picks up the newest gap. Bounded at 3 rounds.
- **Human escalation.** When the only open issues cannot be fixed by rewording (unverified data, a disputed rule-written
  slide, an unavailable critic), the Lead stops the loop and lists them in `escalated_to_human`.

### 3.5 Graceful degradation
Every LLM step has a defined fallback, so a run always finishes with a usable, honest deck:

| Step | Fallback order |
|---|---|
| Storyline | model plan → re-plan with gate reasons (3 tries) → keep earlier valid plan (after critique) → default storyline from the RFP's lists (`storyline.source = fallback`) |
| Slide text | clean LLM draft → retry with reasons (3 tries) → keep only the bullets that passed (`llm-filtered`) → deterministic text (`fallback`) |
| Root causes | validated hypotheses → none, with a data gap stating the diagnostic must run first |
| Critic | critique → `critic_errors`, gate blocked, escalated |
| OpenUI layout | model programs → retry with problems (3 tries) → layout from code |

Each slide records `generated_by` (`llm`, `llm-filtered`, `rule`, `fallback`), so the deck shows how much the model
actually wrote.

### 3.6 Generative UI with a checked DSL (v10)
`--ui openui` adds a presentation step after the gate. For each slide a local Ollama model writes two programs in OpenUI
Lang (the open-source OpenUI generative-UI language), one per column, choosing components: KPI tiles, bar / line / area
charts, tables, key-value lists, steps for a roadmap, callouts for caveats. The model picks the form; the content was
already written and checked by the agents. `openui.py` then:
1. parses both programs with its own tokenizer and parser (positional arguments only);
2. applies deterministic repairs for known slips (e.g. a missing `Text` variant);
3. checks structure: `root = Card(...)`, only a whitelisted subset of components, argument count and types, no undefined
   or unreachable names;
4. checks content: every left bullet present word for word, every right-column fact keeps its numbers, every chart
   label and value is drawn by a chart component, every table row present, any new text has only grounded numbers,
   no banned or over-claiming wording;
5. if the only problem is facts left out, appends them word for word under the model's layout (`llm+facts`);
6. otherwise retries with the problem list (3 tries), then uses a layout built by code.

The page loads the OpenUI browser bundle and renders each slide in a 16:9 frame with its requirement and evidence IDs,
data flags and a badge showing whether the layout is `llm`, `llm-retryN` or `fallback`. `python run.py openui <run_dir>`
composes it for a saved run; `render` rebuilds `deck.html` from `openui.json` without LLM calls.

For submission the page is printed to `deck_openui.pdf`: one fixed 1280×720 (16:9) page per slide, printed by a headless
Edge or Chrome already on the machine (throwaway profile; `CHROME_PATH` overrides). Nothing on a page scrolls: any scroll
box inside a component (wide tables) is unfolded, the library's `HorizontalBarChart` (which folds rows behind a
"show more" toggle) is drawn as a vertical `BarChart`, and each column is zoomed to fit its frame (down to 0.5×, or up
to 1.2× when short). Printing needs the internet once, to load the OpenUI bundle from jsDelivr.

### 3.7 Context engineering
- Client and firm context comes from MCP, not from prompt text: house rules feed the slide writer; red lines, rubric,
  personas and gate policy feed the Lead.
- The issue-tree questions for a slide's scope items are passed to the writer as "questions this slide answers".
- Number pools are tight: a bullet sees only its slide's facts, so a model cannot borrow a plausible figure from
  elsewhere in the deck.
- Prompts are short and task-specific (one job per call: plan, write one slide, verify one slide, critique as one
  persona), which suits 8-9B local models.

### 3.8 Observability and reproducibility
- `llm_trace.jsonl`: every prompt and raw response, by agent and model.
- `handoffs.json`: the agent conversation as typed records.
- `context.json`: complete state, including storyline attempts with gate problems, storyline critiques, verifier
  rejections, every review round and the MCP context.
- `run_summary.json`: models per agent, gate outcome, open issues, escalations, timing.
- Deterministic parts (value model, facts, charts, gate) give identical numbers across models and providers, which is
  what makes the model comparison in [IMPLEMENTATION.md](IMPLEMENTATION.md) meaningful.

### 3.9 Not used, on purpose
- **No fine-tuning.** Off-the-shelf open-weight or hosted models only.
- **No retrieval / RAG yet.** Benchmarks arrive as structured MCP records; embeddings over real sources are a next step.
- **No model-driven tool calling.** Agents call MCP tools at fixed steps; the model never chooses tools. This keeps runs
  reproducible and auditable; it could change once real, larger data sources make selection worthwhile.
- **No agent framework.** Plain Python classes and an explicit loop, so every step is visible and testable offline
  (`tests/test_pipeline_offline.py` runs the whole pipeline with a stub LLM).
