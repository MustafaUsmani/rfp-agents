# Implementation: multi-agent RFP response system

Simple prototype (not production grade). Three agents turn the Horizon Retail RFP into a 13-slide, two-column deck with a
requirement -> evidence -> slide trace. LLM: Ollama (local), Gemini or Groq (REST APIs), chosen with `LLM_PROVIDER` (`rfp_agents/llm.py`).
No frontend. Mock data only; no real platform integrations.

## Run
```powershell
python -m pip install -r requirements.txt
ollama pull qwen3:8b
python run.py run --rfp inputs/rfp.json --out outputs/v1-qwen3-8b/base
python run.py run --rfp inputs/rfp_revised.json --out outputs/v1-qwen3-8b/revised   # revised requirement
python run.py compare outputs/v1-qwen3-8b/base/run_summary.json outputs/v1-qwen3-8b/revised/run_summary.json
python run.py render outputs/v1-qwen3-8b/base                                 # re-render deck only, no LLM
python -m unittest discover -s tests -t .                               # offline tests incl. full pipeline with a stub LLM
```
Outputs per run (versioned folders `outputs/vN-model/{base,revised}` are tracked; other runs, logs and `llm_trace.jsonl` are git-ignored): `deck.pptx`, `traceability.md/json`, `context.json` (shared context), `handoffs.json`, `llm_trace.jsonl`, `run_summary.json`.

## Architecture, method and AI techniques
Full write-up: **[ARCHITECTURE.md](ARCHITECTURE.md)** (components, agents, shared context, hand-offs, LLM and MCP layers,
the step-by-step method, and every AI technique with where it lives in the code). In short:

```
Lead (MCP brief) -> Research (evidence, value model) -> Strategy (plan) -> plan gate -> Lead storyline review
   -> Strategy (slide drafts) -> Lead gate: guardrails + Partner + CEO critics (max 3 rounds, routed fixes, human escalation)
   -> deck.pptx + traceability  [-> deck.html via OpenUI, v10]
```
The model chooses and words (storyline, chart type, titles, bullets, critique); code computes and checks (every number,
chart and table, the plan gate, guardrails, the gate decision, the three judgement slides).

