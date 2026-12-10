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
        self.day_counts = {}     # model -> answers received today (shared with the saved state)
        self.times = []          # seconds each successful answer took (for the log)
        self.answered_by = {}    # model -> answers this run (for the log)
        self.quick = False       # True when Gemini was down in a recent run: fewer retries, less waiting
        self.timeout = config.GEMINI_TIMEOUT_S  # Gemma (same server) keeps the longer GEMMA_TIMEOUT_S
        self.all_down = False    # True when every model failed in this run
        self.fails = {}          # model -> busy/down errors in this run (a model that keeps failing is set aside)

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
            headers={"Content-Type": "application/json", "x-goog-api-key": self.key,
                     "User-Agent": "Sarkotha-NewsBrief/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=getattr(self, "timeout", config.GEMMA_TIMEOUT_S)) as r:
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
            started = time.time()
            status, data = self._post(model, body)
            if status == 200:
                # only answers count toward the daily allowance: Google does not seem to count "busy" refusals,
                # and if it does, its own "daily limit" reply (429) still switches to the next model
                self.day_counts[model] = self.day_counts.get(model, 0) + 1
                self.times.append(time.time() - started)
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
                self.fails[model] = self.fails.get(model, 0) + 1
                flaky = self.fails[model] >= config.GEMINI_FAILS_PER_MODEL and self._first_usable(idx + 1) is not None
                if attempts >= 4 or (self.quick and attempts >= 2) or flaky:
                    self.down.add(model)
                    nxt = self._switch(idx, "keeps failing")
                    if nxt is not None:
                        idx, attempts = nxt, 3  # backup gets 1 try: if the main model is down, backups usually are too
                        continue
                    if self._first_usable() is None:
                        print("  ! every Gemini model is down right now")
                        self.exhausted = True
                        self.all_down = True
                    else:
                        print(f"  ! Gemini error {status} four times; these stories are retried next run")
                    return None
                wait = 10 * 2 ** (attempts - 1)  # 10s, 20s, 40s: give a busy server time to recover
                if attempts == 1 and status:
                    why = ((data.get("error") or {}).get("message") or "")[:90] if isinstance(data, dict) else ""
                    if why:
                        print(f"  ! {model} says: {why}")
                print(f"  ! Gemini error {status} (busy or down); retrying in {wait}s")
                time.sleep(wait)
                continue
            print(f"  ! Gemini error {status}: {msg}")
            return None
        return None

def _loads_json(text):
    """JSON from a model's text answer: tolerates ```json fences, <think>...</think> notes and extra words."""
    if not isinstance(text, str):
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}|\[.*\]", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def _items(obj):
    """The list of answers inside a JSON reply: a list itself, {"items": [...]}, or the one list in an object."""
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        if isinstance(obj.get("items"), list):
            return obj["items"]
        lists = [v for v in obj.values() if isinstance(v, list)]
        if len(lists) == 1:
            return lists[0]
    return None


def _role(name, tag, ed_batch, ed_calls, batch, chars, outlets, all_existing):
    """How much work a backup gets per request (used by run.py)."""
    return dict(name=name, tag=tag, ed_batch=ed_batch, ed_calls=ed_calls, batch=batch, chars=chars,
                outlets=outlets, all_existing=all_existing)


def _json_schema(schema):
    """Gemini's schema style (type: "ARRAY") to plain JSON Schema (type: "array"), which Gemma reads."""
    if isinstance(schema, dict):
        return {k: (v.lower() if k == "type" and isinstance(v, str) else _json_schema(v)) for k, v in schema.items()}
    if isinstance(schema, list):
        return [_json_schema(v) for v in schema]
    return schema


