"""Polite HTTP: one request at a time per website, robots.txt respected, gzip handled.

For offline tests set FIXTURE_DIR to a folder holding index.json ({url: filename}).
"""
import gzip
import http.client
import json
import os
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from collections import Counter
from urllib.error import HTTPError, URLError

from . import config

MIN_INTERVAL = float(os.environ.get("MIN_REQUEST_INTERVAL", "0.8"))  # seconds between hits to one site

_locks = {}
_host_fails = {}   # website -> network failures this run
MAX_HOST_FAILS = 2  # after this many time-outs/connection failures, skip the website until the next run
_last = {}
_visits = {}  # visits to each site in this run
_waited = {}  # seconds spent pausing before visits to each site (its Crawl-delay or our usual gap), this run
_robots = {}
_guard = threading.Lock()
_fixtures = None


def _fixture_map():
    global _fixtures
    with _guard:
        if _fixtures is None:
            d = os.environ.get("FIXTURE_DIR")
            loaded = {}
            if d and os.path.exists(os.path.join(d, "index.json")):
                with open(os.path.join(d, "index.json"), encoding="utf-8") as f:
                    loaded = {k: os.path.join(d, v) for k, v in json.load(f).items()}
            _fixtures = loaded
    return _fixtures


def ascii_url(url):
    """Percent-encode Bangla (non-ASCII) letters in a link so it can be requested; already-encoded parts stay."""
    p = urllib.parse.urlsplit(url)
    try:
        host = p.netloc.encode("idna").decode("ascii")
    except UnicodeError:
        host = p.netloc
    safe = "/:@!$&'()*+,;=%~-._"
    return urllib.parse.urlunsplit((p.scheme, host, urllib.parse.quote(p.path, safe=safe),
                                    urllib.parse.quote(p.query, safe=safe + "?"), ""))


_NON_ASCII_ESC = re.compile(r"(?:%[89A-Fa-f][0-9A-Fa-f])+")
_ESC = re.compile(r"%[0-9a-fA-F]{2}")


def canon_url(url):
    """One standard spelling of a link, so the same article is recognised however a site writes its link:
    Bangla letters written as letters or as %E0%A6%9A… codes, upper- or lower-case codes. Every Bangla letter is
    written as codes (works in every browser and app); everything else in the link is left as it is."""
    url = (url or "").strip()
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if not p.scheme or not p.netloc:
        return url

    def decoded(part):  # %E0%A6%9A… -> চ (only codes for non-English letters; %2F etc. stay codes)
        def one(m):
            try:
                return urllib.parse.unquote(m.group(0), errors="strict")
            except UnicodeDecodeError:
                return m.group(0)
        return unicodedata.normalize("NFC", _NON_ASCII_ESC.sub(one, part))

    safe = "/:@!$&'()*+,;=%~-._"
    path = urllib.parse.quote(decoded(p.path), safe=safe)
    query = urllib.parse.quote(decoded(p.query), safe=safe + "?")
    path, query = (_ESC.sub(lambda m: m.group(0).upper(), x) for x in (path, query))
    try:
        host = p.netloc.encode("idna").decode("ascii").lower()
    except UnicodeError:
        host = p.netloc.lower()
    return urllib.parse.urlunsplit((p.scheme.lower(), host, path, query, ""))