### Guardrails (`rfp_agents/guardrails.py`)
| Risk | Check |
|---|---|
| Hallucinated numbers | grounding check per slide; benchmarks flagged illustrative and unverified in every footer |
| Numbers that do not add up | one reconciled set of shown figures (`figures.py`: half-up rounding, largest-remainder parts) so items sum to subtotals, years to totals, gross less overlap to net, benefits less investment to gain; `check_arithmetic` checks those identities, every "$A minus $B = $C" written on a slide, the ROI quoted, cost-table totals and chart totals (also on OpenUI layouts) |
| Scope creep | regex for ERP/POS replacement, e-commerce, new stores, M&A (negations allowed); every slide must cite a requirement |
| Overpromising | bans guarantee / eliminate / 100% / zero waste, invented "(source: ...)" citations |
| Honesty on targets | blocks text claiming to "hit/achieve/deliver" an RFP target the value model rates stretch or unrealistic |
| Constraints | cap <= $8M, first benefit within window, no hardware (revised), no double counting, reconciliation of lever sum |
| Traceability | unknown IDs, uncovered requirements, slides without evidence |
| Scope elements | every item a scope line lists (e.g. "Benefits, costs, ROI, risks, roadmap") must be shown by some slide's facts or visual; matched on the item's head noun, so it works for any RFP. Items with no evidence become a data gap instead of invented content (`storyline.scope_support`, plan gate) |
| Wording (`wording.py`) | titles are a so-what sentence (no "Present..."/"Define...", not the planner's purpose, max 14 words); causes on hypothesis slides carry a hedge ("likely", "to be tested"); "excludes X" / "limited to X" only when X is in the facts or the RFP; a timing tied to a subject must match the facts ("pilot in 30 days" vs "90 days"); bullets that copy a fact are rejected; internal ids (K3, I4, BM-1) are replaced by names and flagged if any remain. The Strategy writer retries on these, the gate routes them back, the OpenUI composer checks its own added text |
| One point, one place (OpenUI) | a fact may not sit in the left column, and no text may appear in both columns |

### MCP templates (mock data, no real integration)
`rfp_agents/mcp_templates/`: `engagement_server` (playbook, QA rubric, gate policy, past engagements), `lead_server` (CEO profile, stakeholders, partner profile), `benchmarks_server` (benchmarks, lever and cost assumptions). Each JSON record names a `suggested_source` (where the real data would come from: CRM, firm knowledge base, ECR/WRAP/GS1 studies, analyst reports). To go real, replace `_common.load()` with the real call. `MCP_MODE=inprocess` calls the functions directly; `MCP_MODE=stdio` launches each as a genuine MCP server (`python -m rfp_agents.mcp_templates.lead_server`).

### Revised requirement
`inputs/rfp_revised.json`: cap $5M, first benefit within 4 months, no new hardware. The pipeline re-scopes (drops supplier portal, inventory optimisation, pricing analytics, store tooling), recomputes benefits and KPI verdicts, regenerates the deck. Expected (value model): investment about $4.6M, net run-rate about $8.4M, gross margin about 25.8%; supplier OTIF flips from stretch to unrealistic and the inventory cash release drops to zero (their enablers are descoped). Base for comparison: $7.9M, $12.2M, 26.5%.

## Expected open-weight models
Assumptions (not benchmarked here): JSON-reliable instruction models are enough because numbers are deterministic. Hardware reference: 12 GB GPU.

| Role | Minimum (works, as tested on this machine) | Recommended | Notes |
|---|---|---|---|
| Research | Qwen3 8B (Q4, about 5 GB) | Qwen3 14B or 32B | needs reliable JSON and sceptical tone |
| Strategy | Qwen3 8B | Qwen3 14B / 32B, Llama 3.3 70B if hardware allows | writing quality scales with size; 8B produces some generic or slightly off bullets, which guardrails filter |
| Lead / critic | Qwen3 8B | DeepSeek-R1 14B/32B distill, or gpt-oss-20b | reasoning models critique better; keep JSON output (strip `<think>` is handled) |
| Fallback | Llama 3.1 8B, Mistral 7B | Mistral Small 3 (24B) | weaker at strict JSON |
Embeddings (future RAG over real benchmarks): `nomic-embed-text` (already installed).
Set per agent with `RESEARCH_MODEL`, `STRATEGY_MODEL`, `LEAD_MODEL`.

**Gemini**: set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env`; `python run.py models` lists the models your key can call. The provider uses the REST `generateContent` endpoint with JSON response mode, skips thought parts, and retries 429/5xx with backoff. Only the fictional RFP and mock data are sent to the API.

**Groq**: set `LLM_PROVIDER=groq` and `GROQ_API_KEY`; default model `openai/gpt-oss-120b` (open weights). Uses the OpenAI-compatible chat endpoint with JSON mode and honours `retry-after` on rate limits. Free tier: about 1,000 requests a day but a low per-minute token limit, so long critique prompts wait.

## Model comparison: v1-v4
Same RFPs, same pipeline. All numbers are identical across versions (investment $7.9M / $4.6M, run-rate net $12.2M / $8.4M, same KPI verdicts) because the value model is deterministic: only the LLM-written text, the critique and the timing differ.
Each version has a `base` and a `revised` run in `outputs/vN-*/`; `run_summary.json` records the models actually used per agent.

| | v1 qwen3:8b | v2 qwen3.5:9b | v3 Gemini | v4 Groq gpt-oss-120b |
|---|---|---|---|---|
| Where it runs | local GPU | local GPU | Google API (free tier) | Groq API (free tier) |
| Time per run (base / revised) | 1.2 / 1.3 min | 3.4 / 3.4 min | 23 / 35 min | 13 / 54 min |
| Slides written by the LLM, passing every check (of 10, base / revised) | 10 / 7 | 9 / 8 | 10 / 7 | 8 / 9 |
| Slides that fell back to rule text (revised) | 1 | 0 | 3 (daily quota ran out) | 0 |
| Critique rounds (base / revised) | 1 / 1 | 1 / 1 | 1 (+1 re-gate) / 1 | 3 / 3 |
| Critic behaviour | generic | generic | lenient | strictest: concrete, slide-specific issues |
| Gate | escalated: mock benchmarks | escalated: mock benchmarks | escalated: mock benchmarks | not passed after 3 rounds: open issues listed |
| Writing quality | generic, many "Avoid ..." bullets | more specific | most fluent, consultant style | specific, explicit scope/risk lines ("We will not ...") |

Models per agent where they differ: v3 base used `gemini-3.5-flash` for Research and Strategy and `gemini-3.5-flash-lite` for the Lead (re-gated after the fix below); v3 revised used `gemini-3-flash-preview` for Strategy and `gemini-3.5-flash-lite` for Research and Lead, because the free tier allows 20 requests per model per day.

**What the comparison shows**
- **Bigger or hosted models write better, not more reliably.** Every version still has some slides whose meaning drifts from the facts (e.g. v4 s1 "Will not pursue any of the eight RFP targets" while the deck recommends a realistic target set; v2/v3 s6 calling $7.5M a benchmark rather than the target). That is why every number on the right-hand side is deterministic and the three judgement slides are rule-written.
- **A strict critic is what makes the loop do work.** Only gpt-oss-120b drove three real revision rounds (its partner evidence score rose from 2 to 4 on the base run).
- **Its critics also found a real wording flaw in the deterministic facts.** "3-year net benefit" (cumulative, after investment: $12.8M / $9.7M) appears next to "run-rate net benefit" (annual Year-3 uplift: $12.2M / $8.4M) and reads as net exceeding gross. No agent could fix this by rewording, because the labels come from code. It is now fixed: the facts say "annual gross-profit uplift reached in Year 3" and "cumulative 3-year gain after paying for the investment", and all eight decks were re-rendered (no LLM calls, gate results unchanged).
- **Free-tier APIs are the bottleneck, not the models.** Gemini's 20 requests per model per day and Groq's per-minute token limit made the hosted runs 10-45x slower than local ones.

**Fixes made during the v3 run** (so v1/v2 were produced by slightly older code):
1. A critic call that fails (e.g. quota) used to count as a neutral 3 and could let the gate pass; it now blocks the gate and is escalated to a human (`critic_errors` in `run_summary.json`).
2. The inventory fact said "run-rate cash release (one-off)"; it now says "one-off cash release".
3. Gemini fails fast on a daily quota instead of retrying for minutes.
`python run.py review <run_dir>` re-runs only the Engagement Lead gate on a saved run.

## v5 and v6: model-planned storyline
Same numbers as v1-v4 (the value model did not change); the deck's shape is now the model's choice.

| | base RFP | revised RFP |
|---|---|---|
| Slides chosen by the model | 11 | 12 |
| Plan gate | passed first try | first plan rejected (K1, K2, K5 not covered), second passed |
| Partner storyline review | 3 major issues, re-planned | 2 major issues, re-planned |
| Visuals chosen | KPI table, KPI gap chart, lever bar chart, constraint table, roadmap, cumulative payback chart, benefit vs investment chart | KPI gap chart, lever bar chart, cumulative payback chart, constraint table, cost table, roadmap, benchmark table |
| Gate | not passed: after round 1 the only open issue was the CEO critic disputing the rule-written realism slide, escalated to a human | not passed: 3 rounds, 1 open major (a wording point on the waste slide) |
| Time | 6 min | 10 min |

Observations:
- The revised deck adds a cost table (what was dropped to fit $5M) and a benchmark table, and drops the benefit-vs-investment chart: the model reshaped the story for the tighter brief rather than refilling the same template.
- The plan gate earned its place: the first revised plan left three KPIs uncovered and was sent back with the list.
- Weakness found: the base deck's slide 4 title "Target 85% forecast accuracy and 97% availability" presents stretch targets as the plan. The overclaim guardrail catches "hit / achieve / deliver" a stretch target, not "target"; worth extending.

**v6: Groq `openai/gpt-oss-120b`** (`reasoning_effort=low`), same pipeline as v5.

| | base RFP | revised RFP |
|---|---|---|
| Slides chosen by the model | 12 | 13 |
| Plan gate | passed first try | first plan rejected (last slide covered no requirement), second passed |
| Partner storyline review | 2 major (slide 1 carries several messages; slide 3 bundles six KPIs), re-planned | 2 major (slide 1 carries several messages; a slide repeats KPI data), re-planned |
| Visuals chosen | benefit vs investment, KPI table (2 KPIs), KPI gap, lever bars, cumulative payback, constraint table, cost table | benefit vs investment, cumulative payback, KPI gap, KPI table, benchmark table, lever bars, cost table, constraint table, roadmap |
| Gate | not passed: 3 rounds, 2 open majors (ROI wording, annual vs cumulative wording on slides 1-2) | not passed: round 1 escalated (critic disputes the rule-written benchmark slide and a chart caption) |
| Time | 9 min | 7 min |

v5 vs v6:
- gpt-oss-120b front-loads the money: three of its first four revised slides are about the ask, ROI and payback, which the Partner flagged as repetition; one re-plan did not fully fix it. qwen3.5:9b builds diagnosis first, then levers, then the case.
- gpt-oss-120b uses more of the visual menu (9 of 10 types in the revised deck) and more slides; neither model went to the 15-slide maximum.
- Both decks still fail the gate, for the same reasons as v1-v4: mock benchmarks and wording disputes. The model-planned storyline changes the shape, not the honesty problem.
- Running Groq: the free tier allows 200k tokens a day per model, and one base+revised run of this pipeline uses most of it; `gpt-oss-20b` also often fails Groq's JSON validation on the planner prompt. The client retries JSON-validation failures, stops at once on a daily-quota error, and sends `reasoning_effort=low` to gpt-oss models. If planning fails, the default storyline is used and `run_summary.json` says `storyline_source: fallback`.
- After the runs, "net gain" was added to the terminology normaliser (it read like the annual figure); decks were re-rendered without LLM calls.

## v10: OpenUI generative UI, printed to PDF (Ollama only)
Same agents as v5 (`qwen3.5:9b` on Ollama, model-planned storyline), plus `--ui openui`: per slide the local model writes
two OpenUI Lang programs (one per column) choosing the components; code parses and checks them, retries, falls back to
a code layout, and prints `deck_openui.pdf` (fixed 16:9 pages, nothing scrolls). See [ARCHITECTURE.md §3.6](ARCHITECTURE.md).

| | base RFP | revised RFP |
|---|---|---|
| Slides (model-planned, after Partner re-plan) | 11 | 12 |
| Layouts accepted from the model | 8 of 11 (4 first try, 4 after a retry) | 10 of 12 (7 first try) |
| Code-fallback layouts | 3 | 2 |
| Components the model chose | KPI tiles, tables, key-value list, numbered lists, callouts, bar and line charts | KPI tiles, tables, numbered lists, callouts, bar and area charts |
| Gate | not passed: 3 rounds, avg 4.5, 1 open issue | not passed: 3 rounds, avg 4 |
| Time | 17 min agents + 5 min UI | 13 min agents + 5 min UI |

What the checks caught (and why each exists):
- Syntax slips: named arguments, `Text("label")` without its variant (now repaired in code), undefined or unused names.
- Dropped content: a fact left out or its numbers changed; most fallbacks are this, after three tries.
- An invented chart: the model drew "Month 4 → Month 17, $0 → $12.8M" from loose facts. Every number existed, but the
  timeline did not. Rule since: a chart may only be drawn from the slide's own chart data.
- An invented decision: a status column saying the ask was "Approved". New text may not claim approved / signed off /
  agreed / secured.
- Repeated text and headings that repeat the frame's column labels ("Our view"): rejected or removed.

Two runs before these fixes fell back to the default 13-slide storyline because the planner cited requirement `C4`
instead of fact `CON-C4`; the plan gate's feedback now names the right fact id, and the next run planned 11 slides.
Slides 1 and 8 of the base deck were recomposed (`python run.py openui <run_dir> --slides s1,s8`) after the
"Approved" check was added; the revised deck's saved layouts were re-rendered with the heading repair.

**Arithmetic re-render (after the runs, no new agent calls).** The base deck said "benefits $20.8M minus investment
$7.9M = $12.8M" and showed year costs summing to $8.0M against $7.9M; figures are now reconciled (`figures.py`) and
checked (`check_arithmetic`). Both v10 runs were re-rendered from their saved context. One agent bullet that quoted
the old rounding ("$4.0M" for fresh waste, now $4.1M) was updated by a strict old-to-new figure map, only where the
slide's facts carry the new figure. The OpenUI layouts that quoted old figures were recomposed on Ollama (base slides
1, 5, 7, 11; revised 6, 7, 8): all were accepted from the model, three after code appended facts the model had left
out. A long cost table that OpenUI paged behind arrows is now split into tables of at most 10 rows, and tables or
charts in the left column are rejected. Result: no broken identity, no wrong equation or ROI, no paged table, no
stale figure in either PDF.

**Review fixes (code only; decks not regenerated yet).** A review of the revised v10 deck found: no roadmap page, "UI:
llm/fallback" badges on every page, an unsupported "scope excludes non-fresh categories" bullet and a decision shown
twice on the last page, two titles that were the planner's instructions ("Present the funded investment...", "Define
the immediate next steps...") with "30 days" for a pilot the facts put at 90, cost ids ("I4, I3, I5, I6") instead of
names, causes stated as proven ("indicating model failure"), and nothing on data governance (scope S5). All are now
caught or fixed generically: badges removed from the page template; scope-element coverage in the plan gate (roadmap,
governance and every other listed item); delivery practices (governance, integration, adoption) served as mock data
by `engagement_server.search_delivery_practices` and chosen by the RFP's own scope words; and the wording checks
above. Replayed on the saved revised deck, the checks flag every one of these items. The decks in `outputs/` still
show the old text until the pipeline is run again.

## v11: gemma4:12b, with the review fixes (Ollama only)
Same pipeline as v10 (`--ui openui`) on `gemma4:12b` for all agents and the OpenUI composer, with the generic review
fixes above. gemma4 hangs on Ollama's grammar-constrained JSON mode when thinking is off, so v11 runs with
`OLLAMA_JSON_FORMAT=0` (JSON asked for in the prompt and parsed from the text) and a reply cap (`OLLAMA_NUM_PREDICT`).

| | base RFP | revised RFP |
|---|---|---|
| Slides (model-planned, after Partner re-plan) | 12 | 15 |
| Agent time + layout time | 207 s + 64 s | 245 s + 79 s |
| Layouts accepted from the model | 12 of 12 | 14 of 15 |
| Open deterministic violations | 0 | 0 |
| Scope items not shown (roadmap, governance, ...) | none | none |
| Roadmap slide / governance slide | s11 / s8 | s11 / s10 |
| Gate | not passed: critics' majors on the summary wording | not passed: critics' majors on s1 and s5 |

Review items, checked on both decks: roadmap slide present; no source badges; no unsupported scope claim and no
point shown in both columns; no instruction or purpose-copy titles; no internal ids in text; root causes worded as
hypotheses ("likely", "may"); governance shown from the mock delivery practices.

Found and fixed while running gemma (all generic): a parser that now reads `name=value` arguments positionally; repairs
for loose list items and unused definitions in OpenUI programs; kpi_gap unit and count slips fixed by the plan gate
(notes, not rejections); a no-numbers title call when a slide's title keeps failing; a critic's arithmetic claim about
code-written table rows is dismissed when the code's checks pass (one about the model's own text stays open); the
number check's tolerance tightened from 1.5% to 0.5% (it let "$7.3M" through against a $7.2M subtotal).

Known issues left: the revised deck uses all 15 slides with three `kpi_table` slides (the planner split the KPIs); its
rule-written title reads "1 of 2 targets are not realistic; 1 are stretch" (grammar fixed in code since, not re-run); both gates still fail on LLM critics'
majors (wording of the headline uplift and the overlap line), which code checks do not support.

## Known limitations
- Every model tested still produces some slides whose meaning drifts from the facts; see the comparison above.
- Benefit labels were relabelled in `facts.py`, and `guardrails.normalise_terms` rewrites LLM bullets that still say "net benefit", choosing the label from the number the bullet cites. This is regex-based; unusual phrasings could slip through. The saved gate verdicts predate the relabel; run `python run.py review <run_dir>` to re-gate a run.
- The faithfulness verifier is the same 8B model, so it misses some reversed meanings. That is why the benchmark, realism and constraint slides are rule-written.
- Benchmarks and lever percentages are mock values and must be verified before any client use.
- The storyline, slide count and charts adapt to the RFP (v5+), but the value model does not fully: the lever library (`levers.json`) is grocery-retail mock data, and `value_model.py` still names three retail KPIs (forecast accuracy, on-shelf availability, supplier OTIF). A different industry needs its own lever library, served through the benchmarks MCP template, with Research picking levers per KPI. See NEXT_STEPS.
- v1-v4 were made with the fixed 13-slide plan; they still render (`facts.build` is kept for them), but only v5+ show the model-planned storyline.
- `python run.py render <run_dir>` re-renders the deck from a saved run without LLM calls, which is useful for layout tweaks.