class Gemma:
    """Second backup: Google's open model Gemma 4, on the same free Gemini key. Used when every Gemini model is
    down or used up, before Groq. Its own daily allowance (about 1,500 requests) and a per-minute token limit,
    so calls are spaced out. Anything unexpected from Google turns it off for the run, and Groq takes over."""

    def __init__(self, model=None):
        self.key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.model = model or config.GEMMA_MODEL
        size = "26B" if "26b" in self.model else "31B" if "31b" in self.model else ""
        self.label = ("Gemma " + size).strip()
        self.role = _role("backup " + self.label, "gemma", config.GEMMA_EDITOR_BATCH, config.GEMMA_EDITOR_CALLS,
                          config.GEMMA_SUMMARY_BATCH, config.GEMMA_EXCERPT_CHARS, 2, False)
        self.calls = self.ok_calls = self.errors = 0
        self.max_calls = config.GEMMA_CALLS_PER_RUN
        self.tokens_in = self.tokens_out = 0
        self.day_counts = {}         # shared with the saved state (same dict as Gemini's)
        self.exhausted = False
        self.last_error = False
        self.used_model = None
        self.recent = []             # (time, tokens) of the last minute, for pacing
        self.mode = 0                # 0: schema + no thinking; 1: schema only; 2: plain JSON in the instructions
        self.times = []              # seconds each successful answer took (for the log)
        self.down_reason = ""

    @property
    def available(self):
        return (bool(self.key) and bool(self.model) and not self.exhausted and self.ok_calls < self.max_calls
                and self.errors < 3 and self.day_counts.get(self.model, 0) < config.model_daily_limit(self.model))

    def _pace(self, need):
        while True:
            now = time.time()
            self.recent = [(t, n) for t, n in self.recent if now - t < 60]
            if not self.recent or sum(n for _, n in self.recent) + need <= config.GEMMA_TOKENS_PER_MINUTE:
                return
            time.sleep(max(1.0, 61 - (now - self.recent[0][0])))

    def _body(self, system, prompt, schema, temperature):
        if self.mode >= 2:
            system = (system + "\n\nReply with JSON only, no other text: a JSON array with one item per input, "
                      "each item having these fields: " + _schema_fields(schema))
        gen = {"temperature": temperature}
        if self.mode < 2:
            gen["responseMimeType"] = "application/json"
            gen["responseJsonSchema"] = _json_schema(schema)
        if self.mode < 1:
            gen["thinkingConfig"] = {"thinkingLevel": "minimal"}  # no long thinking: faster, fewer tokens
        return {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": gen}

    @property
    def ready(self):
        return bool(self.key) and bool(self.model)

    def ready_line(self, ai_day):
        return (f"Backup {self.label} ready: {ai_day['models'].get(self.model, 0)}/"
                f"{config.model_daily_limit(self.model)} used today")

    def _stop(self, why):
        print(f"  ! {self.label} {why}; it is off for this run")
        self.down_reason = why
        self.exhausted = True
        return None

    def json(self, system, prompt, schema, temperature=0.3):
        estimate = (len(system) + len(prompt)) // 3 + 1500  # rough tokens for Bangla text + answer
        attempts = 0
        self.last_error = False
        while self.available:
            self._pace(estimate)
            self.calls += 1
            started = time.time()
            status, data = Gemini._post(self, self.model, self._body(system, prompt, schema, temperature))
            if status == 200:
                self.day_counts[self.model] = self.day_counts.get(self.model, 0) + 1  # answers only
                self.times.append(time.time() - started)
                usage = data.get("usageMetadata", {})
                used = usage.get("totalTokenCount") or estimate
                self.recent.append((time.time(), used))
                self.tokens_in += usage.get("promptTokenCount", 0)
                self.tokens_out += usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)
                result = _parse(data)
                if isinstance(result, dict) and isinstance(result.get("items"), list):
                    result = result["items"]
                if not isinstance(result, list):
                    self.errors += 1
                    self.last_error = True
                    if self.mode < 2:
                        self.mode = 2  # it answered but not in the right shape: ask for plain JSON instead
                        continue
                    return None
                self.ok_calls += 1
                self.used_model = self.model
                return result
            msg = json.dumps(data)[:300]
            self.recent.append((time.time(), estimate))
            if status == 400 and self.mode < 2:
                self.mode += 1  # a setting Gemma does not take: try again with fewer settings
                print(f"  ! {self.label} did not accept a setting ({msg[:100]}); trying simpler request")
                continue
            if status == 404:
                return self._stop(f"model {self.model} not found")
            if status in (401, 403):
                return self._stop(f"refused the request ({status})")
            self.errors += 1
            self.last_error = True
            attempts += 1
            if status == 429:
                if "per day" in msg.lower() or "perday" in msg.lower():
                    self.day_counts[self.model] = config.model_daily_limit(self.model)
                    return self._stop("has used its free daily allowance")
                if attempts >= 3:
                    return self._stop("says too many requests")
                print(f"  ! {self.label} says too many requests; waiting {30 * attempts}s")
                time.sleep(30 * attempts)
                continue
            if status in (0, 500, 502, 503, 504):
                if attempts >= 2:
                    return self._stop(f"error {status} twice (busy or down)")
                print(f"  ! {self.label} error {status}; retrying in 10s")
                time.sleep(10)
                continue
            return self._stop(f"error {status}: {msg[:120]}")
        return None


