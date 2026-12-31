"""Settings for the news pipeline. Most can be overridden with environment variables."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# Categories shown in the app (id -> Bangla label). Order = tab order.
CATEGORIES = [
    ("national", "জাতীয়"),
    ("politics", "রাজনীতি"),
    ("international", "আন্তর্জাতিক"),
    ("sports", "খেলা"),
    ("crime", "অপরাধ"),
    ("economy", "অর্থনীতি"),
    ("entertainment", "বিনোদন"),
    ("technology", "প্রযুক্তি"),
    ("education", "শিক্ষা"),
    ("health", "স্বাস্থ্য"),
    ("environment", "আবহাওয়া ও পরিবেশ"),
    ("others", "অন্যান্য"),
]
CATEGORY_IDS = [c for c, _ in CATEGORIES]

# How far back to look at articles, in hours.
WINDOW_HOURS = _int("WINDOW_HOURS", 36)
FIRST_RUN_HOURS = _int("FIRST_RUN_HOURS", 12)
# Newest items taken from each source per run.
MAX_ITEMS_PER_SOURCE = _int("MAX_ITEMS_PER_SOURCE", 80)

# Story selection.
MIN_IMPORTANCE = _int("MIN_IMPORTANCE", 4)          # 1-10, set by the AI editor
MIN_IMPORTANCE_IF_WIDELY_COVERED = _int("MIN_IMPORTANCE_IF_WIDELY_COVERED", 3)
WIDE_COVERAGE = _int("WIDE_COVERAGE", 3)            # this many outlets = widely covered
# Every category tab gets at least this many stories (if there is news with importance >= 3).
CATEGORY_MIN = _int("CATEGORY_MIN", 8)

# AI cost controls.
# Free tier for Flash-Lite is 500 requests/day per project (resets at midnight US Pacific = 2 PM Bangladesh).
DAILY_AI_CALLS = _int("DAILY_AI_CALLS", 450)   # keep a safety margin under 500 (default for any model not listed below)
# Each model has its own free daily allowance. Order of use is GEMINI_MODELS below: the main model writes
# everything until its allowance is used up, then the next one continues. Kept a little under Google's numbers.
MODEL_DAILY_LIMITS = {
    "gemini-3.5-flash-lite": _int("LIMIT_35_FLASH_LITE", 450),  # Google: 500/day
    "gemini-3.1-flash-lite": _int("LIMIT_31_FLASH_LITE", 450),  # Google: 500/day
    "gemini-3.8-flash": _int("LIMIT_38_FLASH", 18),             # Google: 20/day
    "gemini-2.5-flash-lite": 0,                                 # shut down by Google; never used
    "gemma-4-31b-it": _int("LIMIT_GEMMA", 1400),                # Google: about 1,500/day (see AI Studio)
    "gemma-4-26b-a4b-it": _int("LIMIT_GEMMA26", 1400),          # its own separate 1,500/day
}


# Emergency backup from another company (Groq), used only when every Gemini model is down or used up.
# Free plan for openai/gpt-oss-120b: 1,000 requests/day, 200K tokens/day, 8K tokens/minute.
# Second backup, before Groq: Gemma 4 (Google's open model) on the same free Gemini key.
GEMMA_MODEL = os.environ.get("GEMMA_MODEL", "gemma-4-31b-it").strip()  # empty = do not use Gemma
GEMMA_MODELS = [m for m in dict.fromkeys([GEMMA_MODEL, "gemma-4-26b-a4b-it"]) if m]  # each has its own allowance
GEMMA_CALLS_PER_RUN = _int("GEMMA_CALLS_PER_RUN", 25)    # 1,400/day over 48 runs leaves room
GEMMA_TOKENS_PER_MINUTE = _int("GEMMA_TOKENS_PER_MINUTE", 14000)  # reported free limit about 16K
GEMMA_EDITOR_CALLS = 4         # of those, at most this many for the editor
GEMMA_EDITOR_BATCH = 30        # headlines per editor call
GEMMA_SUMMARY_BATCH = 3        # stories per brief call
GEMMA_EXCERPT_CHARS = 1200     # source text per outlet
# Third backup, before Groq: Mistral (free "Experiment" plan; key in the MISTRAL_API_KEY secret).
MISTRAL_MODEL = os.environ.get("MISTRAL_MODEL", "").strip() or "mistral-large-latest"
MISTRAL_BACKUP_MODELS = ["mistral-medium-latest", "mistral-small-latest"]  # if the free plan lacks the first
MISTRAL_CALLS_PER_RUN = _int("MISTRAL_CALLS_PER_RUN", 30)
MISTRAL_EDITOR_CALLS = 10      # of those, at most this many for the editor (the rest write briefs)
MISTRAL_EDITOR_BATCH = 60      # headlines per editor call (large allowance: same as Gemini)
MISTRAL_SUMMARY_BATCH = 5      # stories per brief call (same as Gemini)
MISTRAL_EXCERPT_CHARS = 1500   # source text per outlet (same as Gemini)
GROQ_MODEL = os.environ.get("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
GROQ_BACKUP_MODELS = ["qwen/qwen3.8-27b"]  # Groq limits are per model: a second model doubles the free allowance
GROQ_DAILY_TOKENS = _int("GROQ_DAILY_TOKENS", 180000)   # safety margin under 200K
GROQ_TOKENS_PER_MINUTE = _int("GROQ_TOKENS_PER_MINUTE", 7000)  # safety margin under 8K
GROQ_MAX_CALLS_PER_RUN = _int("GROQ_MAX_CALLS_PER_RUN", 12)
GROQ_RUN_TOKENS = _int("GROQ_RUN_TOKENS", 22000)  # per run, so the free daily 180K covers about 8 runs of an outage
GROQ_EDITOR_CALLS = 1          # of those, for the editor: it judges the 30 newest headlines
GROQ_EDITOR_BATCH = 30         # headlines per editor call (small: per-minute token limit)
GROQ_SUMMARY_BATCH = 3         # stories per brief call (the long instructions are sent once for all three)
GROQ_EXCERPT_CHARS = 900       # source text per outlet
# Free backups from other companies (OpenAI-style APIs), tried after Gemma and before Groq.
# OVHcloud AI Endpoints (France): no account needed; 2 requests a minute per model for anonymous use.
OVH_URL = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/chat/completions"
OVH_MODELS = ["gpt-oss-120b", "Qwen3.8-27B", "Meta-Llama-3_3-70B-Instruct"]  # a model it does not have is skipped
OVH_CALLS_PER_RUN = _int("OVH_CALLS_PER_RUN", 12)
# Z.ai (China): free GLM Flash models, one request at a time; key in the ZAI_API_KEY secret.
ZAI_URL = "https://api.z.ai/api/paas/v4/chat/completions"
ZAI_MODELS = ["glm-4.7-flash", "glm-4.5-flash"]
ZAI_CALLS_PER_RUN = _int("ZAI_CALLS_PER_RUN", 20)
# OpenRouter: free models (IDs ending ":free"), 50 requests a day in total, failed ones included; key in the
# OPENROUTER_API_KEY secret. "openrouter/free" picks whichever free model is available. Last backup, after Groq.
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS = ["openrouter/free"]
OPENROUTER_CALLS_PER_RUN = _int("OPENROUTER_CALLS_PER_RUN", 6)  # 50 a day: enough for several outage runs
GROQ_REWRITE_IMPORTANCE = 6    # briefs from the backup with at least this importance are rewritten by Gemini later
# How long to wait for one answer, in seconds. Gemini normally answers in 3-15 s; Gemma once took 53 s.
# (Changed 10 Dec 2026: Gemini 120 -> 90. Set GEMINI_TIMEOUT_S back to 120 to undo.)
GEMINI_TIMEOUT_S = _int("GEMINI_TIMEOUT_S", 90)
GEMMA_TIMEOUT_S = _int("GEMMA_TIMEOUT_S", 120)
# A Gemini model that fails this many times in one run (even if it answers in between) is set aside for the rest
# of that run, and the next Gemini model takes over. (Added 10 Dec 2026; set to 99 to undo.)
GEMINI_FAILS_PER_MODEL = _int("GEMINI_FAILS_PER_MODEL", 5)
# A run stops starting new AI requests after this many minutes of AI work (stories wait for the next run), so an
# outage cannot make one run take a quarter of an hour. Counted from the start of the AI step (since 11 Dec 2026;
# before that from the start of the run, so slow collecting ate into the AI's time).
AI_TIME_LIMIT_MIN = _int("AI_TIME_LIMIT_MIN", 10)
# A backup that failed (busy, down, timed out) is skipped for this many minutes in the next runs.
HELPER_REST_MIN = _int("HELPER_REST_MIN", 50)
# Slow backups (OVHcloud, Z.ai: often over a minute per answer in an outage) are only started in the first this
# many minutes of the AI work. (Added 10 Dec 2026 with the new order Gemma -> Groq -> OVHcloud/Z.ai -> OpenRouter;
# set to 10 to undo this part.)
SLOW_BACKUP_START_MIN = _int("SLOW_BACKUP_START_MIN", 6)

# Extra article pages read from the news sites each run, on top of their feeds. Lowered on 11 Dec 2026 because many
# sites started closing connections the afternoon these checks began (maybe our extra visits, maybe the network).
# If the sites keep failing at these lower numbers, the cause is the network: set them back to 60 and 40.
DATE_RECHECK_PER_RUN = _int("DATE_RECHECK_PER_RUN", 40)    # undated stories on show: is the article really new?
PHOTO_CONFIRM_PER_RUN = _int("PHOTO_CONFIRM_PER_RUN", 20)  # chosen story photo: is it on the article's own page?
# Stories whose photos are compared across outlets each run (photos mostly come from separate image servers).
PHOTO_COMPARE_PER_RUN = _int("PHOTO_COMPARE_PER_RUN", 15)


def model_daily_limit(model):
    return MODEL_DAILY_LIMITS.get(model, DAILY_AI_CALLS)
RUNS_PER_HOUR = _int("RUNS_PER_HOUR", 2)       # how often the timer runs (2 = every 30 minutes)
MAX_LLM_CALLS_PER_RUN = _int("MAX_LLM_CALLS_PER_RUN", 30)
MAX_EDITOR_ITEMS_PER_RUN = _int("MAX_EDITOR_ITEMS_PER_RUN", 500)
EDITOR_BATCH = _int("EDITOR_BATCH", 60)            # fewer headlines per call = more careful judging
MAX_SUMMARIES_PER_RUN = _int("MAX_SUMMARIES_PER_RUN", 120)
SUMMARY_BATCH = _int("SUMMARY_BATCH", 5)           # 5 stories per call keeps every brief accurate
# Stories older than this (hours since first report) only get a brief if importance >= 7.
FRESH_HOURS = _int("FRESH_HOURS", 18)
SOURCES_PER_STORY = _int("SOURCES_PER_STORY", 3)
EXCERPT_CHARS = _int("EXCERPT_CHARS", 1500)

# Title similarity needed to put two headlines in the same story (0-1).
CLUSTER_THRESHOLD = float(os.environ.get("CLUSTER_THRESHOLD", "0.30"))

# Gemini models to try, in order. The first one that exists for your key is used.
GEMINI_MODELS = [m for m in [
    os.environ.get("GEMINI_MODEL", "").strip(),
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash-lite",
] if m]

# URL parts that are never news briefs (opinion, galleries, horoscope ...).
SKIP_URL_PATTERNS = [
    "/opinion", "/op-ed", "/editorial", "/column", "/photo", "/gallery", "/video",
    "/horoscope", "/rashifal", "/lifestyle/recipe", "/podcast", "/live/", "/quiz",
    "/advertorial", "/sponsored", "/feature/rashi", "/reflections/", "/long-read/",
]

USER_AGENT = os.environ.get(
    "BOT_USER_AGENT",
    "BanglaNewsBriefBot/1.0 (+https://github.com/; short summaries that link back to the original)",
)
ROBOTS_AGENT = "BanglaNewsBriefBot"


def load_sources():
    with open(os.path.join(ROOT, "config", "sources.json"), encoding="utf-8") as f:
        data = json.load(f)
    return [s for s in data["sources"] if s.get("enabled", True)]
