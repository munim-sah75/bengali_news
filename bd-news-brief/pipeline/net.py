"""Polite HTTP: one request at a time per website, robots.txt respected, gzip handled.

For offline tests set FIXTURE_DIR to a folder holding index.json ({url: filename}).
"""
import gzip
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import urllib.robotparser
from urllib.error import HTTPError, URLError

from . import config

MIN_INTERVAL = float(os.environ.get("MIN_REQUEST_INTERVAL", "0.8"))  # seconds between hits to one site

_locks = {}
_last = {}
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


def fetch(url, timeout=20, max_bytes=6_000_000, check_robots=True):
    """Return (status, text). status is 0 on network error; text is None unless 200."""
    if os.environ.get("FIXTURE_DIR"):
        path = _fixture_map().get(url)
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return 200, f.read()
        return 404, None

    if check_robots and not allowed(url):
        return 403, None

    host = urllib.parse.urlsplit(url).netloc
    with _guard:
        lock = _locks.setdefault(host, threading.Lock())
    with lock:
        wait = MIN_INTERVAL - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.time()
        req = urllib.request.Request(url, headers={
            "User-Agent": config.USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml,application/rss+xml,*/*;q=0.8",
            "Accept-Language": "bn,en;q=0.7",
            "Accept-Encoding": "gzip",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(max_bytes)
                if r.headers.get("Content-Encoding", "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                charset = r.headers.get_content_charset() or "utf-8"
                return 200, data.decode(charset, errors="replace")
        except HTTPError as e:
            return e.code, None
        except (URLError, TimeoutError, OSError, ValueError, EOFError) as e:
            print(f"  ! network error {url}: {e}")
            return 0, None


def get(url, **kw):
    return fetch(url, **kw)[1]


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
    return rp.can_fetch(config.ROBOTS_AGENT, url)


def robots_text(root):
    return get(root.rstrip("/") + "/robots.txt", check_robots=False)
