# Multi-agent RFP response system (prototype)

Three agents turn the Horizon Retail RFP (`inputs/rfp.json`) into a 13-slide, 16:9, two-column executive deck with a
requirement -> evidence -> slide trace. This is a simple prototype, not production code: a local LLM (Ollama), mock data, no frontend.

| Agent | Role |
|---|---|
| 01 Research & Analysis | Decomposes the RFP, pulls benchmarks via MCP, hypothesises root causes, sizes value |
| 02 Strategy & Storyboarding | Builds the storyline, writes slides from deterministic facts, renders the deck |
| 03 Engagement Lead & QA | Critiques as Partner and client CEO, runs guardrails, gates, routes fixes, escalates |


![Architecture](docs/figures/architecture.png)

## Generated decks (in the repo)
One folder per model version, each with a `base` run (original RFP) and a `revised` run (cap $5M, benefit in 4 months, no hardware):

| Version | Model | Base deck | Revised deck |
|---|---|---|---|
| v1 | `qwen3:8b` (Ollama, local) | [deck](outputs/v1-qwen3-8b/base/deck.pptx) | [deck](outputs/v1-qwen3-8b/revised/deck.pptx) |
| v2 | `qwen3.5:9b` (Ollama, local) | [deck](outputs/v2-qwen3.5-9b/base/deck.pptx) | [deck](outputs/v2-qwen3.5-9b/revised/deck.pptx) |
| v3 | Gemini: `gemini-3.5-flash`, `gemini-3-flash-preview`, `gemini-3.5-flash-lite` (free tier, see docs) | [deck](outputs/v3-gemini/base/deck.pptx) | [deck](outputs/v3-gemini/revised/deck.pptx) |
| v4 | Groq: `openai/gpt-oss-120b` (open weights, hosted) | [deck](outputs/v4-groq-gpt-oss-120b/base/deck.pptx) | [deck](outputs/v4-groq-gpt-oss-120b/revised/deck.pptx) |
| v5 | `qwen3.5:9b` (Ollama, local), **model-planned storyline**: the model chose 11 / 12 slides, their order and charts | [deck](outputs/v5-qwen3.5-9b/base/deck.pptx) | [deck](outputs/v5-qwen3.5-9b/revised/deck.pptx) |
| v6 | Groq `openai/gpt-oss-120b`, **model-planned storyline**: 12 / 13 slides | [deck](outputs/v6-groq-gpt-oss-120b/base/deck.pptx) | [deck](outputs/v6-groq-gpt-oss-120b/revised/deck.pptx) |
| v10 | `qwen3.5:9b` (Ollama only), model-planned storyline **plus OpenUI generative UI**: the model also picks each slide's components (KPI tiles, chart type, tables, callouts); printed to a fixed 16:9 PDF | [PDF](outputs/v10-qwen3.5-9b-openui/base/deck_openui.pdf) · [pptx](outputs/v10-qwen3.5-9b-openui/base/deck.pptx) · [html](outputs/v10-qwen3.5-9b-openui/base/deck.html) | [PDF](outputs/v10-qwen3.5-9b-openui/revised/deck_openui.pdf) · [pptx](outputs/v10-qwen3.5-9b-openui/revised/deck.pptx) · [html](outputs/v10-qwen3.5-9b-openui/revised/deck.html) |
| v11 | `gemma4:12b` (Ollama only), same as v10 plus the review fixes: roadmap and every RFP scope item covered (governance from mock delivery practices), so-what titles, hedged root causes, names not ids, no unsupported scope claims, no badges | [PDF](outputs/v11-gemma4-12b-openui/base/deck_openui.pdf) · [pptx](outputs/v11-gemma4-12b-openui/base/deck.pptx) · [html](outputs/v11-gemma4-12b-openui/base/deck.html) | [PDF](outputs/v11-gemma4-12b-openui/revised/deck_openui.pdf) · [pptx](outputs/v11-gemma4-12b-openui/revised/deck.pptx) · [html](outputs/v11-gemma4-12b-openui/revised/deck.html) |

v1-v4 use a fixed 13-slide plan, so they look alike. From v5 the Strategy agent plans the deck itself (slide count, order,
facts, which chart or table); code checks the plan and fills every chart from the value model (see
[model-planned storyline](docs/ARCHITECTURE.md#32-controlling-what-the-model-can-say)).

Each run folder also has `traceability.md`, `run_summary.json`, `handoffs.json` and `context.json` (the full shared context).
No version passes the quality gate: v1-v3 escalate to a human because the benchmarks are mock data, and v4's stricter critics
leave open issues after 3 rounds. That is the honest outcome with unverified data. The numbers are identical across versions;
only the wording and critique differ (see the [model comparison](docs/IMPLEMENTATION.md#model-comparison-v1-v4)).

## Run
```powershell
python -m pip install -r requirements.txt
ollama pull qwen3:8b
python run.py run --rfp inputs/rfp.json --out outputs/v1-qwen3-8b/base
python run.py run --rfp inputs/rfp_revised.json --out outputs/v1-qwen3-8b/revised
python run.py compare outputs/v1-qwen3-8b/base/run_summary.json outputs/v1-qwen3-8b/revised/run_summary.json
python -m unittest discover -s tests -t .
```
Pick the model with `OLLAMA_MODEL` (all agents) or `RESEARCH_MODEL` / `STRATEGY_MODEL` / `LEAD_MODEL`, in the shell or a `.env` copied from `.env.example`.
v10 (OpenUI, Ollama only): add `--ui openui` to `run`, or compose a saved run with `python run.py openui <run_dir>`.
v11 used `OLLAMA_MODEL=gemma4:12b OLLAMA_UI_MODEL=gemma4:12b OLLAMA_JSON_FORMAT=0`: gemma4 hangs on Ollama's JSON mode, so JSON is asked for in the prompt and parsed from the text.
This writes `deck.html` and prints it to `deck_openui.pdf` (one 16:9 page per slide) with the Edge or Chrome already
installed; the OpenUI renderer loads from jsDelivr, so it needs the internet. `python run.py render <run_dir>` rebuilds both without LLM calls.
For Gemini or Groq set `LLM_PROVIDER=gemini` or `groq` plus `GEMINI_API_KEY` / `GROQ_API_KEY` in `.env`; `python run.py models` lists what your key can use.

## Docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): architecture, method (step by step) and AI techniques
- [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md): run, guardrails, MCP templates, expected open-weight models, results, limitations
- [docs/NEXT_STEPS.md](docs/NEXT_STEPS.md): what else can be done

## Layout
```
inputs/                  RFP and revised RFP (JSON)
rfp_agents/agents/       research.py, strategy.py, lead.py
rfp_agents/mcp_templates/ mock MCP servers (benchmarks, engagement, lead) + data/
rfp_agents/              orchestrator, value_model, guardrails, facts, deck, llm, context, cli
tests/                   offline tests incl. a full pipeline run with a stub LLM
outputs/vN-model/        generated base and revised runs, one folder per model version
```
