"""Tiny config layer: environment variables (optionally from a .env file)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.split(" #", 1)[0].strip())   # allow inline comments


load_env()

PROVIDER = os.getenv("LLM_PROVIDER", "ollama")          # ollama | gemini | groq


def _host() -> str:
    """OLLAMA_HOST is often a bind address like 0.0.0.0 or host:port; turn it into a client URL."""
    h = os.getenv("OLLAMA_HOST", "http://localhost:11434").strip()
    if "://" not in h:
        h = "http://" + h
    h = h.replace("0.0.0.0", "localhost")
    return h if h.rsplit(":", 1)[-1].isdigit() else h + ":11434"


OLLAMA_HOST = _host()
DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:8b")
UI_MODEL = os.getenv("OLLAMA_UI_MODEL", DEFAULT_MODEL)   # v10 OpenUI composer: always a local Ollama model
# Ollama's grammar-constrained JSON ("format": "json") hangs some models (gemma4 with thinking off); 0 = ask for JSON
# in the prompt only and parse it from the text (extract_json strips fences). NUM_PREDICT caps a runaway reply.
OLLAMA_JSON_FORMAT = os.getenv("OLLAMA_JSON_FORMAT", "1").strip().lower() not in ("0", "false", "no", "off")
OLLAMA_NUM_PREDICT = int(os.getenv("OLLAMA_NUM_PREDICT", "4096"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")   # check `python run.py models` for what your key can use
GEMINI_BASE = os.getenv("GEMINI_BASE", "https://generativelanguage.googleapis.com/v1beta")


GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "low")   # gpt-oss only: low | medium | high | "" (provider default)   # check `python run.py models` for what your key can use
GROQ_BASE = os.getenv("GROQ_BASE", "https://api.groq.com/openai/v1")


def model_for(role: str) -> str:
    """Per-agent model override: RESEARCH_MODEL, STRATEGY_MODEL, LEAD_MODEL; else the provider default."""
    default = {"gemini": GEMINI_MODEL, "groq": GROQ_MODEL}.get(PROVIDER, DEFAULT_MODEL)
    return os.getenv(f"{role.upper()}_MODEL", default)
