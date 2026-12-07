"""Shared context: the single object all three agents read and write.
Everything the agents exchange is stored here and dumped to JSON for audit."""
import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Context:
    rfp: dict
    requirements: list = field(default_factory=list)   # {id,type,text}
    evidence: dict = field(default_factory=dict)       # id -> {id,claim,source,verified,mock,kind}
    issue_tree: list = field(default_factory=list)     # [{scope_id, questions:[...]}]
    root_causes: list = field(default_factory=list)    # [{area,cause,evidence_ids,confidence,validate}]
    model: dict = field(default_factory=dict)          # deterministic value model output
    assumptions: list = field(default_factory=list)
    data_gaps: list = field(default_factory=list)
    risks: list = field(default_factory=list)
    practices: list = field(default_factory=list)      # delivery practices (governance, integration...) the scope asks for
    storyline: dict = field(default_factory=dict)      # the model's slide plan, plan-gate attempts, Lead critique
    slides: list = field(default_factory=list)         # see agents/strategy.py
    reviews: list = field(default_factory=list)        # one entry per critique round
    handoffs: list = field(default_factory=list)       # structured agent-to-agent messages
    mcp_context: dict = field(default_factory=dict)    # data pulled via MCP by the Engagement Lead
    gate: dict = field(default_factory=dict)

    def add_evidence(self, eid, claim, source, verified, kind, mock=False, suggested_source=""):
        self.evidence[eid] = {"id": eid, "claim": claim, "source": source, "verified": verified,
                              "mock": mock, "kind": kind, "suggested_source": suggested_source}

    def handoff(self, frm, to, kind, summary, round_no=0):
        self.handoffs.append({"round": round_no, "from": frm, "to": to, "type": kind, "summary": summary})

    def req_ids(self, rtype=None):
        return [r["id"] for r in self.requirements if rtype is None or r["type"] == rtype]

    def save(self, out: Path):
        out.mkdir(parents=True, exist_ok=True)
        (out / "context.json").write_text(json.dumps(self.__dict__, indent=2, default=str), encoding="utf-8")
        (out / "handoffs.json").write_text(json.dumps(self.handoffs, indent=2), encoding="utf-8")
