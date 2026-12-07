# What else can be done
**Quality**
- Mix providers per agent (e.g. Gemini for Strategy/Lead, local model for Research); today one provider serves all agents.
- Replace mock benchmarks with verified sources (ECR, WRAP, GS1, analyst reports) and set `verified=true` with citation + date; fail the gate on unverified numbers in client-facing mode.
- Semantic grounding: NLI/LLM-judge that each bullet is entailed by its facts (number matching misses wrong meaning).
- Per-slide visual QA: render to image, check overflow; use real slide template and native charts for more slides.
- Sensitivity / tornado on the value model; Monte Carlo over lever ranges.
**Agents**
- Make hand-offs typed (pydantic schemas); add a Research step that re-derives levers when the critic challenges an assumption.
- Fallback "escalate to human" when the gate fails after max rounds.
- Cache LLM calls; parallelise slide writing; evaluation set of RFP variants with automatic regression checks.
**Integration**
- Real MCP: CRM (Salesforce/HubSpot), knowledge base (Notion/SharePoint), data warehouse for client sales/stock/waste; use the template `_common.load()` hook.
- Retrieval (nomic-embed-text + vector store) over past proposals.
- Observability: OpenTelemetry/Langfuse over `llm_trace.jsonl`; cost and latency per agent.
**Scale**
- Multiple clients: parametrise cost catalog and lever assumptions per sector; queue-based runs; auth and audit for MCP calls.
**Not done on purpose**: frontend, demo video, production hardening.
- Industry lever libraries: one `levers.json` per industry behind the benchmarks MCP template, with Research choosing levers per RFP KPI, so the value model (not only the storyline) generalises beyond grocery retail.
- More visual types for the planner (waterfall from gross to net benefit, risk heat map, Gantt) and a layout check that rejects a plan whose chosen visual would overflow the slide.
