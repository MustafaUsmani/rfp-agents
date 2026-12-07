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

## Architecture
```
Lead (MCP: playbook, rubric, CEO profile) --brief--> Research --evidence pack--> Strategy --plan--> plan gate --> Lead storyline review
                                                                                      (slides, facts, visuals)        (code)        (Partner; one revision)
                                                                                 Strategy --slide drafts--> Lead
   ^                                                      ^                          ^                    |
   |                                                      +---- research challenge --+---- slide fixes ---+
   +------------------ gate: deterministic guardrails + Partner critic + CEO critic (max 3 rounds) -----------+
```
Shared state is one `Context` object (requirements, evidence ledger, value model, slides, reviews, hand-offs), dumped to JSON.

| Agent | Does | AI vs deterministic |
|---|---|---|
| 01 Research & Analysis | Decomposes RFP into requirement IDs (K* KPIs, S* scope, C* constraints); issue tree; pulls benchmarks via MCP; root-cause hypotheses; sizes value | LLM: issue tree, root causes. Code: value model, ROI, descoping |
| 02 Strategy & Storyboarding | Plans the storyline (v5+): number of slides, order, one message per slide, which requirements, facts and visual each slide uses; code validates the plan; then writes action title + "our view" column per slide and self-checks it; right column is deterministic facts; renders pptx | LLM: storyline, chart choice, wording, faithfulness check. Code: plan gate, all numbers, chart and table data, judgement-slide bullets |
| 03 Engagement Lead & QA | Kick-off brief via MCP; reviews as Partner and as client CEO; merges with guardrails; gate; routes issues back | LLM: critique and scores. Code: gate decision |

### Method and AI techniques
- **Model-planned storyline** (`rfp_agents/storyline.py`, v5 onwards). The Strategy agent decides how many slides (within the RFP's own 10-15), their order, the message of each, which requirements it covers, which facts it shows and which visual it uses. It can only *reference* things: about 70 fact ids built from the RFP, evidence ledger and value model (`KPI-K3`, `LEVER-L1`, `CON-C7`, `MODEL-GAIN`, `RISK-1`, ...) and 10 visual types (`benefit_vs_investment`, `cumulative_position`, `lever_value`, `kpi_gap`, `kpi_table`, `benchmark_table`, `constraint_table`, `cost_table`, `roadmap_table`, `none`). The model chooses the graph; the code fills it from the value model, so a chart can never show a number the model invented. Because the catalogue is generated from the RFP's lists (KPIs, scope, constraints, levers), a different RFP gets a different menu and a different deck.
- **Plan gate** (code, before any slide is written): slide count within the RFP's limits, slide 1 is the summary, every fact id and visual exists, `kpi_gap` KPIs share a unit, every slide covers a requirement, every requirement is covered somewhere (showing `KPI-`/`CON-`/`LEVER-`/`COST-` facts covers that requirement automatically). Failures go back to the model with the reasons (3 tries); if it still fails, a generic default storyline built from the RFP's own lists is used and `storyline.source` says `fallback`.
- **Storyline critique**: the Lead's Partner persona reviews the plan before slides are written (flow, one message per slide, redundancy, CEO priorities). Major issues trigger one re-plan, which must pass the plan gate again or the earlier valid plan is kept. Everything is in `context.json` -> `storyline` (raw plan, attempts with gate problems, critique).
- **Facts-vs-voice split**: numbers come only from the RFP, benchmark ledger or value model; the LLM never does arithmetic.
- **Claim-level grounding**: each LLM bullet cites the facts it uses (`F1`, `F2`...) and may only use numbers from those facts; titles may use any number on the slide. Failures trigger retry (with the rejection reason), then bullet dropping, then a deterministic fallback. `left_facts` in `context.json` records bullet -> fact.
- **Faithfulness self-check**: after the deterministic checks, a second LLM pass judges each statement against its facts as a yes/no question (reversed meaning, gross vs net, benchmark as Horizon result). Rejections are stored as `verifier_rejections`.
- **Rules where correctness matters**: slides showing a `benchmark_table`, `kpi_table` (target realism) or `constraint_table` get rule-written titles and bullets from the model, wherever the planner puts them (v1-v4: fixed slides s3, s8, s10). In testing, `qwen3:8b` inverted these ("Horizon outperforms benchmarks", "focus on the descoped items") even past the verifier and 3 critique rounds. The LLM keeps the narrative slides; critics still review all of them.
- **Structured JSON hand-offs** with schema validation and retry; unknown slide IDs or evidence IDs are discarded.
- **Gate**: passes only with zero deterministic blocker/major violations, zero critic blockers, zero critic majors (`gate_policy` in the engagement MCP), average score >= 3.8 and no dimension < 3. Otherwise issues are routed back; after 3 rounds the deck ships with the open issues listed in `run_summary.json`.
- **Critique loop**: two personas with different MCP context (partner pet peeves; CEO red lines), scored on a rubric; issues are tagged `strategy` or `research` and routed (slide-level regeneration, or extra assumptions/data gaps).
- **Value model**: lever x baseline x benchmark range (low / p50 / high), 10% execution haircut, overlap deduction between waste and availability, one P&L line per lever, cash release excluded from ROI, greedy investment scoping by priority to the cap.
- **Honest verdicts**: each KPI target is `achievable` (<= p50), `stretch` (<= high) or `unrealistic` (> high).

### Guardrails (`rfp_agents/guardrails.py`)
| Risk | Check |
|---|---|
| Hallucinated numbers | grounding check per slide; benchmarks flagged illustrative and unverified in every footer |
| Scope creep | regex for ERP/POS replacement, e-commerce, new stores, M&A (negations allowed); every slide must cite a requirement |
| Overpromising | bans guarantee / eliminate / 100% / zero waste, invented "(source: ...)" citations |
| Honesty on targets | blocks text claiming to "hit/achieve/deliver" an RFP target the value model rates stretch or unrealistic |
| Constraints | cap <= $8M, first benefit within window, no hardware (revised), no double counting, reconciliation of lever sum |
| Traceability | unknown IDs, uncovered requirements, slides without evidence |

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

## Known limitations
- Every model tested still produces some slides whose meaning drifts from the facts; see the comparison above.
- Benefit labels were relabelled in `facts.py`, and `guardrails.normalise_terms` rewrites LLM bullets that still say "net benefit", choosing the label from the number the bullet cites. This is regex-based; unusual phrasings could slip through. The saved gate verdicts predate the relabel; run `python run.py review <run_dir>` to re-gate a run.
- The faithfulness verifier is the same 8B model, so it misses some reversed meanings. That is why the benchmark, realism and constraint slides are rule-written.
- Benchmarks and lever percentages are mock values and must be verified before any client use.
- The storyline, slide count and charts adapt to the RFP (v5+), but the value model does not fully: the lever library (`levers.json`) is grocery-retail mock data, and `value_model.py` still names three retail KPIs (forecast accuracy, on-shelf availability, supplier OTIF). A different industry needs its own lever library, served through the benchmarks MCP template, with Research picking levers per KPI. See NEXT_STEPS.
- v1-v4 were made with the fixed 13-slide plan; they still render (`facts.build` is kept for them), but only v5+ show the model-planned storyline.
- `python run.py render <run_dir>` re-renders the deck from a saved run without LLM calls, which is useful for layout tweaks.