GROQ_API = "https://api.groq.com/openai/v1/chat/completions"


def _schema_fields(schema):
    """Plain description of the fields each item must have (Groq JSON mode needs it in the instructions)."""
    props = (schema.get("items") or {}).get("properties", {})
    out = []
    for name, spec in props.items():
        kind = spec.get("type", "STRING").lower()
        if spec.get("enum"):
            out.append(f'"{name}": one of {", ".join(spec["enum"])}')
        else:
            out.append(f'"{name}": {kind}')
    return "; ".join(out)


class Compat:
    """A free backup with an OpenAI-style API (OVHcloud, Z.ai, Mistral). Tries its models in order: a model the
    service does not offer, or one that is busy or rate-limited, hands over to the next. Anything else unexpected
    turns this backup off for the run, and the next backup takes over."""

    def __init__(self, label, tag, url, key_env, models, max_calls, gap, role, needs_key=True, reasoning=False,
                 extra=None, timeout=85):
        self.label, self.url = label, url
        self.key = os.environ.get(key_env, "").strip() if key_env else ""
        self.needs_key = needs_key
        self.models = [m for m in models if m]
        self.max_calls, self.gap = max_calls, gap
        self.role = role
        self.calls = self.ok_calls = self.errors = 0
        self.tokens_in = self.tokens_out = 0
        self.exhausted = False
        self.last_error = False
        self.used_model = None
        self.times = []
        self.last_sent = {}             # model -> time of its last request (spacing for per-model limits)
        self.json_mode = True           # ask for a JSON answer; dropped if the service does not take it
        self.reasoning = reasoning      # gpt-oss: "reasoning_effort": low keeps answers fast
        self.after_groq = False         # True: tried only after Groq (Groq is faster; see run.pick_ai)
        self.slow = False               # True: answers can take over a minute, so only started early in a run
        self.extra = dict(extra or {})  # service-specific settings (dropped if the service refuses them)
        self.timeout = timeout          # seconds; a slow answer during an outage is not worth a long wait

    @property
    def model(self):
        return self.models[0] if self.models else ""

    @property
    def ready(self):
        return bool(self.models) and (bool(self.key) or not self.needs_key)

    def ready_line(self, ai_day):
        return f"Backup {self.label} ready ({self.model})"

    @property
    def available(self):
        return self.ready and not self.exhausted and self.ok_calls < self.max_calls and self.errors < 5

    def _post(self, body):
        headers = {"Content-Type": "application/json", "Accept": "application/json",
                   "User-Agent": "Sarkotha-NewsBrief/1.0"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        req = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8"))
            except ValueError:
                return e.code, {}
        except (URLError, TimeoutError, OSError, ValueError) as e:
            print(f"  ! {self.label} network error: {e}")
            return 0, {}

    def _next_model(self, why):
        dropped = self.models.pop(0)
        if self.models:
            print(f"  ! {self.label}: {dropped} {why}; trying {self.models[0]}")
            return True
        return self._stop(f"{dropped} {why}") or False

    def _stop(self, why):
        print(f"  ! {self.label} {why}; it is off for this run")
        self.exhausted = True
        return None

    def json(self, system, prompt, schema, temperature=0.3):
        system2 = (system + "\n\nReply with JSON only: an object {\"items\": [...]} with one item per input, "
                   "each item having these fields: " + _schema_fields(schema))
        attempts = 0
        self.last_error = False
        while self.available:
            model = self.model
            body = {"model": model,
                    "messages": [{"role": "system", "content": system2}, {"role": "user", "content": prompt}],
                    "temperature": temperature,
                    "max_tokens": 8000}
            if self.json_mode:
                body["response_format"] = {"type": "json_object"}
            if self.reasoning:
                body["reasoning_effort"] = "low"
            body.update(self.extra)
            wait = self.gap - (time.time() - self.last_sent.get(model, 0))
            if wait > 0:
                time.sleep(wait)  # stay under the service's requests-per-minute limit for this model
            self.last_sent[model] = time.time()
            self.calls += 1
            started = time.time()
            status, data = self._post(body)
            if status == 200:
                usage = data.get("usage") or {}
                self.tokens_in += usage.get("prompt_tokens", 0) or 0
                self.tokens_out += usage.get("completion_tokens", 0) or 0
                try:
                    text = data["choices"][0]["message"]["content"]
                    if isinstance(text, list):
                        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
                except (KeyError, IndexError, TypeError):
                    text = None
                result = _items(_loads_json(text))
                if result is None:
                    self.errors += 1
                    self.last_error = True
                    print(f"  ! could not read {self.label} JSON")
                    return None
                self.ok_calls += 1
                self.times.append(time.time() - started)
                self.used_model = model
                return result
            msg = json.dumps(data)[:300]
            low = msg.lower()
            if status == 400 and self.json_mode and ("response_format" in low or "json" in low):
                self.json_mode = False  # the service does not take a JSON setting: the instructions ask for JSON
                continue
            if status == 400 and self.reasoning and "reasoning" in low:
                self.reasoning = False
                continue
            refused = [k for k in self.extra if k in low] if status == 400 else []
            if refused:
                for k in refused:
                    self.extra.pop(k)  # the service does not take this setting: send without it
                continue
            if status in (400, 404) and "model" in low:
                if not self._next_model("is not offered"):
                    return None
                continue
            if status in (401, 403):
                return self._stop(f"refused the request ({status}) {msg[:150]}")
            self.errors += 1
            self.last_error = True
            attempts += 1
            if status == 429:
                if len(self.models) > 1:  # limits are per model: the next model has its own
                    if not self._next_model("is busy (too many requests)"):
                        return None
                    continue
                if attempts >= 2:
                    return self._stop("says too many requests")
                time.sleep(max(self.gap, 20))
                continue
            if status in (0, 500, 502, 503, 504):
                why = "did not answer in time" if status == 0 else f"error {status} (busy or down)"
                if attempts >= 2 or len(self.models) > 1:  # busy: the next model is often free
                    if len(self.models) > 1:
                        if not self._next_model(why):
                            return None
                        attempts = 0
                        continue
                    return self._stop(f"error {status} twice (busy or down)")
                if status == 0:
                    return self._stop(why)  # a service that times out is overloaded: waiting again wastes minutes
                print(f"  ! {self.label} error {status}; retrying in 10s")
                time.sleep(10)
                continue
            return self._stop(f"error {status}: {msg[:150]}")
        return None


def make_helpers():
    """The free backups, in the order they are tried after the Gemini models (before Groq)."""
    small = _role  # shorthand
    helpers = [Gemma(m) for m in config.GEMMA_MODELS]
    helpers.append(Compat(
        "OVHcloud", "ovh", config.OVH_URL, None, config.OVH_MODELS, config.OVH_CALLS_PER_RUN, gap=31,
        role=small("backup OVHcloud", "ovh", 30, 3, 3, 1200, 2, False), needs_key=False, reasoning=True))
    helpers.append(Compat(
        "Z.ai", "zai", config.ZAI_URL, "ZAI_API_KEY", config.ZAI_MODELS, config.ZAI_CALLS_PER_RUN, gap=2,
        role=small("backup Z.ai", "zai", 40, 4, 4, 1500, None, True),
        extra={"thinking": {"type": "disabled"}}))
    helpers.append(Compat(
        "Mistral", "mistral", "https://api.mistral.ai/v1/chat/completions", "MISTRAL_API_KEY",
        [config.MISTRAL_MODEL] + list(config.MISTRAL_BACKUP_MODELS), config.MISTRAL_CALLS_PER_RUN, gap=1.2,
        role=small("backup Mistral", "mistral", config.MISTRAL_EDITOR_BATCH, config.MISTRAL_EDITOR_CALLS,
                   config.MISTRAL_SUMMARY_BATCH, config.MISTRAL_EXCERPT_CHARS, None, True)))
    last = Compat(
        "OpenRouter", "openrouter", config.OPENROUTER_URL, "OPENROUTER_API_KEY", config.OPENROUTER_MODELS,
        config.OPENROUTER_CALLS_PER_RUN, gap=4,
        role=small("backup OpenRouter", "openrouter", 30, 1, 4, 1200, 2, False))
    last.after_groq = True
    helpers.append(last)
    for h in helpers:
        if isinstance(h, Compat) and h.label in ("OVHcloud", "Z.ai"):
            h.after_groq = True  # changed 10 Dec 2026: Groq (fast, two models) now comes before these
            h.slow = True
    return [h for h in helpers if h.ready]


class Groq:
    """Emergency backup from another company, used only when every Gemini model is down or used up.
    Kept inside Groq's free limits: tokens per minute (calls are spaced out) and tokens per day."""

    def __init__(self):
        self.key = os.environ.get("GROQ_API_KEY", "").strip()
        self.models = [m for m in dict.fromkeys([config.GROQ_MODEL] + list(config.GROQ_BACKUP_MODELS)) if m]
        self.day_by = {}             # model -> tokens used today (from the saved state); each has its own limit
        self.calls = self.ok_calls = self.errors = 0
        self.max_calls = config.GROQ_MAX_CALLS_PER_RUN
        self.tokens_in = self.tokens_out = 0
        self.run_tokens = 0          # tokens used in this run
        self.exhausted = False
        self.last_error = False
        self.used_model = None
        self.recent = []             # (time, tokens) of the last minute, for pacing
        self.times = []              # seconds each successful answer took (for the log)
        self.answered_by = {}        # model -> answers this run (for the log)
        self.label = "Groq"
        self.reasoning_param = True  # "reasoning_effort": low keeps answers fast and token-cheap

    @property
    def model(self):
        return self.models[0] if self.models else ""

    @property
    def day_tokens(self):
        return self.day_by.get(self.model, 0)

    def _room(self):
        """Move on to the next Groq model when this one has used its free daily allowance."""
        while self.models and self.day_by.get(self.models[0], 0) >= config.GROQ_DAILY_TOKENS:
            self.models.pop(0)

    @property
    def available(self):
        self._room()
        return (bool(self.key) and bool(self.models) and not self.exhausted and self.ok_calls < self.max_calls
                and self.errors < 4 and self.run_tokens < config.GROQ_RUN_TOKENS)

    def ready_line(self):
        used = ", ".join(f"{m.split('/')[-1]} {self.day_by.get(m, 0) // 1000}K" for m in self.models)
        return f"Emergency backup (Groq) ready: {used} of {config.GROQ_DAILY_TOKENS // 1000}K tokens each used today"

    def _post(self, body):
        req = urllib.request.Request(GROQ_API, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self.key}",
                                              "Accept": "application/json",
                                              "User-Agent": "Sarkotha-NewsBrief/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode("utf-8"))
            except ValueError:
                return e.code, {}
        except (URLError, TimeoutError, OSError, ValueError) as e:
            print(f"  ! Groq network error: {e}")
            return 0, {}

    def _pace(self, need):
        """Wait so that the tokens sent in any minute stay under Groq's per-minute limit."""
        while True:
            now = time.time()
            self.recent = [(t, n) for t, n in self.recent if now - t < 60]
            if not self.recent or sum(n for _, n in self.recent) + need <= config.GROQ_TOKENS_PER_MINUTE:
                return
            time.sleep(max(1.0, 61 - (now - self.recent[0][0])))

    def json(self, system, prompt, schema, temperature=0.3):
        system2 = (system + "\n\nReply with JSON only: an object {\"items\": [...]} with one item per input, "
                   "each item having these fields: " + _schema_fields(schema))
        body = {
            "model": "",
            "messages": [{"role": "system", "content": system2}, {"role": "user", "content": prompt}],
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 6000,
        }
        if self.reasoning_param:
            body["reasoning_effort"] = "low"
        estimate = (len(system2) + len(prompt)) // 2 + 1500  # rough tokens for Bangla text + answer
        attempts = 0
        self.last_error = False
        while self.available:
            body["model"] = self.model
            self._pace(estimate)
            self.calls += 1
            started = time.time()
            status, data = self._post(body)
            if status == 200:
                self.times.append(time.time() - started)
                self.answered_by[self.model] = self.answered_by.get(self.model, 0) + 1
                used = (data.get("usage") or {}).get("total_tokens", estimate)
                self.recent.append((time.time(), used))
                self.day_by[self.model] = self.day_by.get(self.model, 0) + used
                self.run_tokens += used
                self.tokens_in += (data.get("usage") or {}).get("prompt_tokens", 0)
                self.tokens_out += (data.get("usage") or {}).get("completion_tokens", 0)
                self.ok_calls += 1
                self.used_model = "groq:" + self.model
                try:
                    text = data["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError):
                    text = None
                result = _items(_loads_json(text))
                if result is None:
                    print("  ! could not read Groq JSON")
                return result
            msg = json.dumps(data)[:300]
            self.recent.append((time.time(), estimate))
            if status in (400, 404) and "model" in msg.lower() and "reasoning" not in msg.lower() and len(self.models) > 1:
                print(f"  ! Groq does not offer {self.models.pop(0)}; trying {self.models[0]}")
                continue
            if status == 400 and "reasoning" in msg.lower() and self.reasoning_param:
                self.reasoning_param = False  # model does not take this setting: send without it
                body.pop("reasoning_effort", None)
                continue
            self.errors += 1
            self.last_error = True
            attempts += 1
            low = msg.lower()
            if status == 429:
                if "per day" in low or "tpd" in low or "rpd" in low:
                    self.day_by[self.model] = config.GROQ_DAILY_TOKENS  # this model is done for today
                    self._room()
                    if self.models:
                        print(f"  ! Groq: daily limit reached; switching to {self.models[0]}")
                        attempts = 0
                        continue
                    print("  ! Groq's free daily limits are used; backup waits until tomorrow")
                    self.exhausted = True
                    return None
                if attempts >= 3:
                    return None
                time.sleep(30 * attempts)
                continue
            if status in (0, 500, 502, 503, 504) and attempts < 3:
                time.sleep(10 * attempts)
                continue
            if status == 400 and "json_validate_failed" in low and attempts < 2:
                print("  ! Groq's answer was not complete JSON; asking once more")
                continue
            if status == 401:
                print("  ! Groq key was refused; check the GROQ_API_KEY secret")
                self.exhausted = True
                return None
            if status == 403:
                print(f"  ! Groq refused the request (403) {msg[:120]}; backup is off for this run")
                self.exhausted = True
                return None
            print(f"  ! Groq error {status}: {msg}")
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


def timing_note(name, times):
    """One log line: how long answers took, to see whether a shorter wait limit would be safe."""
    if not times:
        return ""
    t = sorted(times)
    mid = t[len(t) // 2]
    over = sum(1 for x in t if x > 60)
    return (f"{name} answer times: typical {mid:.0f}s, slowest {t[-1]:.0f}s ({len(t)} answers"
            + (f"; {over} took over 60s" if over else "") + ")")
