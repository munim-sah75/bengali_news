"""Gemini API client (plain REST, no SDK) with a per-run call budget, model fallback and
a mock mode for offline tests (LLM_MOCK=1)."""
import json
import os
import re
import time
import urllib.request
from urllib.error import HTTPError, URLError

from . import config

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class Gemini:
    """Uses the models in order: the main model first, then the backups. Each model has its own free daily
    allowance; a model whose allowance is used up today, or that keeps failing this run, is skipped."""

    def __init__(self):
        self.key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.models = list(config.GEMINI_MODELS)
        self.calls = 0
        self.max_calls = config.MAX_LLM_CALLS_PER_RUN
        self.exhausted = False
        self.used_model = None
        self.tokens_in = 0
        self.tokens_out = 0
        self.errors = 0          # calls that came back with an error
        self.ok_calls = 0        # calls that came back with an answer (the per-run limit counts these)
        self.max_errors = 12     # failed tries allowed per run, so an unstable Gemini cannot stall a run
        self.down = set()        # models that kept failing in this run: later batches skip them
        self.last_error = False  # True when the last request failed because of Gemini trouble
        self.day_counts = {}     # model -> requests sent today (shared with the saved state)
        self.answered_by = {}    # model -> answers this run (for the log)

    def usable(self, model):
        limit = config.model_daily_limit(model)
        return model not in self.down and self.day_counts.get(model, 0) < limit

    def _first_usable(self, start=0):
        return next((i for i in range(start, len(self.models)) if self.usable(self.models[i])), None)

    @property
    def available(self):
        return (bool(self.key) and not self.exhausted and self._first_usable() is not None
                and self.ok_calls < self.max_calls and self.errors < self.max_errors)

    def _post(self, model, body):
        req = urllib.request.Request(
            API.format(model=model), data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self.key})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8"))
            except ValueError:
                return e.code, {}
        except (URLError, TimeoutError, OSError, ValueError) as e:
            print(f"  ! Gemini network error: {e}")
            return 0, {}

    def _switch(self, idx, why):
        """Move to the next usable backup model; returns its index or None."""
        nxt = self._first_usable(idx + 1)
        if nxt is not None:
            print(f"  ! {self.models[idx]} {why}; using backup model {self.models[nxt]}")
        return nxt

    def json(self, system, prompt, schema, temperature=0.3):
        """Ask for JSON matching `schema`. Returns parsed JSON or None."""
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        attempts = 0
        idx = self._first_usable()
        self.last_error = False
        while self.available and idx is not None:
            model = self.models[idx]
            self.calls += 1
            self.day_counts[model] = self.day_counts.get(model, 0) + 1
            status, data = self._post(model, body)
            if status == 200:
                self.ok_calls += 1
                self.last_error = False
                self.used_model = model
                self.answered_by[model] = self.answered_by.get(model, 0) + 1
                usage = data.get("usageMetadata", {})
                self.tokens_in += usage.get("promptTokenCount", 0)
                self.tokens_out += usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
                return _parse(data)
            msg = json.dumps(data)[:300]
            if status == 404 or (status == 400 and "model" in msg.lower() and "not" in msg.lower()):
                print(f"  ! model {model} not available, trying next")
                self.down.add(model)
                idx = self._first_usable(idx + 1)
                attempts = 0
                continue
            self.errors += 1
            self.last_error = True
            attempts += 1
            if status == 429:
                low = msg.lower()
                if "per day" in low or "perday" in low or "daily" in low or attempts >= 3:
                    # this model's free allowance is used up for today: the next model has its own allowance
                    self.day_counts[model] = max(self.day_counts.get(model, 0), config.model_daily_limit(model))
                    idx = self._switch(idx, "has used its free daily allowance")
                    attempts = 0
                    if idx is None:
                        print("  ! every model's free daily allowance is used; AI work waits until 2 PM (Bangladesh)")
                        self.exhausted = True
                        return None
                    continue
                wait = 30 * attempts  # too many requests per minute: slow down
                print(f"  ! Gemini says too many requests; waiting {wait}s")
                time.sleep(wait)
                continue
            if status in (0, 500, 502, 503, 504):
                if attempts >= 4:
                    self.down.add(model)
                    nxt = self._switch(idx, "keeps failing")
                    if nxt is not None:
                        idx, attempts = nxt, 3  # backup gets 1 try: if the main model is down, backups usually are too
                        continue
                    if self._first_usable() is None:
                        print("  ! Gemini is down for every model right now; AI work waits for the next run")
                        self.exhausted = True
                    else:
                        print(f"  ! Gemini error {status} four times; these stories are retried next run")
                    return None
                wait = 10 * 2 ** (attempts - 1)  # 10s, 20s, 40s: give a busy server time to recover
                print(f"  ! Gemini error {status} (busy or down); retrying in {wait}s")
                time.sleep(wait)
                continue
            print(f"  ! Gemini error {status}: {msg}")
            return None
        return None

def _parse(data):
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except (KeyError, IndexError, TypeError):
        print(f"  ! Gemini returned no content: {json.dumps(data)[:300]}")
        return None
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\[.*\]|\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    print("  ! could not read Gemini JSON")
    return None


class MockLLM:
    """Deterministic stand-in used by the offline test (no network, no key)."""

    def __init__(self):
        self.calls = 0
        self.max_calls = 999
        self.exhausted = False
        self.used_model = "mock"
        self.tokens_in = self.tokens_out = 0
        self.available = True

    def json(self, system, prompt, schema, temperature=0.3):
        self.calls += 1
        if "EDITOR" in system:
            out = []
            for line in prompt.splitlines():
                m = re.match(r"^(N\d+) \| outlets:(\d+) \| section:([^|]*) \| (.*)$", line)
                if not m:
                    continue
                sid, outlets, section, title = m.group(1), int(m.group(2)), m.group(3).strip(), m.group(4)
                cat = "sports" if ("খেলা" in section or "sports" in section or "জিম্বাবুয়ে" in title) else "national"
                same = ""
                if "মিরপুর" in title:  # simulate the editor catching reworded duplicates
                    for l2 in prompt.splitlines():
                        if "মিরপুর" in l2 and l2.split(" | ")[0] != sid:
                            same = l2.split(" | ")[0]
                            break
                imp = 2 if "রাশিফল" in title else min(9, 4 + outlets)
                if "সিনেমা" in title:  # entertainment news that only the per-category top-up lets in
                    cat, imp = "entertainment", 3
                elif "কালবেলা" in title or "শিরোনাম" in title:
                    imp = 2
                out.append({"id": sid, "category": cat, "importance": imp, "same_as": same})
            return out
        out = []
        for m in re.finditer(r"^### STORY (S\d+)\n(?:.*\n)*?Headline: (.*)$", prompt, re.M):
            out.append({"id": m.group(1), "headline": m.group(2)[:60],
                        "summary": "এটি পরীক্ষামূলক সারাংশ। এখানে মূল ঘটনার সংক্ষিপ্ত বিবরণ থাকবে। বিস্তারিত মূল সংবাদে।",
                        "category": "", "skip": False})
        return out