def fetch(url, timeout=12, max_bytes=6_000_000, check_robots=True):
    """Return (status, text). status is 0 on network error; text is None unless 200."""
    if os.environ.get("FIXTURE_DIR"):
        path = _fixture_map().get(url)
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return 200, f.read()
        return 404, None

    host = urllib.parse.urlsplit(url).netloc
    if _host_fails.get(host, 0) >= MAX_HOST_FAILS:
        return 0, None  # this website is not answering this run; do not wait on it again
    if check_robots and not allowed(url):
        return -1, None  # -1 = the site's robots.txt does not allow our bot here

    host = urllib.parse.urlsplit(url).netloc
    with _guard:
        lock = _locks.setdefault(host, threading.Lock())
    with lock:
        wait = gap(host) - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
            _waited[host] = _waited.get(host, 0) + wait
        _last[host] = time.time()
        _visits[host] = _visits.get(host, 0) + 1
        req = urllib.request.Request(ascii_url(url), headers={
            "User-Agent": config.USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,*/*;q=0.8",
            "Accept-Language": "bn,en;q=0.7",
            "Accept-Encoding": "gzip",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                try:
                    data = r.read(max_bytes)
                except http.client.IncompleteRead as e:
                    data = e.partial  # the site cut the transfer short: keep the part that arrived
                if r.headers.get("Content-Encoding", "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
                    # decompressobj keeps whatever arrived if the transfer was cut off part-way
                    data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(data)
                charset = r.headers.get_content_charset() or "utf-8"
                return 200, data.decode(charset, errors="replace")
        except HTTPError as e:
            return e.code, None
        except (URLError, TimeoutError, OSError, ValueError, EOFError, zlib.error, http.client.HTTPException) as e:
            if isinstance(e, (URLError, TimeoutError, OSError)) and not isinstance(e, HTTPError):
                _host_fails[host] = _host_fails.get(host, 0) + 1
                if _host_fails[host] == MAX_HOST_FAILS:
                    print(f"  ! {host} is not answering; skipping it for the rest of this run")
                    return 0, None
            print(f"  ! network error {url}: {e}")
            return 0, None


def image_bytes(url, max_bytes=4_000_000):
    """Download a photo (politely, like pages) to compare it with other outlets' photos. None on any failure."""
    if os.environ.get("FIXTURE_DIR") or not allowed(url):
        return None
    host = urllib.parse.urlsplit(url).netloc
    if _host_fails.get(host, 0) >= MAX_HOST_FAILS:
        return None
    with _guard:
        lock = _locks.setdefault(host, threading.Lock())
    with lock:
        wait = gap(host) - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
            _waited[host] = _waited.get(host, 0) + wait
        _last[host] = time.time()
        _visits[host] = _visits.get(host, 0) + 1
        req = urllib.request.Request(ascii_url(url), headers={"User-Agent": config.USER_AGENT, "Accept": "image/*"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                if not r.headers.get("Content-Type", "image/").lower().startswith(("image/", "application/octet")):
                    return None
                return r.read(max_bytes)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, http.client.HTTPException):
            return None


PHOTO_PROBLEMS = Counter()  # (website, what it answered) -> count, shown in report.json


def image_ok(url):
    """False only when the photo file is surely gone (404/410). Anything else - a server that refuses bots or
    shows them a "verify you are human" page but serves real readers, network trouble - counts as OK;
    the web page and the app hide a photo that really fails to load for a reader."""
    if os.environ.get("FIXTURE_DIR"):
        return "broken" not in url
    if not allowed(url):
        return True
    host = urllib.parse.urlsplit(url).netloc
    with _guard:
        lock = _locks.setdefault(host, threading.Lock())
    with lock:
        wait = gap(host) - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
            _waited[host] = _waited.get(host, 0) + wait
        _last[host] = time.time()
        _visits[host] = _visits.get(host, 0) + 1
        req = urllib.request.Request(ascii_url(url), headers={"User-Agent": config.USER_AGENT, "Accept": "image/*"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                ctype = r.headers.get("Content-Type", "").lower()
                r.read(2048)
                if not ctype.startswith(("image/", "application/octet-stream")) and ctype:
                    PHOTO_PROBLEMS[(host, f"answers bots with {ctype.split(';')[0]} (kept)")] += 1
                return True
        except HTTPError as e:
            gone = e.code in (404, 410)
            PHOTO_PROBLEMS[(host, f"HTTP {e.code}" + (" (dropped)" if gone else " (kept)"))] += 1
            return not gone
        except (URLError, TimeoutError, OSError, ValueError):
            return True


def get(url, **kw):
    return fetch(url, **kw)[1]


CRAWL_DELAY_CAP = 10.0  # seconds; a site asking for more still gets 10 s between our visits
FREE_VISITS = 4  # robots.txt + news lists: a site's first visits in a run are not spaced out


GAP_DAYS = 7  # a pause a site asked for is kept this long after we last saw it
_kept_gaps = {}  # site -> the pause it asked for in an earlier run (from the saved state)


def load_gaps(saved, today):
    """Pauses that sites asked for in earlier runs. Until 31 Dec 2026 a run that could not read a site's robots.txt, or
    was shown a version without the pause, visited it at full speed (খবরের কাগজ: 32 visits in 35 seconds)."""
    _kept_gaps.clear()
    for host, row in (saved or {}).items():
        if (today - row["seen"]) <= GAP_DAYS:
            _kept_gaps[host] = float(row["s"])


def save_gaps(saved, today):
    """The same list with this run's robots.txt files added; pauses not seen for GAP_DAYS are forgotten."""
    out = {h: r for h, r in (saved or {}).items() if (today - r["seen"]) <= GAP_DAYS}
    with _guard:
        hosts = [urllib.parse.urlsplit(root).netloc for root in _robots]
    for h in hosts:
        asked = asked_now(h)
        if asked > 0:
            out[h] = {"s": asked, "seen": today}
    return out


def asked_now(host):
    """The pause in the robots.txt read in THIS run (seconds, 0 if none)."""
    with _guard:
        rp = _robots.get(f"https://{host}") or _robots.get(f"http://{host}")
    try:
        return float(rp.crawl_delay(config.ROBOTS_AGENT) or 0) if rp else 0.0
    except (TypeError, ValueError):
        return 0.0


def gap(host):
    """Seconds to wait between two visits to one site: our usual 0.8 s; after the first few visits in a run, the
    site's own "Crawl-delay" from its robots.txt when it asks for more (many ask for 10 s), up to 10 s.
    Crawl-delay is meant for crawlers that read page after page. Our first visits (robots.txt and one or two news
    lists, every 30 minutes) are spaced normally; only further page reads in the same run wait the full pause.
    (Spacing every visit made collecting take up to 6 minutes on 12 Dec 2026.)"""
    with _guard:
        if _visits.get(host, 0) < FREE_VISITS:
            return MIN_INTERVAL
    return max(MIN_INTERVAL, min(crawl_delay(host), CRAWL_DELAY_CAP))


def crawl_delay(host):
    """The pause a site asks for in its robots.txt, now or in the last GAP_DAYS days (seconds, 0 if none)."""
    return asked_now(host) or _kept_gaps.get(host, 0.0)


def is_slow(url):
    """True for a site that asks for 5 s or more between visits (robots.txt Crawl-delay)."""
    return crawl_delay(urllib.parse.urlsplit(url).netloc) >= 5


def allowed(url):
    """robots.txt check for our bot (missing robots.txt = allowed)."""
    parts = urllib.parse.urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    with _guard:
        rp = _robots.get(root)
    if rp is None:
        status, text = fetch(root + "/robots.txt", check_robots=False)
        rp = urllib.robotparser.RobotFileParser()
        rp.parse((text or "").splitlines() if status == 200 else [])
        with _guard:
            _robots[root] = rp
    return rp.can_fetch(config.ROBOTS_AGENT, ascii_url(url))


def robots_text(root):
    return get(root.rstrip("/") + "/robots.txt", check_robots=False)
