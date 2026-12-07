"""NVIDIA NIM chat client (standard library only) with rate limit, call budget and token counts."""
import json
import os
import re
import time
import urllib.error
import urllib.request

BASE_URL = os.environ.get("NIM_BASE_URL", "https://integrate.api.nvidia.com/v1")
DEFAULT_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"


class ModelError(Exception):
    pass


class Limiter:
    def __init__(self, per_minute=30, budget=40, clock=time.monotonic, sleep=time.sleep):
        self.per_minute, self.budget, self.used = per_minute, budget, 0
        self.stamps, self.clock, self.sleep = [], clock, sleep

    def acquire(self):
        if self.used >= self.budget:
            raise ModelError(f"call budget of {self.budget} exhausted")
        now = self.clock()
        self.stamps = [s for s in self.stamps if now - s < 60]
        if len(self.stamps) >= self.per_minute:
            self.sleep(60 - (now - self.stamps.pop(0)))
        self.stamps.append(self.clock())
        self.used += 1


def parse_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    for match in re.finditer(r"\{", text):
        try:
            value, _ = json.JSONDecoder(strict=False).raw_decode(text[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict) and "action" in value:
            return value
    raise ModelError("reply did not contain a JSON object with an 'action'")


class Model:
    """Subclass and override `send` to test without a network."""

    def __init__(self, name=None, key=None, limiter=None):
        self.name = name or os.environ.get("NIM_MODEL", DEFAULT_MODEL)
        self.key = key if key is not None else os.environ.get("NVIDIA_API_KEY", "")
        self.limiter = limiter or Limiter()
        self.tokens = 0
        self.calls = 0

    def _request(self, path, payload=None):
        if not self.key:
            raise ModelError("NVIDIA_API_KEY is not set")
        request = urllib.request.Request(
            BASE_URL + path, data=json.dumps(payload).encode() if payload else None,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        last = ""
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=180) as response:
                    return json.load(response)
            except urllib.error.HTTPError as exc:
                last = f"HTTP {exc.code}: {exc.read()[:300].decode(errors='replace')}"
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = str(exc)
            time.sleep(2 ** attempt)
        raise ModelError(f"NIM request failed: {last}")

    def send(self, messages) -> tuple[str, int]:
        body = self._request("/chat/completions", {"model": self.name, "messages": messages,
                                                    "temperature": 0, "max_tokens": 4000})
        return body["choices"][0]["message"].get("content") or "", body.get("usage", {}).get("total_tokens", 0)

    def ask(self, messages) -> str:
        self.limiter.acquire()
        reply, tokens = self.send(messages)
        self.calls += 1
        self.tokens += tokens
        return reply

    def list_models(self):
        return sorted(m["id"] for m in self._request("/models")["data"])
