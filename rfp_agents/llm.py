"""LLM provider abstraction: Ollama (local), Gemini and Groq (REST APIs). Pick with LLM_PROVIDER.

Agents only call  llm.json(system, user)  and get back a dict."""
import json
import re
import time
import urllib.error
import urllib.request

from . import config


class LLMError(RuntimeError):
    pass


def extract_json(raw: str) -> dict:
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(raw[start:end + 1])


class BaseLLM:
    name = "base"

    def __init__(self, role: str, model: str):
        self.role, self.model = role, model
        self.trace_path = None   # set by the orchestrator; every call is appended as JSONL

    def chat(self, system: str, user: str) -> str:
        raise NotImplementedError

    def json(self, system: str, user: str, retries: int = 2) -> dict:
        prompt = user
        for attempt in range(retries + 1):
            raw = self.chat(system, prompt)
            self._trace(system, prompt, raw)
            try:
                return extract_json(raw)
            except ValueError:
                prompt = user + "\n\nYour previous reply was not valid JSON. Reply with ONE JSON object only."
        raise LLMError(f"{self.role}: no valid JSON after {retries + 1} attempts")

    def _trace(self, system, user, raw):
        if self.trace_path:
            with open(self.trace_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"role": self.role, "model": self.model, "system": system,
                                    "user": user, "raw": raw}, ensure_ascii=False) + "\n")


class OllamaLLM(BaseLLM):
    name = "ollama"

    def chat(self, system, user, fmt="json"):
        """fmt="json" for agent calls; fmt=None for free text (the OpenUI Lang composer)."""
        body = {"model": self.model, "stream": False, "format": fmt, "think": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"temperature": 0.2, "num_ctx": 8192, "num_predict": config.OLLAMA_NUM_PREDICT}}
        if fmt is None or (fmt == "json" and not config.OLLAMA_JSON_FORMAT):
            body.pop("format")
        try:
            return self._post(body)
        except urllib.error.HTTPError as e:
            if e.code == 400:                # model without thinking support rejects the flag
                body.pop("think")
                return self._post(body)
            raise LLMError(f"Ollama HTTP {e.code}: {e.read()[:200]!r}") from e
        except urllib.error.URLError as e:
            raise LLMError(f"Cannot reach Ollama at {config.OLLAMA_HOST} ({e.reason}). Is `ollama serve` running?") from e

    def _post(self, body):
        req = urllib.request.Request(f"{config.OLLAMA_HOST}/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=900) as r:
            return json.loads(r.read())["message"]["content"]


class GeminiLLM(BaseLLM):
    """Google Gemini over the REST API (stdlib only). Needs GEMINI_API_KEY; model from GEMINI_MODEL.
    Same contract as Ollama: system + user in, raw text out; json() is inherited."""
    name = "gemini"
    RETRY_CODES = (429, 500, 503)          # rate limit / transient: back off and retry

    def chat(self, system, user):
        if not config.GEMINI_API_KEY:
            raise LLMError("GEMINI_API_KEY is not set (put it in .env, which is git-ignored)")
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}
        url = f"{config.GEMINI_BASE}/models/{self.model}:generateContent"
        delay = 5
        for attempt in range(6):
            req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json",
                                                  "x-goog-api-key": config.GEMINI_API_KEY})
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    data = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                raw = e.read()
                detail = raw[:300]
                if e.code == 429 and b"PerDay" in raw:    # daily quota: retrying cannot help today
                    raise LLMError(f"Gemini daily quota exhausted for {self.model}; use another GEMINI_MODEL or wait for reset") from e
                if e.code in self.RETRY_CODES and attempt < 5:
                    time.sleep(delay); delay = min(delay * 2, 60)
                    continue
                raise LLMError(f"Gemini HTTP {e.code}: {detail!r}") from e
            except urllib.error.URLError as e:
                raise LLMError(f"Cannot reach Gemini API ({e.reason})") from e
        cands = data.get("candidates") or []
        if not cands:
            raise LLMError(f"Gemini returned no candidates: {str(data.get('promptFeedback', data))[:200]}")
        parts = cands[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def list_gemini_models() -> list:
    """Models this key can call with generateContent."""
    req = urllib.request.Request(f"{config.GEMINI_BASE}/models?pageSize=200",
                                 headers={"x-goog-api-key": config.GEMINI_API_KEY})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read())
    return [m["name"].split("/", 1)[-1] for m in data.get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])]


class GroqLLM(BaseLLM):
    """Groq over its OpenAI-compatible chat API (stdlib only). Needs GROQ_API_KEY; model from GROQ_MODEL."""
    name = "groq"
    RETRY_CODES = (429, 500, 502, 503)

    def chat(self, system, user):
        if not config.GROQ_API_KEY:
            raise LLMError("GROQ_API_KEY is not set (put it in .env, which is git-ignored)")
        body = {"model": self.model, "temperature": 0.2, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if self.model.startswith("openai/gpt-oss") and config.GROQ_REASONING_EFFORT:
            body["reasoning_effort"] = config.GROQ_REASONING_EFFORT     # hidden reasoning tokens count against the daily quota
        delay = 5
        for attempt in range(6):
            try:
                with urllib.request.urlopen(_groq_request("/chat/completions", body), timeout=300) as r:
                    data = json.loads(r.read())
                return data["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as e:
                raw = e.read()
                detail = raw[:300]
                if e.code == 429 and b"per day" in raw:      # daily token quota: waiting minutes per call cannot finish a run
                    raise LLMError(f"Groq daily token quota exhausted for {self.model}; set GROQ_MODEL to another model or wait") from e
                if e.code == 400 and b"json_validate_failed" in raw and attempt < 3:
                    body["temperature"] = 0.6                 # model produced invalid JSON: sample again, a little more freely
                    continue
                if e.code in self.RETRY_CODES and attempt < 5:
                    wait = e.headers.get("retry-after") if e.headers else None
                    time.sleep(float(wait) if wait and wait.replace(".", "", 1).isdigit() else delay)
                    delay = min(delay * 2, 60)
                    continue
                raise LLMError(f"Groq HTTP {e.code}: {detail!r}") from e
            except urllib.error.URLError as e:
                raise LLMError(f"Cannot reach Groq API ({e.reason})") from e


def _groq_request(path, body=None):
    # Groq sits behind Cloudflare, which rejects Python's default User-Agent; send a generic client name.
    return urllib.request.Request(config.GROQ_BASE + path, data=json.dumps(body).encode() if body else None,
                                  headers={"Content-Type": "application/json", "User-Agent": "rfp-agents/0.1",
                                           "Authorization": f"Bearer {config.GROQ_API_KEY}"})


def list_groq_models() -> list:
    with urllib.request.urlopen(_groq_request("/models"), timeout=60) as r:
        return sorted(m["id"] for m in json.loads(r.read()).get("data", []))


def list_models() -> list:
    """Models the configured provider's key can use."""
    return {"gemini": list_gemini_models, "groq": list_groq_models}[config.PROVIDER]()


def get_llm(role: str) -> BaseLLM:
    cls = {"ollama": OllamaLLM, "gemini": GeminiLLM, "groq": GroqLLM}.get(config.PROVIDER)
    if cls is None:
        raise LLMError(f"Unknown LLM_PROVIDER {config.PROVIDER!r}")
    return cls(role, config.model_for(role))
