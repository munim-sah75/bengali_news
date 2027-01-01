"""One run of the news pipeline:

  collect new articles -> group same-event headlines -> AI editor picks what matters
  -> AI writes Bangla briefs -> write news.json (+ state.json for the next run)

Usage:
  python -m pipeline.run --out site                 # normal run (needs GEMINI_API_KEY)
  python -m pipeline.run --discover                 # only check which sources work
  python -m pipeline.run --out site --mock          # offline test with fake AI
"""
import argparse
import hashlib
import html
import io
import json
import math
import unicodedata
import urllib.parse
import os
import re
import shutil
import time
import sys
from collections import Counter
from html.parser import HTMLParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import config, extract, feeds, llm, net, textsim

STATE_VERSION = 1
STATE_RETRY_WAITS = (0, 10, 20, 30)   # seconds before each try at loading the saved state
STATE_MAX_BYTES = 80_000_000          # the saved state holds 7 days of briefs, so it is far bigger than a news page
START_FRESH = False                   # True for ONE run only if you want to forget everything and start again
BRIEF_VERSION = 3  # bump to rewrite existing briefs in the new style (see brief_outdated for what 3 rewrites)
# relative day words: right only on the day they were written, so briefs name the day and date instead
RELATIVE_DAY_RE = re.compile(r"(?<![\u0980-\u09FF])(আজ|আজকে|আজকের|গতকাল|গতকালের|আগামীকাল|আগামীকালের|পরশু)(?![\u0980-\u09FF])")
BD_TZ = timezone(timedelta(hours=6))


def bd_time(d):
    """A time as Bangladesh readers see it, e.g. 'Wednesday 9 December 2026, 14:10'."""
    d = d.astimezone(BD_TZ)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}, {d.strftime('%H:%M')}"


def brief_outdated(brief):
    """Briefs to write again: an older style, except version-2 briefs, which are rewritten only when they
    use relative day words (আজ, গতকাল, আগামীকাল) that may point to the wrong day."""
    v = brief.get("v")
    if v == BRIEF_VERSION:
        return False
    if v == 2:
        return bool(RELATIVE_DAY_RE.search(brief.get("headline", "") + " " + brief.get("summary", "")))
    return True
CAT_NAMES = dict(config.CATEGORIES)
BN_RANGE = ("ঀ", "৿")


# ---------------------------------------------------------------- helpers
def now_utc():
    return datetime.now(timezone.utc)


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


def parse_iso(s):
    return feeds.parse_date(s) if s else None


def short_id(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def has_bangla(s):
    return any(BN_RANGE[0] <= ch <= BN_RANGE[1] for ch in s or "")


def skip_url(url):
    low = url.lower()
    return any(p in low for p in config.SKIP_URL_PATTERNS)


def https(url, base=None):
    """Absolute https image URL, or "" if unusable. Relative paths are resolved against the article URL."""
    if not url:
        return ""
    url = html.unescape(url.strip())
    if base and not url.startswith(("http://", "https://", "//", "data:")):
        url = urllib.parse.urljoin(base, url)
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[7:]
    return url if url.startswith("https://") else ""


# ---------------------------------------------------------------- state
def empty_state():
    return {"version": STATE_VERSION, "articles": {}, "clusters": {}, "feeds": {}, "runs": 0}


def load_state(args):
    if args.state_in:
        if os.path.exists(args.state_in):
            with open(args.state_in, encoding="utf-8") as f:
                return json.load(f)
        return empty_state()
    url = os.environ.get("STATE_URL", "").strip()
    if not url:
        return empty_state()
    # 30 Dec 2026: on 29 Dec at 10 PM one bad download of this file made the run start from nothing, which lost the
    # 7-day search history, the AI counters and every source's record. Now it tries again, and if it still cannot
    # read the file it STOPS: the site keeps the last good news and the next run tries again.
    if START_FRESH:
        print("START_FRESH is on: starting with an empty state.")
        return empty_state()
    host = urllib.parse.urlsplit(url).netloc
    problem = ""
    for i, wait in enumerate(STATE_RETRY_WAITS):
        if wait:
            print(f"  ! saved state: {problem}; trying again in {wait}s")
            time.sleep(wait)
        net._host_fails.pop(host, None)  # our own site: never skip it like a news site that does not answer
        status, text = net.fetch(url if not i else f"{url}?try={i}-{int(time.time())}",
                                 timeout=60, max_bytes=STATE_MAX_BYTES, check_robots=False)
        if status == 200:
            try:
                st = json.loads(text)
                if st.get("version") == STATE_VERSION:
                    print(f"Saved state loaded ({len(text.encode('utf-8')) / 1e6:.1f} MB, "
                          f"{len(st.get('past', {}))} briefs in the search history)")
                    return st
                problem = "it has a different version number"
            except ValueError:
                problem = f"it arrived incomplete ({len(text)} characters)"
        else:
            problem = f"HTTP {status}"
    if status == 404 and net.fetch(url.rsplit("/", 1)[0] + "/news.json", check_robots=False)[0] == 404:
        print("No previous state found (first run).")  # nothing at all is published yet
        return empty_state()
    sys.exit(f"Could not load previous state from {url} ({problem}); stopping so good data is not replaced. "
             "The next run tries again.")


def prune(state, now):
    cutoff = now.timestamp() - config.WINDOW_HOURS * 3600
    arts = state["articles"]
    seen = state.setdefault("seen", {})
    for u, a in arts.items():
        seen.setdefault(u, a.get("first_seen") or iso(now))
    week = now.timestamp() - 7 * 86400
    for u in [u for u, t in seen.items() if (parse_iso(t) or now).timestamp() < week]:
        del seen[u]
    for u in [u for u, a in arts.items() if (parse_iso(a.get("published")) or now).timestamp() < cutoff]:
        del arts[u]
    for cid in list(state["clusters"]):
        c = state["clusters"][cid]
        c["articles"] = [u for u in c["articles"] if u in arts]
        if not c["articles"]:
            del state["clusters"][cid]


def coverage(state, c):
    return len({state["articles"][u]["source"] for u in c["articles"]})


# ---------------------------------------------------------------- 1. collect
def rough_time(a):
    """True when the outlet gave only a date, so the stored clock time is not the real publish time.
    (Articles saved before 31 Dec 2026 have no mark; theirs is exactly 12:00 AM Bangladesh time.)"""
    return bool(a.get("day_only")) or ("day_only" not in a and a["published"].endswith("T18:00:00Z"))


def timed(state, c):
    """The story's articles whose publish time can be trusted; all of them if none can.
    Until 31 Dec 2026 a site giving only a date counted as 12:00 AM, and one such article moved the whole story there:
    a Japan earthquake reported at 1:24 PM was shown as 12:00 AM, far down the list (66 of 302 big stories that day)."""
    arts, us = state["articles"], c["articles"]
    dated = [u for u in us if arts[u].get("dated", True)] or us
    return [u for u in dated if not rough_time(arts[u])] or dated


def story_key(url):
    """The part of a link up to its article number: /sports/290848/headline... and /sports/290848/ are one article."""
    m = re.match(r"https?://(?:www\.)?([^/]+(?:/[^/]+)*?/(?!20\d{6}/)\d{5,})(?:/|$)", url or "")
    return m.group(1) if m else url


def fix_times(items, src, state, info, now):
    """Make the times a site gives usable (31 Dec 2026):
    1. clock_fix_hours in sources.json: a site that writes Bangladesh time but labels it UTC looked 6 hours in the
       future, so its news waited 5 hours (ডেইলি বাংলাদেশ, নিউজবাংলা২৪); আমার সংবাদ does the opposite.
    2. The same article in two of the site's lists: take the list that has the clock time.
    3. Only a date: a new article appeared after our last good visit, so that visit's time is used, never 12:00 AM."""
    shift = timedelta(hours=src.get("clock_fix_hours", 0))
    exact = {}
    for it in items:
        if it["published"] and not it.get("day_only") and not it.get("from_home"):
            it["published"] += shift
            if not it.get("lastmod_only"):
                exact[story_key(it["url"])] = it["published"]
    last_ok = parse_iso(info.get("last_ok"))
    for it in items:
        if not it.get("day_only"):
            continue
        t = exact.get(story_key(it["url"]))
        if t and t <= now + timedelta(minutes=10):
            it["published"], it["day_only"], it["lastmod_only"] = t, False, False
            continue
        end = it["published"] + timedelta(hours=24) - timedelta(seconds=1)
        if last_ok and it["published"] < last_ok <= end and it["url"] not in state["articles"]:
            it["published"] = min(last_ok, now)
    late = sum(1 for it in items if it["published"] and it["published"] > now + timedelta(hours=1))
    if late >= 3:
        print(f"  ! {src['id']}: {late} articles have a time in the future; its clock label looks wrong "
              "(see clock_fix_hours in sources.json)")


QUICK_RETRY_HOURS = 1.2  # a site that worked recently gets quick tries while it has been quiet for less than this
REFUSED_RE = re.compile(r"HTTP (?:401|403|429)\b")


def next_try(info, now):
    """When to look at a silent site again. GitHub gives every run another machine, and on some of them এটিএন নিউজ,
    যায়যায়দিন and আজকের খবর answer without news (3 times on 30-31 Dec 2026), while the next run usually works. So a site
    that worked in the last 3 days gets 3 quick tries, one per run, then every 2 hours as before. A site that openly
    refuses us (HTTP 401, 403, 429) gets no quick tries. To undo: set QUICK_RETRY_HOURS to 0."""
    down_h = (now - parse_iso(info["down_since"])).total_seconds() / 3600
    last_ok = parse_iso(info.get("last_ok"))
    if last_ok and (now - last_ok).total_seconds() < 72 * 3600:
        refused = any(REFUSED_RE.search(n) for n in info.get("notes", []))
        return now + timedelta(hours=0.5 if down_h < QUICK_RETRY_HOURS and not refused else 2)
    # never worked, or not for 3 days: after 6 h on the first day, then daily, then every 3 days
    return now + timedelta(hours=6 if down_h < 24 else 24 if down_h < 72 else 72)


ENGLISH_FIRST_HOURS = 4  # how far back a newly added English newspaper is read the first time


def collect(sources, state, now, report):
    first_run = not state["articles"]
    window = config.FIRST_RUN_HOURS if first_run else config.WINDOW_HOURS
    cutoff = now.timestamp() - window * 3600

    looked_again, took, reads = set(), {}, {}  # for the "slowest sites" lines in the log

    def work(src):
        info = dict(state["feeds"].get(src["id"], {}))
        nxt = parse_iso(info.get("next_check"))
        # 5 minutes early is fine: a run that started seconds before the planned time used to skip the site
        if nxt and now < nxt - timedelta(minutes=5):
            return src, info, [], ["(paused)"]  # not answering lately: checked again at next_check
        urls = src.get("feeds") or info.get("urls") or []
        checked = parse_iso(info.get("checked_at"))
        age = (now - checked).total_seconds() if checked else 10 ** 9
        # look again daily; sites with nothing found are retried every 6 hours, failing feeds after 3 empty runs
        # Searching a site for its news lists again costs 13-30 visits (1-2 minutes on slow sites), so a site whose
        # lists work is searched again only once a week (was daily until 14 Dec 2026: up to 4 sites in one run).
        # Lists that stop giving news are still searched again after 3 empty runs; sites with none every 6 hours.
        stale = (age > 7 * 86400 or (not urls and age > 6 * 3600)
                 or (urls and info.get("empty_runs", 0) >= 3
                      # not during the quick tries: a full search costs the silent site 13-30 visits
                      and (now - (parse_iso(info.get("down_since")) or now)).total_seconds() >= 6 * 3600))
        notes = []
        if not src.get("feeds") and stale:
            urls, notes = feeds.discover(src)
            looked_again.add(src["id"])
            if not urls and info.get("good_urls"):
                # the site turned us away this time (often only its homepage or robots.txt): keep trying the
                # feeds that worked before instead of forgetting them
                urls = list(info["good_urls"])
                notes = notes + ["using the feeds that worked before"]
            keepers = {k: info[k] for k in ("good_urls", "last_ok", "down_since", "joined") if k in info}
            info = {"urls": urls, "checked_at": iso(now), "empty_runs": 0, **keepers}
        if src.get("feeds"):
            info["urls"] = list(src["feeds"])
        items = []
        for u in urls:
            items += feeds.read_feed(u)
        for it in items:
            it["link"] = it["url"]  # as the site writes it: shown and shared in the app (readable Bangla stays Bangla)
            it["url"] = net.canon_url(it["url"])  # one spelling per link: the same article is never "new" twice
        fix_times(items, src, state, info, now)
        # keep recent, unique, newsy items
        home_path = urllib.parse.urlsplit(src["homepage"]).path.rstrip("/")
        english = src.get("lang") == "en"  # an English newspaper: its briefs are written in Bangla by the AI
        since = cutoff
        if english:
            # A new English newspaper starts with its last hours only: the day's older news is already in the app
            # from Bangla outlets, and would come in twice.
            if items:
                info.setdefault("joined", iso(now))
            since = max(cutoff, parse_iso(info.get("joined") or iso(now)).timestamp() - ENGLISH_FIRST_HOURS * 3600)
        seen, keep = set(), []
        for it in items:
            if it["url"] in seen or skip_url(it["url"]):
                continue
            if home_path and not urllib.parse.urlsplit(it["url"]).path.startswith(home_path):
                continue  # e.g. only /bengali on bbc.com
            if it["title"] and not has_bangla(it["title"]) and not english:
                continue  # English editions of Bangla portals
            if ((it["published"] is None or it.get("lastmod_only") or it.get("day_only"))
                    and it["url"] in state.get("seen", {})
                    and it["url"] not in state["articles"]):
                # Undated homepage link, or sitemap link with only a "last changed" time, already handled earlier:
                # its page showed an old date (or it already left the app after 36 h). Not read again every run.
                # (Before 13 Dec 2026 such links were re-read each run: বৈশাখী টিভি 15 visits for 0 new.)
                continue
            seen.add(it["url"])
            pub = it["published"] or now
            if pub.timestamp() < since or pub.timestamp() > now.timestamp() + 3600:
                continue
            it["dated"] = it["published"] is not None and not it.get("lastmod_only")
            it["published"] = pub
            keep.append(it)
        keep.sort(key=lambda i: i["published"], reverse=True)
        keep = keep[:config.MAX_ITEMS_PER_SOURCE]
        # the site works if it gave anything; a homepage with only already-seen or old links still counts as working
        answered = bool(keep) or any(it.get("from_home") for it in items)
        st = reads[src["id"]] = {}
        keep = check_dates(keep, state, now, cutoff, stats=st, local_dates=src.get("dates_are_local", False))
        # fill missing titles from the page (some sitemaps have no headline)
        missing = [i for i in keep if not i["title"] and i["url"] not in state["articles"]][:25]
        if missing:
            st["headline reads"] = len(missing)
        for it in missing:
            ex = extract.extract(net.get(it["url"]))
            it["title"], it["image"] = drop_site_name(ex["title"], src), it["image"] or ex["image"]
        # no headline found, or an English one (headlines read from the page were not checked before 30 Dec 2026)
        keep = [i for i in keep if has_bangla(i["title"] or "") or (english and i["title"]) or i["url"] in state["articles"]]
        info["empty_runs"] = 0 if answered else info.get("empty_runs", 0) + 1
        if answered:
            # working: back to every run
            info["last_ok"] = iso(now)
            info["good_urls"] = list(urls)
            for k in ("down_since", "next_check"):
                info.pop(k, None)
        else:
            info.setdefault("down_since", iso(now))  # not working; next_try below decides when to look again
        if notes:
            info["notes"] = notes
        elif not keep and urls:
            probe = [u[len(feeds.HOMEPAGE):] if u.startswith(feeds.HOMEPAGE) else u for u in urls[:2]]
            st = [net.fetch(u)[0] for u in probe]
            info["notes"] = [f"feed gave no recent news: {u} " + ("blocked by robots.txt" if s == -1 else f"HTTP {s}")
                             for u, s in zip(urls, st)]
        elif keep:
            info.pop("notes", None)
        if not answered:
            info["next_check"] = iso(next_try(info, now))
        return src, info, keep, notes

    def safe_work(src):
        # one website misbehaving in an unexpected way must never stop the whole run
        t0 = time.monotonic()
        try:
            return work(src)
        except Exception as e:  # noqa: BLE001
            print(f"  ! {src['id']}: unexpected problem ({type(e).__name__}: {str(e)[:120]}); skipped this run")
            return src, dict(state["feeds"].get(src["id"], {})), [], []
        finally:
            took[src["id"]] = time.monotonic() - t0

    new_urls = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for src, info, items, notes in pool.map(safe_work, sources):
            state["feeds"][src["id"]] = info
            added = 0
            for it in items:
                a = state["articles"].get(it["url"])
                if a is None:
                    state["articles"][it["url"]] = {
                        "source": src["id"], "title": it["title"], "published": iso(it["published"]),
                        "first_seen": iso(now), "image": https(it["image"], it["url"]), "image_caption": it["image_caption"],
                        "section": feeds.section_from_url(it["url"]), "cluster": None, "dated": it["dated"],
                        "link": it.get("link") if it.get("link") != it["url"] else None,
                        "date_checked": it.get("date_checked", False),
                        "day_only": bool(it.get("day_only")),
                    }
                    new_urls.append(it["url"])
                    added += 1
                elif not a.get("image") and it["image"]:
                    a["image"] = https(it["image"], it["url"])
            report["sources"][src["id"]] = {"feeds": info.get("urls", []), "items": len(items), "new": added,
                                            "discovery": info.get("notes", [])}
            if notes == ["(paused)"]:
                print(f"  {src['id']:<14} not answering lately; next check {info.get('next_check', '')[11:16]} UTC")
            else:
                print(f"  {src['id']:<14} feeds={len(info.get('urls', []))} items={len(items):>3} new={added:>3}")
    slow_sites_report(sources, state, took, looked_again, reads)
    return new_urls


def slow_sites_report(sources, state, took, looked_again, reads=None, n=6, min_s=20):
    """Log lines showing which sites made collecting slow, and why: how many visits, how long we paused between
    them (the site's Crawl-delay), and whether its news lists were looked for again (done once a day)."""
    rows = []
    for src in sources:
        s = took.get(src["id"], 0)
        if s < min_s:
            continue
        urls = state["feeds"].get(src["id"], {}).get("urls", [])
        hosts = {urllib.parse.urlsplit(u.split(":", 1)[1] if u.startswith(feeds.HOMEPAGE) else u).netloc
                 for u in [src["homepage"], *urls]}
        hosts.discard("")
        visits = sum(net._visits.get(h, 0) for h in hosts)
        waited = sum(net._waited.get(h, 0) for h in hosts)
        fails = sum(net._host_fails.get(h, 0) for h in hosts)
        why = [f"{visits} visits"] + [f"{k}: {v}" for k, v in (reads or {}).get(src["id"], {}).items()]
        why.append(f"{waited:.0f}s pausing between visits, {max(0, s - waited):.0f}s waiting for the site to answer")
        if fails:
            why.append(f"{fails} network errors")
        if src["id"] in looked_again:
            why.append("looked for its news lists again")
        rows.append((s, src["id"], why))
    rows.sort(reverse=True)
    if rows:
        print(f"  slowest sites (of {len(took)}; 8 are read at a time):")
        for s, sid, why in rows[:n]:
            print(f"    {sid:<14} {s:>4.0f}s  ({', '.join(why)})")


SITE_TAIL_RE = re.compile(r"^(.*\S)\s+([|\-–—])\s+([^|]+)$")


def drop_site_name(title, src):
    """Headlines read from a page's own <title> often end with the site's name: "… | খবরের কাগজ". That tail is not
    part of the headline: it showed in the app's source list and went into story grouping and the AI's input
    (found 14 Dec 2026). Removed when the tail is the site's name or address, or a short tail after "|"."""
    m = SITE_TAIL_RE.match(title or "")
    if not m:
        return title
    head, sep, tail = m.group(1), m.group(2), m.group(3).strip()
    host = urllib.parse.urlsplit(src.get("homepage", "")).netloc.lower().removeprefix("www.")
    is_site = tail == src.get("name") or (host and host.split(".")[0] in tail.lower().replace(" ", ""))
    if is_site or (sep == "|" and len(tail.split()) <= 3):
        return head
    return title


def clean_stored_titles(state, sources_by_id):
    """Headlines stored before drop_site_name existed lose the site's name too (quick; nothing to do afterwards)."""
    n = 0
    for a in state["articles"].values():
        t = drop_site_name(a.get("title", ""), sources_by_id.get(a.get("source"), {}))
        if t != a.get("title"):
            a["title"], n = t, n + 1
    if n:
        print(f"  {n} stored headlines: site name at the end removed")


def check_dates(items, state, now, cutoff, limit=30, stats=None, local_dates=False):
    """News with no date of its own must prove it is new before it is used.
    - Links read from a homepage (sites with no feed) carry no date at all, and such pages often keep weeks-old
      stories on show. Their own page is read for the publish date: kept only if it is recent; dropped if the date
      is old or cannot be found.
    - Sitemap entries that only give a "last changed" time (an old article edited today looks new), and feed items
      with no date, are checked the same way; if their page shows no date they are kept as before.
    At most `limit` pages per source per run; homepage links beyond that wait for the next run.
    local_dates: the site labels Bangladesh time as UTC ("22:07+00:00" for 10:07 PM, Khola Kagoj, 18 Dec 2026),
    which made every fresh story look 6 hours in the future, so it was dropped. Such times are read as Bangladesh time."""
    seen = state.setdefault("seen", {})
    if items and net.is_slow(items[0]["url"]):
        # the site asks for a long pause between visits: the rest wait for later runs (a few more when only an earlier
        # run was asked for the pause: we still keep the pause, but the site's news should not fall far behind)
        limit = min(limit, 3 if net.asked_now(urllib.parse.urlsplit(items[0]["url"]).netloc) >= 5 else 6)
    out, checked = [], 0
    for it in items:
        if it["dated"] or it["url"] in state["articles"]:
            out.append(it)
            continue
        from_home = bool(it.get("from_home"))
        if checked >= limit:
            if not from_home:
                out.append(it)
            continue
        checked += 1
        if stats is not None:
            stats["date checks"] = stats.get("date checks", 0) + 1
        status, page = net.fetch(it["url"])
        ex = extract.extract(page)
        d = feeds.parse_date(ex.get("published"))
        if d and local_dates and re.search(r"(Z|[+-]00:?00)$", (ex.get("published") or "").strip()):
            d -= timedelta(hours=6)
        if d and cutoff <= d.timestamp() <= now.timestamp() + 3600:
            it["published"], it["dated"], it["day_only"] = d, True, False
            if not it.get("image") and ex.get("image"):
                it["image"] = ex["image"]
            out.append(it)
        elif d or from_home:
            seen[it["url"]] = iso(now)  # old (or homepage link with no date): not news, and not looked at again
        else:
            it["date_checked"] = True  # sitemap entry whose page shows no date: kept as before
            out.append(it)
    return out


def recheck_undated(state, now, limit=None):
    """Stories already collected without a date (before dates were checked): read their pages once; drop the ones
    that turn out to be old, and homepage links whose page shows no date at all.
    Only articles of stories on show in the app (they have a brief): the rest are checked before a brief is written
    for them, and leave the data after 36 hours anyway."""
    limit = limit or config.DATE_RECHECK_PER_RUN
    arts, clusters = state["articles"], state["clusters"]
    todo = [u for u, a in arts.items() if not a.get("dated", True) and not a.get("date_checked")
            and clusters.get(a.get("cluster"), {}).get("brief")]
    left = max(0, len(todo) - limit)
    todo = todo[:limit]
    if not todo:
        return
    cutoff = now.timestamp() - config.WINDOW_HOURS * 3600
    homepage_only = {sid for sid, info in state["feeds"].items()
                     if info.get("urls") and all(u.startswith(feeds.HOMEPAGE) for u in info["urls"])}
    dropped = 0
    for u, ex in fetch_pages(todo).items():
        a = arts[u]
        a["date_checked"] = True
        d = feeds.parse_date(ex.get("published"))
        if d and d.timestamp() <= now.timestamp() + 3600:
            a["published"], a["dated"] = iso(d), True
        old = d is not None and d.timestamp() < cutoff
        if old or (d is None and a["source"] in homepage_only):
            c = state["clusters"].get(a.get("cluster"))
            if c and u in c["articles"]:
                c["articles"].remove(u)
                if not c["articles"]:
                    del state["clusters"][a["cluster"]]
            del arts[u]
            state.setdefault("seen", {})[u] = iso(now)
            dropped += 1
    print(f"  checked the dates of {len(todo)} undated stories, removed {dropped} old ones"
          + (f"; {left} more to check in the next runs" if left else ""))


# ---------------------------------------------------------------- 2. group
# Earthquakes (31 Dec 2026): headlines about two different quakes look almost the same, so a new quake joined the
# older one's story and never got its own brief. In a test on real data, 2 of 5 headlines of the 24 Dec Dhaka quake
# would have joined the Japan quake's story. To undo: make same_quake() always return True.
QUAKE_RE = re.compile(r"ভূমিকম্প|ভুমিকম্প|ভূকম্প|ভুকম্প|আফটারশক|\b(?:earthquakes?|quakes?|tremors?|aftershocks?)\b", re.I)
QUAKE_HOME_RE = re.compile("ঢাকা|রাজধানী|বাংলাদেশ|সারাদেশ|সারা দেশ|(?<![\u0980-\u09FF])দেশ(?![\u0980-\u09FF])|"
                           "(?<![\u0980-\u09FF])দেশের|দেশজুড়ে|সিলেট|চট্টগ্রাম|রংপুর|রাজশাহী|ময়মনসিংহ|ময়মনসিংহ|খুলনা|"
                           "বরিশাল|নরসিংদী|নেত্রকোনা|সুনামগঞ্জ|কক্সবাজার|গাজীপুর|টাঙ্গাইল|বান্দরবান|"
                           "(?i:\\b(?:Dhaka|Bangladesh|Sylhet|Chattogram|Chittagong|Rangpur|Rajshahi|Mymensingh|Khulna|"
                           "Barishal|Narsingdi|Netrokona|Netrakona|Sunamganj|Cox's Bazar|Gazipur|Tangail|Bandarban)\\b)")
QUAKE_HOURS = 3  # a quake felt in Bangladesh joins only a story that began at most this many hours earlier (a quake
                 # abroad is reported by our outlets over many hours, so it has no such limit)


def same_quake(state, c, title, t):
    """May this headline join this story? Always yes unless it is about an earthquake."""
    if not QUAKE_RE.search(title):
        return True
    heads = [state["articles"][u]["title"] for u in c["articles"]]
    quakes = [h for h in heads if QUAKE_RE.search(h)]
    if len(quakes) * 2 < len(heads):
        return False  # a story about something else
    at_home = sum(1 for h in quakes if QUAKE_HOME_RE.search(h)) * 2 > len(quakes)
    if bool(QUAKE_HOME_RE.search(title)) != at_home:
        return False
    first = min(parse_iso(state["articles"][u]["published"]).timestamp() for u in timed(state, c))
    return not at_home or abs(t - first) <= QUAKE_HOURS * 3600


def quake_note(state, c):
    """For the AI editor: when an earthquake story was first reported, so it can tell two quakes apart."""
    if not any(QUAKE_RE.search(state["articles"][u]["title"]) for u in c["articles"]):
        return ""
    return " [first reported " + bd_time(min(parse_iso(state["articles"][u]["published"]) for u in timed(state, c))) + "]"


def group(state, new_urls):
    arts, clusters = state["articles"], state["clusters"]
    idx = textsim.Index([a["title"] for a in arts.values()])
    cents = {}

    def centre(c):
        """What a story is about, for comparing headlines. A story known only from English newspapers also gets its
        Bangla brief's headline, so a Bangla outlet's later report finds it (the two scripts share no letters)."""
        cen = {}
        for u in c["articles"]:
            textsim.add_into(cen, idx.vec(arts[u]["title"]))
        if c.get("brief") and not any(has_bangla(arts[u]["title"]) for u in c["articles"]):
            textsim.add_into(cen, idx.vec(c["brief"]["headline"]))
        return textsim.normalized(cen)

    for cid, c in clusters.items():
        cents[cid] = centre(c)

    def latest(c):
        return max(parse_iso(arts[u]["published"]).timestamp() for u in c["articles"])

    made = joined = 0
    for u in sorted(new_urls, key=lambda u: arts[u]["published"]):
        a = arts[u]
        v = idx.vec(a["title"])
        t = parse_iso(a["published"]).timestamp()
        best, best_s = None, 0.0
        for cid, cen in cents.items():
            s = textsim.cosine(v, cen)
            if (s > best_s and abs(latest(clusters[cid]) - t) < 30 * 3600
                    and (s < config.CLUSTER_THRESHOLD or same_quake(state, clusters[cid], a["title"], t))):
                best, best_s = cid, s
        if best is not None and best_s >= config.CLUSTER_THRESHOLD:
            clusters[best]["articles"].append(u)
            cents[best] = centre(clusters[best])
            a["cluster"] = best
            joined += 1
        else:
            cid = short_id(u)
            clusters[cid] = {"articles": [u], "importance": None, "category": None, "scored_coverage": 0}
            cents[cid] = v
            a["cluster"] = cid
            made += 1
    print(f"  {made} new stories, {joined} articles joined existing stories")


def titles_of(state, c, n=2):
    out = []
    for u in c["articles"]:
        t = state["articles"][u]["title"].strip()
        if t and t not in out:
            out.append(t)
        if len(out) >= n:
            break
    return out


def same_links(state):
    """Rewrites every stored link in its one standard spelling (see net.canon_url) and joins duplicates that
    were stored under two spellings. Quick, and does nothing once everything is already in standard spelling."""
    arts, clusters = state["articles"], state["clusters"]
    renamed = {}
    for u in list(arts):
        cu = net.canon_url(u)
        if cu != u:
            renamed[u] = cu
    if not renamed:
        return
    merged = 0
    for old, new in renamed.items():
        a = arts.pop(old)
        a.setdefault("link", old)  # keep showing the link the way the site wrote it
        if new in arts:  # the same article stored twice: keep the earlier copy
            merged += 1
            keep = arts[new] if arts[new]["published"] <= a["published"] else a
            other = a if keep is arts[new] else arts[new]
            arts[new] = keep
        else:
            arts[new] = a
        for c in clusters.values():
            c["articles"] = [renamed.get(x, x) for x in c["articles"]]
            if c.get("agreed_photo") in renamed:
                c["agreed_photo"] = renamed[c["agreed_photo"]]
    for cid, c in clusters.items():  # each link once, and only in the story it belongs to
        c["articles"] = list(dict.fromkeys(x for x in c["articles"] if x in arts and arts[x].get("cluster") == cid))
    for cid in [cid for cid, c in clusters.items() if not c["articles"]]:
        del clusters[cid]
    seen = state.get("seen", {})
    for u in list(seen):
        cu = net.canon_url(u)
        if cu != u:
            seen[cu] = min(seen.pop(u), seen.get(cu, "9999"))
    print(f"  links in standard spelling: {len(renamed)} rewritten, {merged} duplicates joined")


def main_section(state, c):
    secs = Counter(state["articles"][u]["section"] for u in c["articles"] if state["articles"][u]["section"])
    return secs.most_common(1)[0][0] if secs else ""


# ---------------------------------------------------------------- 3. AI editor
EDITOR_SYSTEM = """EDITOR
You are the news editor of a Bangla news-brief app for general readers in Bangladesh.
You receive NEW ITEMS: headline clusters collected from many Bangladeshi news portals in the last day,
and EXISTING STORIES already in the app. For every NEW item return:
- category: one of {cats}
- importance (1-10) for a general Bangladeshi reader:
  9-10 major national or world events affecting many people (major disasters, nationwide decisions, elections, wars);
  7-8 significant government or court decisions, big accidents with deaths, prices/economy changes people feel, national-team results;
  5-6 notable news; 3-4 local or minor news;
  1-2 NOT news for this app: opinion or columns, horoscope, recipes, lifestyle tips, quizzes, rumours or gossip
  about private lives, sponsored content, photo galleries, "today in history", job circulars, prayer times.
  Judge entertainment, sports, technology, education and health news fairly within their own field: a film or
  drama release, a music or award event, a notable artist's news, a big league or tournament result, a new phone
  or app launch, exam results or admission news are real news (usually 4-7), not gossip.
  "outlets" = how many different portals covered it. More outlets usually means more important.
- same_as: the id (Nxx or Exx) of another item about the SAME specific event (same accident, same match,
  same announcement), otherwise "". Same topic is not enough; it must be the same event. Two earthquakes in
  different places, or felt at different times, are different events; a later report on one earthquake is not.
  Some NEW items have English headlines. Look for the same event among the Bangla headlines too (names, places and
  numbers are the best clue) and give its id; the language makes no difference.
Return one object per NEW item."""


def gemini_out(ai):
    """Gemini cannot help any more this run: every model down / used up, or too many failed tries."""
    return ai.exhausted or getattr(ai, "errors", 0) >= getattr(ai, "max_errors", 10 ** 9)


def pick_ai(ai, backup):
    """Gemini first; then Gemma, then Groq (fast), then the slow backups (OVHcloud, Z.ai) and OpenRouter, each
    only when the one before is out for this run. Slow backups are only started early in a run. None = stop."""
    limit = getattr(ai, "deadline", None)
    if limit and time.time() > limit:
        if not getattr(ai, "late_said", False):
            ai.late_said = True
            print(f"  ! this run has spent {config.AI_TIME_LIMIT_MIN} minutes on AI work; "
                  "the remaining stories wait for the next run")
        return None
    if not gemini_out(ai):
        return ai if ai.available else None
    helpers = list(getattr(ai, "helpers", []))
    order = ([h for h in helpers if not getattr(h, "after_groq", False)] + [backup]
             + [h for h in helpers if getattr(h, "after_groq", False)])
    late = time.time() > limit - (config.AI_TIME_LIMIT_MIN - config.SLOW_BACKUP_START_MIN) * 60 if limit else False
    for helper in order:
        if helper is None or not helper.available:
            continue
        if late and getattr(helper, "slow", False):
            if not getattr(helper, "late_said", False):
                helper.late_said = True
                print(f"  ! {helper.label} is slow (over a minute per answer); not started this late in the run")
            continue
        return helper
    return None


def role(ai, backup, client):
    """How each AI is used: its name in the log, its tag on briefs, and how much work it gets per request."""
    if getattr(client, "role", None):
        return client.role  # the free backups describe themselves (llm.py)
    if client is backup and backup is not None:
        return dict(name="emergency backup (Groq)", tag="backup", ed_batch=config.GROQ_EDITOR_BATCH,
                    ed_calls=config.GROQ_EDITOR_CALLS, batch=config.GROQ_SUMMARY_BATCH,
                    chars=config.GROQ_EXCERPT_CHARS, outlets=2, all_existing=False)
    return dict(name="Gemini", tag="gemini", ed_batch=config.EDITOR_BATCH, ed_calls=None,
                batch=config.SUMMARY_BATCH, chars=config.EXCERPT_CHARS, outlets=None, all_existing=True)


BACKUP_TAGS = ("backup", "gemma", "mistral", "ovh", "zai", "openrouter")  # briefs from these are rewritten by Gemini later if important


def handed_over(ai, backup, client):
    """The client just failed and another one can take the same work."""
    nxt = pick_ai(ai, backup)
    return nxt is not None and nxt is not client


ENGLISH_EXISTING = 900  # stories in the app shown to the editor next to English headlines (300 for Bangla ones)


def run_editor(state, ai, backup=None):
    clusters = state["clusters"]
    todo = [cid for cid, c in clusters.items()
            if c.get("importance") is None or coverage(state, c) >= c.get("scored_coverage", 0) + 2]
    todo.sort(key=lambda cid: (max(state["articles"][u]["published"] for u in clusters[cid]["articles"]),
                               coverage(state, clusters[cid])),
              reverse=True)  # newest headlines first
    todo = todo[:config.MAX_EDITOR_ITEMS_PER_RUN]
    if not todo:
        return
    existing = [cid for cid, c in clusters.items() if c.get("brief")]
    existing.sort(key=lambda cid: clusters[cid].get("summarized_at", ""), reverse=True)
    # An English headline cannot be matched with Bangla ones by its letters, only by the editor. So English stories go
    # last, in a request of their own that shows the editor more of the stories already in the app.
    def is_english(cid):
        return not any(has_bangla(state["articles"][u]["title"]) for u in clusters[cid]["articles"])
    english = [cid for cid in todo if is_english(cid)]
    todo = [cid for cid in todo if cid not in set(english)] + english
    first_english = len(todo) - len(english)
    emap = {f"E{i}": cid for i, cid in enumerate(existing[:ENGLISH_EXISTING if english else 300], 1)}
    elines = [f"{eid} | {clusters[cid]['brief']['headline']}{quake_note(state, clusters[cid])}" for eid, cid in emap.items()]
    # this run's new Bangla stories have no brief yet: the English request gets their outlets' headlines too
    fresh = {f"E{len(emap) + i}": cid for i, cid in enumerate(todo[:first_english] if english else [], 1)
             if not clusters[cid].get("brief")}
    flines = [f"{eid} | {' / '.join(titles_of(state, clusters[cid], 1))}{quake_note(state, clusters[cid])}" for eid, cid in fresh.items()]
    emap.update(fresh)

    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "id": {"type": "STRING"},
        "category": {"type": "STRING", "enum": config.CATEGORY_IDS},
        "importance": {"type": "INTEGER"},
        "same_as": {"type": "STRING"},
    }, "required": ["id", "category", "importance", "same_as"]}}
    system = EDITOR_SYSTEM.format(cats=", ".join(config.CATEGORY_IDS))

    merges, scored = [], 0
    editor_cap = max(2, int(ai.max_calls * 0.4))  # keep most of the run's AI answers for writing briefs
    pos, announced = 0, False
    while pos < len(todo):
        client = pick_ai(ai, backup)
        if client is None:
            print("  (AI call limit for this run reached; remaining stories wait for the next run)")
            break
        if client is ai and getattr(ai, "ok_calls", 0) >= editor_cap:
            print("  (editor's share of this run's AI calls used; remaining headlines are judged next run)")
            break
        r_ = role(ai, backup, client)
        if r_["ed_calls"] is not None and client.ok_calls >= r_["ed_calls"]:
            break
        if client is not ai and announced is not client:
            print(f"  Gemini is out; {r_['name']} judges the newest headlines")
            announced = client
        size = r_["ed_batch"]
        if pos < first_english < pos + size:
            size = first_english - pos  # the Bangla headlines end here; the English ones get their own request
        batch, pos = todo[pos:pos + size], pos + size
        for_english = pos > first_english
        ex = (flines if for_english else []) + (elines if for_english else elines[:300])
        if not r_["all_existing"]:
            ex = ex[:60]  # small backups get a shorter list (per-minute token limit)
        nmap = {f"N{i}": cid for i, cid in enumerate(batch, 1)}
        nlines = [f"{nid} | outlets:{coverage(state, clusters[cid])} | section:{main_section(state, clusters[cid])} | "
                  + " / ".join(titles_of(state, clusters[cid])) + quake_note(state, clusters[cid])
                  for nid, cid in nmap.items()]
        prompt = ("EXISTING STORIES:\n" + ("\n".join(ex) or "(none)")
                  + "\n\nNEW ITEMS:\n" + "\n".join(nlines))
        result = client.json(system, prompt, schema, temperature=0.1)
        if result is None and handed_over(ai, backup, client):
            pos -= size  # this AI just went out: hand these same headlines to the next one
            continue
        result = result or []
        for r in result if isinstance(result, list) else []:
            cid = nmap.get(str(r.get("id", "")).strip())
            if not cid or cid not in clusters:
                continue
            c = clusters[cid]
            cat = r.get("category")
            c["category"] = cat if cat in CAT_NAMES else "others"
            try:
                c["importance"] = max(1, min(10, int(r.get("importance", 1))))
            except (TypeError, ValueError):
                c["importance"] = 1
            c["scored_coverage"] = coverage(state, c)
            scored += 1
            same = str(r.get("same_as") or "").strip()
            target = nmap.get(same) or emap.get(same)
            if target and target != cid:
                merges.append((cid, target))
    merged = apply_merges(state, merges)
    print(f"  editor scored {scored} stories, merged {merged} duplicates")


def apply_merges(state, merges):
    clusters, parent = state["clusters"], {}

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    for a, b in merges:
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        # keep the one that already has a brief, else the bigger one
        ca, cb = clusters.get(ra), clusters.get(rb)
        if ca is None or cb is None:
            continue
        keep_b = bool(cb.get("brief")) or (not ca.get("brief") and len(cb["articles"]) >= len(ca["articles"]))
        src, dst = (ra, rb) if keep_b else (rb, ra)
        parent[src] = dst
    n = 0
    for src in list(parent):
        dst = find(src)
        if src == dst or src not in state["clusters"] or dst not in state["clusters"]:
            continue
        s, d = state["clusters"][src], state["clusters"][dst]
        for u in s["articles"]:
            if u not in d["articles"]:
                d["articles"].append(u)
                state["articles"][u]["cluster"] = dst
        d["importance"] = max(d.get("importance") or 0, s.get("importance") or 0) or None
        d["category"] = d.get("category") or s.get("category")
        d["scored_coverage"] = coverage(state, d)
        del state["clusters"][src]
        n += 1
    return n


# ---------------------------------------------------------------- 4. AI briefs
BRIEF_SYSTEM = """You write short news briefs in standard Bangla (প্রমিত বাংলা) for a Bangladeshi news app.
Each STORY has excerpts from one to three news portals reporting the same event. For each story return:
- headline: a clear, neutral Bangla headline of at most 12 words, in your own words.
- summary: 3 to 6 sentences, about 60 to 100 words in total (never more than 100), in your own words. Say what happened, who, where, when,
  and the key number or consequence. Use ONLY facts stated in the excerpts; never add facts. If the portals give
  different figures, mention that or attribute the figure to its source. Neutral tone: no opinion, no clickbait,
  no emojis, no exclamation marks. Do not copy sentences from the excerpts. End sentences with "।".
  If the excerpts are thin, write fewer sentences rather than guessing.
- Main point: the headline and the first sentence must tell the SAME main news as the outlets' own headlines. Do not
  replace it with a side detail from further down an article (figures, background); side details may follow in
  later sentences. A statement by a minister, official, politician or anyone else is news: report it as said by
  them, in neutral words (e.g. "অর্থমন্ত্রী বলেছেন, ..."). Reporting who said what is not giving an opinion.
- Dates: today is {today} (Bangladesh time). Each outlet shows when it was published; words like আজ, গতকাল,
  আগামীকাল or "this morning" in an excerpt count from that outlet's publish date, not from today. Readers see the
  brief for a day or more, so never write আজ, গতকাল, আগামীকাল, পরশু or similar in the headline or summary: name the
  weekday and date instead, e.g. "বৃহস্পতিবার (১০ ডিসেম্বর)". If an excerpt's weekday and date disagree, trust the date.
- Numbers: copy every number, amount, price and figure exactly as the excerpt writes it, in digits (e.g.
  "২ লাখ ৬ হাজার ৮০৩ টাকা"). Never write a number in words, and never round, add up or convert numbers.
- English excerpts: some portals write in English. The brief is always in Bangla: translate the meaning in natural
  newspaper Bangla, not word by word. Write names of people, places, parties and offices the way Bangla newspapers do.
  Numbers written in English words become digits ("fourteen" → ১৪). crore = কোটি, lakh = লাখ, thousand = হাজার;
  keep million and billion as মিলিয়ন and বিলিয়ন ("2.5 billion" → ২.৫ বিলিয়ন); "15 and a half years" → সাড়ে ১৫ বছর.
  Leave no English word in Latin letters: write names in Bangla letters (Kutubpur Union → কুতুবপুর ইউনিয়ন) and give
  offices and commissions their Bangla name. Dates: the publish date is NOT the date of the event. Use the date or
  weekday the text gives for the event ("December 28", "on Friday"); if it gives none, write no date. In an interview
  or a feature the events told are usually older: say so ("এক সাক্ষাৎকারে ... বলেছেন"), never as if they happened now.
- category: one of {cats}
- skip: true only if this is not real news (advertisement, opinion column, horoscope, quiz, photo gallery), or if
  the excerpts give no actual news at all (only a headline, a section or topic page, a list of links). Never write
  about the excerpt itself ("no details were reported") and never tell readers to visit a website; skip instead.
Write everything in Bangla script (names of foreign people and places may stay as commonly written in Bangla news)."""


BN_DAYS = ["সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রোববার"]
EN_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
BN_MONTHS = ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর"]
EN_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
TO_BN, TO_EN = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"), str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_Y = "(?:\u09df|\u09af\u09bc)"  # the letter য় is stored in two ways
_MONTHS_RE = "|".join(re.sub("\u09df|\u09af\u09bc", lambda m: _Y, m) for m in BN_MONTHS)
# not before a letter: "মে" is also the start of other words
DATE_RE = re.compile(r"([০-৯]{1,2})(\s*)(" + _MONTHS_RE + r")(?![\u0980-\u09E5])(?:(\s*,?\s*)([০-৯]{4}))?")
DAY_DATE_RE = re.compile(r"(রবিবার|" + "|".join(BN_DAYS) + r")(\s*[,(]*\s*)" + DATE_RE.pattern)


def month_number(name):
    name = name.replace("\u09af\u09bc", "\u09df")
    return next(i for i, m in enumerate(BN_MONTHS, 1) if m.replace("\u09af\u09bc", "\u09df") == name)


def near_date(day, month, now):
    """That day and month in the year that puts it nearest to today (31 December is last year on 1 January)."""
    today, best = (now + timedelta(hours=6)).date(), None
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            d = today.replace(year=y, month=month, day=day)
        except ValueError:
            continue
        if best is None or abs((d - today).days) < abs((best - today).days):
            best = d
    return best


def fix_dates(text, source_text, now):
    """Repair a weekday and date that cannot belong together. On 1 Jan 2027, 62 of 2,222 such dates in the app were
    wrong, e.g. "বৃহস্পতিবার ৩১ ডিসেম্বর ২০২৭" (2026). source_text None: only wrong years are repaired.
    Returns (text, how many were repaired)."""
    fixed = 0
    low = (source_text or "").lower()

    def repair(m):
        nonlocal fixed
        day_name, gap, d, sp, mon, comma, year = m.groups()
        said = 6 if day_name == "রবিবার" else BN_DAYS.index(day_name)
        month = month_number(mon)
        near = near_date(int(d.translate(TO_EN)), month, now)
        if near is None:
            return m.group(0)
        stated = near
        if year:
            try:
                stated = near.replace(year=int(year.translate(TO_EN)))
            except ValueError:
                pass
        if stated.weekday() == said:
            return m.group(0)
        if abs((near - (now + timedelta(hours=6)).date()).days) > 60:
            return m.group(0)  # far from today: leave it
        tail = lambda x: f"{comma}{str(x.year).translate(TO_BN)}" if year else ""
        if near.weekday() == said:  # only the year was wrong
            fixed += 1
            return f"{day_name}{gap}{d}{sp}{mon}{tail(near)}"
        if source_text is None:
            return m.group(0)  # a brief written earlier: its articles are not at hand to decide
        fixed += 1
        # weekday or date? Trust the one the outlets wrote; if that does not decide, the date
        has_day = day_name in source_text or EN_DAYS[said] in low or (said == 6 and "রবিবার" in source_text)
        has_date = near.timetuple()[1:3] in dates_in(source_text)
        right = near.weekday()  # the weekday of the stated date: if the outlets name it too, the date stands
        has_right = BN_DAYS[right] in source_text or EN_DAYS[right] in low
        if has_day and not has_date and not has_right:
            other = next(near + timedelta(days=k) for k in (1, -1, 2, -2, 3, -3) if (near + timedelta(days=k)).weekday() == said)
            if other.month == month:
                return f"{day_name}{gap}{str(other.day).translate(TO_BN)}{sp}{mon}{tail(other)}"
        return f"{BN_DAYS[near.weekday()]}{gap}{d}{sp}{mon}{tail(near)}"

    text = re.sub("(?<=[\u0995-\u09b9\u09dc-\u09df]) (?=[\u09be-\u09cc])", "", text)  # "কেন ায়" -> "কেনায়"
    text = re.sub(r"(?<=[০-৯])[0-9]+|[0-9]+(?=[০-৯])", lambda m: m.group(0).translate(TO_BN), text)  # ১৫0 -> ১৫০
    return DAY_DATE_RE.sub(repair, text), fixed


def dates_in(text):
    """Every (month, day) written in a text, in Bangla or English ("28 December", "Dec 28", "January 8-10")."""
    out = {(month_number(m.group(3)), int(m.group(1).translate(TO_EN))) for m in DATE_RE.finditer(text)}
    mon = r"\b(" + "|".join(EN_MONTHS) + r")[a-z]*\.?"
    two = r"(\d{1,2})(?:st|nd|rd|th)?(?:\s*(?:-|–|—|to|and|&)\s*(\d{1,2})(?:st|nd|rd|th)?)?"
    low = text.lower()
    for m in re.finditer(mon + r"\s+" + two + r"(?!\d)", low):
        out |= {(EN_MONTHS.index(m.group(1)) + 1, int(x)) for x in m.groups()[1:] if x}
    for m in re.finditer(r"(?<!\d)" + two + r"\s+(?:of\s+)?" + mon, low):
        out |= {(EN_MONTHS.index(m.group(3)) + 1, int(x)) for x in m.groups()[:2] if x}
    return out


SAME_DAY_RE = re.compile(r"\b(?:today|yesterday|tomorrow|tonight|last night|this (?:morning|afternoon|evening)|new year'?s day)\b", re.I)


def english_slips(brief, english_text, published, only_english):
    """What went wrong in a brief made from English articles (found in the first 20, 1 Jan 2027): names left in Latin
    letters ("Kutubpur Union"), and the publish date given as the date of an older event (the Kalna Bridge clash of
    28 December, told in an interview on 1 January). The date check needs every source to be English."""
    wrong = list(dict.fromkeys(w for w in re.findall(r"[A-Za-z][A-Za-z'’]{2,}", brief) if not w.isupper()))
    if only_english:
        text = english_text.replace("’", "'")
        known, low = dates_in(text), text.lower()
        pub = (parse_iso(published) + timedelta(hours=6)).date()
        for m in DATE_RE.finditer(brief):
            d = near_date(int(m.group(1).translate(TO_EN)), month_number(m.group(3)), parse_iso(published))
            if d is None or (d.month, d.day) in known:
                continue
            away = abs((d - pub).days)
            if away <= 6 and EN_DAYS[d.weekday()] in low or away <= 1 and SAME_DAY_RE.search(text):
                continue
            wrong.append(m.group(0))
    return wrong


def broken_words(text):
    """Words no one can read: two vowel signs on one letter ("মুিজ্জু", "কলকাতাে"). 3 of 3,527 briefs, 1 Jan 2027."""
    sign = "[\u09be-\u09c4\u09c7\u09c8\u09cb\u09cc]"
    return list(dict.fromkeys(re.findall(rf"[^\s।,]*{sign}{sign}[^\s।,]*", unicodedata.normalize("NFC", text))))


def build_excerpts(state, cid, sources_by_id):
    c = state["clusters"][cid]
    arts = state["articles"]
    picked, seen_src = [], set()
    # earliest reporting first, one article per outlet; English newspapers only fill places Bangla outlets leave free
    for u in sorted(c["articles"], key=lambda u: (not has_bangla(arts[u]["title"]), arts[u]["published"])):
        s = arts[u]["source"]
        if s in seen_src:
            continue
        seen_src.add(s)
        picked.append(u)
        if len(picked) >= config.SOURCES_PER_STORY:
            break
    return picked


def apply_page_date(article, ex, now):
    """An article without a feed date takes the publish time printed on its own page."""
    if article.get("dated", True) or not ex.get("published"):
        return
    d = feeds.parse_date(ex["published"])
    if d and d.timestamp() <= now.timestamp() + 3600:
        article["published"] = iso(d)
        article["dated"] = True


def polite_subset(urls, per_slow_site=3):
    """Pages to read now, in an order that takes turns between sites. A site that asks for a long pause between
    visits (robots.txt Crawl-delay, e.g. 10 s) gets at most 3 page reads per batch; the rest wait for a later
    run. Without this, one slow site would hold up all the page readers for minutes."""
    by_site, keep, held, slow = {}, [], 0, set()
    for u in urls:
        site = urllib.parse.urlsplit(u).netloc
        n = by_site.get(site, 0)
        if net.is_slow(u):
            slow.add(site)
            if n >= per_slow_site:
                held += 1
                continue
        by_site[site] = n + 1
        keep.append((n, u))
    keep.sort(key=lambda x: x[0])  # 1st page of every site, then 2nd of every site, ...
    return [u for _, u in keep], held, slow


def fetch_pages(urls):
    urls, held, slow = polite_subset(urls)
    if held:
        print(f"  {held} article pages left for a later run (sites asking for a pause between visits: "
              + ", ".join(sorted(slow)) + ")")

    def one(u):
        status, page = net.fetch(u)
        ex = extract.extract(page)
        ex["status"] = status
        return u, ex
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, urls))


def write_briefs(state, ai, sources_by_id, now, backup=None):
    clusters, arts = state["clusters"], state["articles"]
    redo_quoted_fallbacks(state)

    def first_time(c):
        return min(parse_iso(arts[u]["published"]) for u in timed(state, c))

    def age_h(c):
        return (now - first_time(c)).total_seconds() / 3600

    # 19 Dec 2026: briefs that only talk about the page ("no details reported, visit the website") are taken out
    junk = [c for c in clusters.values() if c.get("brief") and meta_summary(c["brief"].get("summary", ""))]
    for c in junk:
        c.pop("brief")
        c["brief_failed"] = max(c.get("brief_failed", 0), 1)  # one more try (a real article may have joined)
    if junk:
        print(f"  {len(junk)} shown briefs had no actual news (the AI wrote about the page itself): taken out")
    # 18 Dec 2026: briefs shown in the last 2 days with amounts written in words (often wrong): written again once
    m = 0
    for c in clusters.values():
        b = c.get("brief") or {}
        if b and "numbers_checked" not in c and age_h(c) <= 48:  # older ones are no longer in the feed
            c["numbers_checked"] = True
            if spelled_amounts(b.get("headline", "") + " " + b.get("summary", "")):
                c["number_redo"], m = True, m + 1  # amounts written in words: written again, told to copy the digits
        elif (b and c.get("number_try") == 2 and not c.get("number_rescued") and age_h(c) <= 48
              and spelled_amounts(b.get("headline", "") + " " + b.get("summary", ""))):
            # 18 Dec 2026 noon: the first clean-up gave these only one try and kept the old brief: one more try
            c["number_try"], c["brief_failed"], c["number_rescued"], m = 1, 0, True, m + 1
    if m:
        print(f"  {m} briefs with amounts written in words: written again by the AI")

    # 1 Jan 2027: wrong years in briefs already shown ("৩১ ডিসেম্বর ২০২৭") are repaired on the spot, and the briefs
    # made only from English articles before the date and name check existed are written again once
    years = redo = 0
    for c in clusters.values():
        b = c.get("brief")
        if not b:
            continue
        for k in ("headline", "summary"):
            b[k], n = fix_dates(b.get(k, ""), None, now)
            years += n
        if "english_checked" not in c and not any(has_bangla(arts[u]["title"]) for u in c["articles"]):
            c["english_checked"] = True
            if age_h(c) <= 36:
                c["english_redo"], redo = True, redo + 1
    if years or redo:
        print(f"  {years} wrong years repaired in shown briefs; {redo} briefs from English articles written again once")

    def eligible(c):
        imp = c.get("importance")
        if imp is not None and imp < 7 and age_h(c) > config.FRESH_HOURS and not c.get("brief"):
            return False  # old news: only the big stories are still worth a new brief
        # rewrite: briefs in an old style, and important briefs the emergency backup wrote while Gemini was out
        old = c.get("brief") and (brief_outdated(c["brief"]) or (
            c["brief"].get("by") in BACKUP_TAGS and (imp or 0) >= config.GROQ_REWRITE_IMPORTANCE) or (
            # a brief already shown whose headline matches no outlet headline: written again with feedback
            c.get("off_topic_try") == 1 or c.get("number_try") == 1 or c.get("number_redo")
            or c.get("english_try") or c.get("english_redo") or (
                not c.get("off_topic_once") and not c.get("off_topic_try")
                and off_topic(c["brief"].get("headline", ""), [arts[u]["title"] for u in c["articles"]]))))
        if imp is None or (c.get("brief") and not old) or c.get("brief_failed", 0) >= 2:
            return False
        cov = coverage(state, c)
        return imp >= config.MIN_IMPORTANCE or (cov >= config.WIDE_COVERAGE and imp >= config.MIN_IMPORTANCE_IF_WIDELY_COVERED)

    def rank(cid):
        # importance and outlet count, plus a bonus for fresh news so new stories are never stuck behind old ones
        c = clusters[cid]
        fresh = max(0.0, 10 - age_h(c))  # up to +10 for news from the last hours
        return c["importance"] * 2 + min(coverage(state, c), 6) + fresh

    main = sorted((cid for cid, c in clusters.items() if eligible(c)), key=rank, reverse=True)
    # make sure every category tab has stories: top up thin categories with their best remaining news
    have = Counter(c.get("category") for c in clusters.values() if c.get("brief"))
    picked = set(main)
    extra = []
    for cat in config.CATEGORY_IDS:
        need = config.CATEGORY_MIN - have[cat]
        if need <= 0:
            continue
        pool = [cid for cid, c in clusters.items()
                if c.get("category") == cat and cid not in picked and not c.get("brief")
                and (c.get("importance") or 0) >= 3 and c.get("brief_failed", 0) < 2
                and age_h(c) <= config.FRESH_HOURS]
        pool.sort(key=rank, reverse=True)
        extra += pool[:need]
    todo = (extra[:config.MAX_SUMMARIES_PER_RUN // 3] + main)[:config.MAX_SUMMARIES_PER_RUN]
    if not todo:
        print("  no new stories need a brief")
        return

    picks = {cid: build_excerpts(state, cid, sources_by_id) for cid in todo}
    pages = fetch_pages([u for us in picks.values() for u in us])
    for u, ex in pages.items():
        mark_tried(arts[u], ex["status"])
        apply_page_date(arts[u], ex, now)
        note_page_photo(arts[u], ex, u)
    # a story whose pages all turn out to be old (dates found only now) is not news: no brief
    cutoff = now.timestamp() - config.WINDOW_HOURS * 3600
    old = [cid for cid in todo if all(arts[u].get("dated", True) and parse_iso(arts[u]["published"]).timestamp() < cutoff
                                      for u in clusters[cid]["articles"])]
    if old:
        todo = [cid for cid in todo if cid not in old]
        print(f"  skipped {len(old)} stories that turned out to be old news")

    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "id": {"type": "STRING"}, "headline": {"type": "STRING"}, "summary": {"type": "STRING"},
        "category": {"type": "STRING", "enum": config.CATEGORY_IDS}, "skip": {"type": "BOOLEAN"},
    }, "required": ["id", "headline", "summary", "category", "skip"]}}
    system = BRIEF_SYSTEM.format(cats=", ".join(config.CATEGORY_IDS), today=bd_time(now).rsplit(",", 1)[0])

    done = off_topic_n = fallback_n = kept_n = text_ok_n = number_n = number_dropped = meta_n = 0
    dates_fixed = english_n = 0
    number_eg, english_eg = [], []
    off_topic_eg, fallback_eg = [], []
    by_helper = {}
    pos, announced = 0, False
    while pos < len(todo):
        client = pick_ai(ai, backup)
        if client is None:
            print("  (AI call limit for this run reached; remaining briefs wait for the next run)")
            break
        r_ = role(ai, backup, client)
        on_backup = client is not ai  # Gemma, Mistral or Groq
        if on_backup and announced is not client:
            print(f"  Gemini is out; {r_['name']} writes the most important new stories")
            if not announced:
                # backups write fewer briefs: the last 3 hours' news goes first, so the feed stays current
                rest = todo[pos:]
                recent = [cid for cid in rest if age_h(clusters[cid]) <= 3]
                older = [cid for cid in rest if age_h(clusters[cid]) > 3]
                todo = todo[:pos] + recent + older
            announced = client
        size = r_["batch"]
        batch, pos = todo[pos:pos + size], pos + size
        if on_backup:
            batch = [cid for cid in batch if (clusters[cid].get("brief") or {}).get("by") not in BACKUP_TAGS]
            if not batch:
                continue  # already has a backup brief; waits for Gemini to rewrite it
        chars = r_["chars"]
        smap, blocks = {}, []
        for i, cid in enumerate(batch, 1):
            parts = []
            for u in picks[cid][:r_["outlets"]]:
                ex = pages.get(u) or {}
                body = (ex.get("text") or ex.get("description") or "").strip()[:chars]
                when = bd_time(parse_iso(arts[u]["published"])) if arts[u].get("dated", True) else "unknown"
                if rough_time(arts[u]):
                    when = when.rsplit(",", 1)[0]  # only the day is known
                parts.append(f"Outlet: {sources_by_id[arts[u]['source']]['name']}\nPublished: {when}\n"
                             f"Headline: {arts[u]['title']}\nText: {body or '(headline only)'}")
            if not any("Text: (headline only)" not in p for p in parts) and len(parts) < 2:
                clusters[cid]["brief_failed"] = clusters[cid].get("brief_failed", 0) + 1
                continue  # too little to summarise honestly; try again next run
            sid = f"S{i}"
            smap[sid] = cid
            note = ""
            if clusters[cid].get("off_topic_try") == 1:  # second try: tell the AI what went wrong the first time
                outlet_heads = " / ".join(f'"{arts[u]["title"]}"' for u in picks[cid][:3])
                note = (f'NOTE: your earlier headline for this story was "{clusters[cid].get("off_topic_prev", "")}". '
                        f"It does not match the outlets' main point. The outlets' headlines: {outlet_heads}. "
                        "Write the headline about that main point, in plain factual words (who, what, where); "
                        "do not copy a question or a teaser.\n")
            if clusters[cid].get("number_try") == 1 or clusters[cid].get("number_redo"):
                note += ("NOTE: your earlier brief for this story had numbers that are not in the excerpts. Copy every "
                         "number exactly as the excerpt writes it, in digits; never write numbers in words.\n")
            if clusters[cid].get("english_try"):
                note += ("NOTE: your earlier brief had English words in Latin letters, dates the text does not give for "
                         f"the event, or misspelled words: {', '.join(clusters[cid]['english_try'])}. Write every name in "
                         "correct Bangla letters, and a date only if the text gives it for that event.\n")
            blocks.append(f"### STORY {sid}\nCategory guess: {clusters[cid].get('category')}\n{note}" + "\n---\n".join(parts))
        if not blocks:
            continue
        raw = client.json(system, "\n\n".join(blocks), schema, temperature=0.3)
        if raw is None and handed_over(ai, backup, client):
            pos -= size  # this AI just went out: hand these same stories to the next one
            continue
        if raw is None and getattr(client, "last_error", False):
            continue  # AI trouble, not the stories' fault: they are tried again next run
        result = raw or []
        got = set()
        for r in result if isinstance(result, list) else []:
            cid = smap.get(str(r.get("id", "")).strip())
            if not cid or cid not in clusters:
                continue
            got.add(cid)
            c = clusters[cid]
            if r.get("skip"):
                c["importance"] = 1
                continue
            summary = clean_summary(r.get("summary", ""))
            headline = (r.get("headline") or "").strip().strip("।")
            if meta_summary(summary):
                # the AI found no news in it (a section page, an empty live page): not shown; tried once more later
                # (a real article may join the story), then given up like any failed brief
                c["brief_failed"] = c.get("brief_failed", 0) + 1
                c.pop("brief", None)
                meta_n += 1
                continue
            if not has_bangla(summary) or len(summary) < 40:
                c["brief_failed"] = c.get("brief_failed", 0) + 1
                continue
            if not has_bangla(headline):
                headline = next((t for t in titles_of(state, c, 99) if has_bangla(t)), "")
                if not headline:  # only English outlets: no Bangla headline to fall back on; tried again next run
                    c["brief_failed"] = c.get("brief_failed", 0) + 1
                    continue
            source_text = " ".join(arts[u]["title"] + " " + ((pages.get(u) or {}).get("text") or "") + " "
                                   + ((pages.get(u) or {}).get("description") or "") for u in picks[cid])
            headline, n1 = fix_dates(headline, source_text, now)
            summary, n2 = fix_dates(summary, source_text, now)
            dates_fixed += n1 + n2
            in_english = " ".join(arts[u]["title"] + " " + ((pages.get(u) or {}).get("text") or "") + " "
                                  + ((pages.get(u) or {}).get("description") or "")
                                  for u in picks[cid] if not has_bangla(arts[u]["title"]))
            wrong = english_slips(headline + " " + summary, in_english, arts[picks[cid][0]]["published"],
                                  only_english=not any(has_bangla(arts[u]["title"]) for u in picks[cid])) if in_english else []
            broken = broken_words(headline + " " + summary)
            # 2nd time: one brand name in Latin letters may stay, and a typo alone never keeps news out
            if (wrong or broken) and not (c.get("english_try") and (not wrong or (len(wrong) == 1 and wrong[0].isascii()))):
                wrong += broken
                # 1st time: written again next run, told what was wrong; 2nd time: not shown
                english_n += 1
                if len(english_eg) < 2:
                    english_eg.append(f"{headline[:45]} | {', '.join(wrong[:3])}")
                if c.get("english_try"):
                    c["brief_failed"] = max(c.get("brief_failed", 0), 2)
                    c.pop("brief", None)
                c["english_try"] = wrong[:4]
                c.pop("english_redo", None)
                continue
            c.pop("english_try", None)
            c.pop("english_redo", None)
            also = english_numbers(in_english)
            bad = number_problems(headline + " " + summary, source_text, also)
            # small numbers (up to 99) on the 2nd try are let through: an outlet may write them in words
            if bad and not (c.get("number_try") == 1 and all(x.isdigit() and int(x) < 100 for x in bad)):
                number_n += 1
                if len(number_eg) < 2:
                    number_eg.append(f"{headline[:45]} | {', '.join(bad[:3])}")
                if c.get("number_try") == 1:
                    c["number_try"] = 2
                    c["brief_failed"] = max(c.get("brief_failed", 0), 2)  # wrong numbers twice: not shown
                    old_b = c.get("brief") or {}
                    if old_b and (spelled_amounts(old_b.get("headline", "") + " " + old_b.get("summary", ""))
                                  or number_problems(old_b.get("headline", "") + " " + old_b.get("summary", ""),
                                                     source_text, also)):
                        c.pop("brief")  # the brief shown so far has doubtful numbers too: the story is taken out
                    number_dropped += 1
                else:
                    c["number_try"] = 1  # written again next run, told to copy the numbers exactly
                c.pop("number_redo", None)
                continue
            c.pop("number_try", None)
            c.pop("number_redo", None)
            outlet_titles = [arts[u]["title"] for u in picks[cid]]
            # the outlets' first sentences count too: a factual AI headline for a teaser-style outlet headline is fine
            leads = [x for x in (article_lead(pages.get(u)) for u in picks[cid]) if has_bangla(x)]
            if off_topic(headline, outlet_titles) and leads and not off_topic(headline, leads):
                c["off_topic_try"] = 2  # checked against the articles' first sentences: fine, not sent back again
            elif off_topic(headline, outlet_titles):
                if not c.get("off_topic_try") and not c.get("off_topic_once"):
                    # 1st time: written again next run, and the AI is told what went wrong
                    c["off_topic_try"], c["off_topic_prev"] = 1, headline[:120]
                    off_topic_n += 1
                    if len(off_topic_eg) < 2:
                        off_topic_eg.append(f"AI: {headline[:50]} | outlet: {outlet_titles[0][:50]}")
                    continue
                if c.get("off_topic_try") == 1:
                    # 2nd time still off. If the AI's headline matches the first few sentences of an outlet's article,
                    # it is about the right news in plainer words than an emotional outlet headline ("বাবাকে
                    # বলেছিল…", 16 Dec 2026): keep it. Otherwise use the plainest outlet headline (never a teaser).
                    openings = [x for x in (article_opening(pages.get(u)) for u in picks[cid]) if has_bangla(x)]
                    matches_text = bool(openings) and not off_topic(headline, openings)
                    plain = None if matches_text else plain_outlet_headline(state, picks[cid], sources_by_id)
                    if matches_text:
                        text_ok_n += 1
                    elif plain:
                        headline = plain
                        fallback_n += 1
                        if len(fallback_eg) < 2:
                            fallback_eg.append(plain[:60])
                    else:
                        kept_n += 1
            if c.get("off_topic_try") == 1:
                c["off_topic_try"] = 2  # done: never sent back again
                c.pop("off_topic_prev", None)
            if r.get("category") in CAT_NAMES:
                c["category"] = r["category"]
            c["numbers_checked"] = c["english_checked"] = True
            c["brief"] = {"headline": headline[:120], "summary": summary, "v": BRIEF_VERSION,
                          "by": r_["tag"]}
            if client is not ai:
                who = r_["name"]
                if client is backup and backup is not None and getattr(client, "used_model", None):
                    who = f"backup Groq {client.used_model.split('/')[-1]}"  # which Groq model wrote it
                by_helper[who] = by_helper.get(who, 0) + 1
            c["summarized_at"] = iso(now)
            c["summarized_coverage"] = coverage(state, c)
            done += 1
        for cid in smap.values():
            if cid not in got:
                clusters[cid]["brief_failed"] = clusters[cid].get("brief_failed", 0) + 1
    extra_note = ", ".join(f"{n} by {name}" for name, n in by_helper.items())
    print(f"  wrote {done} new briefs" + (f" ({extra_note})" if extra_note else ""))
    if off_topic_n:
        print(f"  {off_topic_n} briefs told a different point than the outlets' headlines; written again next run")
        for eg in off_topic_eg:
            print(f"    e.g. {eg}")
    if fallback_n:
        print(f"  {fallback_n} briefs still off the point on the 2nd try: the outlet's own headline is used"
              + "".join(f"\n    e.g. {eg}" for eg in fallback_eg))
    if meta_n:
        print(f"  {meta_n} stories had no actual news (the AI wrote about the page itself): not shown")
    if dates_fixed:
        print(f"  {dates_fixed} weekday-and-date mismatches repaired in new briefs")
    if english_n:
        print(f"  {english_n} briefs had English words, a date the article does not give, or a broken word: "
              "written again next run (not shown after the 2nd time)" + "".join(f"\n    e.g. {eg}" for eg in english_eg))
    if number_n:
        print(f"  {number_n} briefs had numbers that are not in the outlets' text"
              + (f" ({number_dropped} for the 2nd time: not shown)" if number_dropped else "")
              + ("; the others are written again next run" if number_n > number_dropped else "") + "".join(f"\n    e.g. {eg}" for eg in number_eg))
    if text_ok_n:
        print(f"  {text_ok_n} briefs off the outlets' headlines on the 2nd try, but matching their articles' opening:"
              " the AI's headline is kept")
    if kept_n:
        print(f"  {kept_n} briefs still off the point on the 2nd try, but every outlet headline looks like a teaser:"
              " the AI's headline is kept")


def headline_words(text):
    """Words of a headline (same cleaning as story grouping: joiners removed, common small words dropped)."""
    return [w for w in textsim.tokens(text) if len(w) >= 3 and not w.isdigit()]


BN_SIGNS = re.compile(r"[\u0981-\u0983\u09BC\u09BE-\u09CD\u09D7]")  # vowel signs, hasanta, chandrabindu ...


# Common Bangla word endings (plural, case, emphasis). Removed before comparing, so নারীদের / নারীর → নারী,
# জেলের → জেল, দিনেও → দিনে. Longest first; the word must keep at least 2 letters.
BN_ENDINGS = ("গুলোর", "গুলো", "দের", "েরা", "ের", "রা", "কে", "তে", "য়", "র", "ও", "ই", "টি", "টা")


def bn_stem(w):
    for e in BN_ENDINGS:
        if w.endswith(e) and len(w) - len(e) >= 2:
            return w[:-len(e)]
    return w


def same_word(a, b):
    """Two Bangla words are the same word when their consonants start the same way, whatever vowel signs and
    endings follow: লবণাক্ত / লবণের, ঢাকা / ঢাকায় / ঢাকার, নিহত / নিহতের, জেলে / জেলের, নারীদের / নারীর.
    Words whose stem has only 1–2 consonants must match exactly (দাম = দাম, দিন = দিনেও)."""
    # Each word is tried both as written and without its ending, because some words end in an ending-like letter
    # of their own (সাগর, শহর, বিহার): সাগর / সাগরে still match.
    for x in {a, bn_stem(a)}:
        for y in {b, bn_stem(b)}:
            sa, sb = BN_SIGNS.sub("", x), BN_SIGNS.sub("", y)
            n = min(3, len(sa), len(sb))
            if (sa == sb) if n < 3 else (sa[:n] == sb[:n]):
                return True
    return False


def off_topic(headline, outlet_titles):
    """True when the AI's headline shares not one word with ANY of the outlets' headlines: then the brief tells a
    different story (e.g. a side detail from the end of the article) instead of the news itself.
    Never true when an outlet headline is missing or not in Bangla (nothing to compare with)."""
    mine = headline_words(headline)
    titles = [t for t in outlet_titles if t]
    if any(has_bangla(t) for t in titles):
        titles = [t for t in titles if has_bangla(t)]  # an English newspaper in the story does not switch the check off
    if not mine or not titles or not all(has_bangla(t) for t in titles):
        return False
    return not any(same_word(a, b) for t in titles for b in headline_words(t) for a in mine)


def article_lead(ex):
    """The first sentence of an outlet's article (max 250 letters): it usually states the plain facts that an
    emotional or teaser headline leaves out ("নানাবাড়িতে বেড়াতে গিয়ে লাশ হয়ে ফিরল তাহসিন" → "চাঁদপুরের কচুয়ায়…")."""
    body = ((ex or {}).get("text") or (ex or {}).get("description") or "").strip()
    return re.split(r"[।\n]", body, maxsplit=1)[0][:250] if body else ""


BN2EN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
DATE_AFTER_RE = re.compile(r"^(?:ই|লা|রা|শে|তম)?\s*(?:জানুয়ারি|ফেব্রুয়ারি|মার্চ|এপ্রিল|মে|জুন|জুলাই|আগস্ট|সেপ্টেম্বর|"
                           r"অক্টোবর|নভেম্বর|ডিসেম্বর|বৈশাখ|জ্যৈষ্ঠ|আষাঢ়|শ্রাবণ|ভাদ্র|আশ্বিন|কার্তিক|অগ্রহায়ণ|পৌষ|মাঘ|ফাল্গুন|চৈত্র)")
UNIT_VALUE = {"কোটি": 10**7, "লাখ": 10**5, "লক্ষ": 10**5, "হাজার": 1000}
NUMBER_LIST = ("""এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ বিশ
একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আঠাশ উনত্রিশ ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ
সাঁইত্রিশ আটত্রিশ উনচল্লিশ চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ
উনপঞ্চাশ পঞ্চাশ একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন উনষাট ষাট একষট্টি বাষট্টি
তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি উনসত্তর সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর
সাতাত্তর আটাত্তর উনআশি আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টআশি উননব্বই নব্বই একানব্বই
বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই""".split())
NUMBER_WORDS = set(NUMBER_LIST)
WORD_VALUE = {w: i for i, w in enumerate(NUMBER_LIST, 1)}
WORD_VALUE.update({"দেড়": 1.5, "আড়াই": 2.5})
HUNDRED_WORDS = {w + t for w in ("এক", "দুই", "তিন", "চার", "পাঁচ", "ছয়", "সাত", "আট", "নয়") for t in ("শ", "শো", "শত")}
HUNDRED_VALUE = {h: WORD_VALUE[h.rstrip("শতো")] * 100 for h in HUNDRED_WORDS if h.rstrip("শতো") in WORD_VALUE}


def word_amount_totals(text):
    """Amounts an outlet writes in words or mixed ("সাত লাখ", "দেড় হাজার", "সাড়ে তিন কোটি", "চারশ বাহাত্তর"), as numbers,
    so a brief that writes them in digits ("৭ লাখ") is not taken for a wrong number."""
    totals, total, small, half, used = set(), 0, 0, 0, False
    for w in re.findall(r"[\u0980-\u09FF০-৯0-9]+", text or "") + [""]:
        stem = re.sub(r"(?:ের|এর|টি|টা|জন|য়|ে|র)$", "", w) if w not in WORD_VALUE else w
        unit = next((u for u in ("কোটি", "লাখ", "লক্ষ", "হাজার") if w.startswith(u)), None)
        if w == "সাড়ে":
            half = 0.5
        elif w in WORD_VALUE or stem in WORD_VALUE:
            small, used = small + WORD_VALUE.get(w, WORD_VALUE.get(stem)) + half, True
            half = 0
        elif w in HUNDRED_VALUE or stem in HUNDRED_VALUE:
            small, used = small + HUNDRED_VALUE.get(w, HUNDRED_VALUE.get(stem)), True
        elif re.fullmatch(r"[০-৯0-9]+", w):
            small += int(w.translate(BN2EN)) + half
            half = 0
        elif unit and small:
            total, small = total + small * UNIT_VALUE[unit], 0
        else:
            if used and (total or small) >= 10:
                totals.add(str(int(total + small)))
            total, small, half, used = 0, 0, 0, False
    return totals


def amounts(text):
    """Numbers in a text, written in digits (Bangla or English). Each is (total, pieces): "১ লাখ ৯৭ হাজার ৪৭২" is
    (197472, {"97", "472"}); "১,৯৭,৪৭২" is (197472, set()). A date's day and a year 1971-2099 are left out,
    and so are one-digit pieces."""
    text = text or ""
    found, total, pieces, last = [], 0, set(), -10
    for m in re.finditer(r"[০-৯0-9][০-৯0-9,]*", text):
        raw = m.group().rstrip(",")
        num = raw.translate(BN2EN).replace(",", "")
        after = text[m.start() + len(raw):]
        unit = re.match(r"\s*(কোটি|লাখ|লক্ষ|হাজার)", after)
        if not (unit or len(num) >= 2) or DATE_AFTER_RE.match(after) or (
                len(num) == 4 and 1971 <= int(num) <= 2099 and not unit):
            continue
        joined = m.start() - last <= 2  # "১ লাখ ৯৭ হাজার": the next piece right after the unit word
        if not joined and (total or pieces):
            found.append((total, pieces))
            total, pieces = 0, set()
        half = 0.5 if unit and text[:m.start()].rstrip().endswith("সাড়ে") else 0  # "সাড়ে ৩ কোটি"
        value = int((int(num) + half) * (UNIT_VALUE[unit.group(1)] if unit else 1))
        total += value
        if len(num) >= 2 and "," not in raw:
            pieces.add(num.lstrip("0") or "0")
        last = m.start() + len(raw) + (unit.end() if unit else 0)
    if total or pieces:
        found.append((total, pieces))
    return found


def spelled_amounts(text):
    """Amounts written in words ("এক লাখ সাতান্ন হাজার", "চারশ বাহাত্তর টাকা"): a number word followed by a unit
    or another number word. "এক" alone ("এক নারী") is not an amount.
    The two words must stand side by side with only a space between them. Before 21 Dec 2026 words on both sides
    of a full stop were paired too: "…সম্ভব নয়। তিন দিন…" ("not possible. Three days…", নয় = "not" as well as
    "nine") was taken for the amount "নয় তিন" and a correct brief was sent back to be rewritten."""
    found = []
    for a, b in zip(re.split(r"\s+", text or ""), re.split(r"\s+", text or "")[1:]):
        if not re.fullmatch(r"[\u0980-\u09FF]+", a):
            continue  # punctuation after the word (। , : …): the next word starts a new phrase
        b = re.match(r"[\u0980-\u09FF]*", b).group()  # "হাজার," / "লাখ।" still count as units
        if (a in NUMBER_WORDS or a in HUNDRED_WORDS) and (
                b in UNIT_VALUE or b in NUMBER_WORDS or b in HUNDRED_WORDS or b.startswith(("লাখ", "হাজার", "কোটি"))):
            found.append(f"{a} {b}")
    return found


EN_ONES = {w: i for i, w in enumerate("""zero one two three four five six seven eight nine ten eleven twelve thirteen
fourteen fifteen sixteen seventeen eighteen nineteen""".split())}
EN_TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
EN_UNITS = {"hundred": 100, "thousand": 10**3, "k": 10**3, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5, "lacs": 10**5,
            "million": 10**6, "mn": 10**6, "m": 10**6, "crore": 10**7, "crores": 10**7, "cr": 10**7,
            "billion": 10**9, "bn": 10**9, "b": 10**9, "trillion": 10**12, "tn": 10**12}
EN_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9.])(?:US|Tk|BDT|Rs)?[ .$€£৳]*(\d[\d,]*(?:\.\d+)?)(?:[ -]?([A-Za-z]+))?")


def bangla_ways(value):
    """The digits a Bangla newspaper may use for an amount: 61000000000 is "৬ হাজার ১০০ কোটি" as well as "৬,১০০ কোটি"."""
    out = [str(int(value))]
    for name, unit in (("কোটি", 10**7), ("লাখ", 10**5), ("হাজার", 10**3)):
        if value < unit:
            continue
        n = value / unit
        out.append(f"{round(n, 4):f}".rstrip("0").rstrip(".") + " " + name)  # 2.5 কোটি
        whole, rest = divmod(int(value), unit)
        big = [str(whole)]
        if name == "কোটি" and whole >= 1000:
            t, h = divmod(whole, 1000)
            big.append(f"{t} হাজার" + (f" {h}" if h else ""))
            if whole >= 10**5:
                l, t = divmod(whole, 10**5)
                big.append(f"{l} লাখ" + (f" {t // 1000} হাজার" if t >= 1000 else "") + (f" {t % 1000}" if t % 1000 else ""))
        tail = ""
        for n2, u2 in (("লাখ", 10**5), ("হাজার", 10**3)):
            if u2 < unit and rest >= u2:
                tail, rest = tail + f" {rest // u2} {n2}", rest % u2
        out += [f"{b} {name}{tail}" + (f" {rest}" if rest else "") for b in big]
    return out


def english_numbers(text):
    """Every amount in an English article, in all the ways a Bangla brief may write it (for number_problems):
    "Tk 6,100 crore", "2.5 million", "1,437cr", "fourteen", "twenty-five", "three lakh"."""
    values = set()
    for m in EN_NUMBER_RE.finditer(text or ""):
        unit = EN_UNITS.get((m.group(2) or "").lower())
        v = float(m.group(1).replace(",", "") or 0)
        values.add(v)
        if unit:
            second = re.match(r"\s*(crores?|cr)\b", text[m.end():], re.I)  # "1.2 lakh crore"
            values.add(v * unit)
            if second:
                values.add(v * unit * 10**7)
    small, total, used = 0, 0, False
    for w in re.findall(r"[a-z]+|[^a-z\s-]", (text or "").lower()) + ["."]:
        if w in EN_ONES or w in EN_TENS:
            small, used = small + EN_ONES.get(w, EN_TENS.get(w)), True
        elif used and w == "hundred":
            small *= 100
        elif used and w in EN_UNITS and len(w) > 2:
            total, small = total + small * EN_UNITS[w], 0
        elif used and w == "and":
            continue
        else:
            if used:
                values.add(float(total + small))
            small, total, used = 0, 0, False
    known = set()
    for v in values:
        for way in bangla_ways(v) if v >= 10 else []:
            known |= {str(t) for t, _ in amounts(way)}  # whole amounts only: loose pieces would let wrong ones pass
    return known


def number_problems(brief_text, source_text, also=()):
    """Numbers in a brief that the outlets' text does not have, and amounts the brief spells out in words that the
    outlets do not use. (18 Dec 2026: "১ লাখ ৯৭ হাজার ৪৭২" in Desh TV became "এক লাখ সাতান্ন হাজার" in a brief.)"""
    known = word_amount_totals(source_text) | set(also)  # also: the amounts of English articles (english_numbers)
    for total, pieces in amounts(source_text):
        known |= pieces | {str(total)}
    bad = []
    for total, pieces in amounts(brief_text):
        if str(total) not in known and not (pieces and pieces <= known):
            bad.append(str(total))
    return bad + [p for p in spelled_amounts(brief_text) if p not in (source_text or "")]


def article_opening(ex, n=600):
    """The first ~600 letters of an outlet's article (its first few sentences)."""
    return ((ex or {}).get("text") or (ex or {}).get("description") or "").strip()[:n]


TEASER_RE = re.compile(r"[?？!]|যা জানা গেল|জেনে নিন|দেখুন|ভিডিও|কী বললেন|যা বললেন|অবাক|চমক|ভাইরাল|"
                       r"^\s*কেন\s|কেন এত|কারণ জানলে|এবার কী")
QUOTE_CHARS = "'\"‘’“”"


def plain_outlet_headline(state, urls, sources_by_id):
    """The outlets' headline to show when the AI twice wrote about another point: a plain, factual one (no question,
    teaser, or headline that is only a quote), the one sharing most words with the other outlets'; None if none."""
    arts, best, best_score = state["articles"], None, (-1,)
    titles = {u: drop_site_name(arts[u]["title"], sources_by_id.get(arts[u]["source"], {})).strip() for u in urls}
    for u, t in titles.items():
        # a headline with a quote in it ("…, 'এ ঘটনা যে কারও জীবনে ঘটতে পারে'") is a teaser more often than not
        if not has_bangla(t) or len(t.split()) < 3 or TEASER_RE.search(t) or any(q in t for q in QUOTE_CHARS):
            continue
        mine = headline_words(t)
        shared = sum(any(same_word(a, b) for a in mine for b in headline_words(o)) for v, o in titles.items() if v != u)
        score = (shared, len(mine), len(t))  # agrees with most outlets; then the more informative headline
        if score > best_score:
            best, best_score = t, score
    return best


def redo_quoted_fallbacks(state):
    """Briefs that got an outlet headline with a quote in it as the fallback (before 14 Dec 2026, 6 PM) are written
    once more by the AI; with the quote rule now in place the AI's own headline is kept instead."""
    arts, n = state["articles"], 0
    for c in state["clusters"].values():
        h = (c.get("brief") or {}).get("headline", "")
        if (c.get("off_topic_try") == 2 and not c.get("fallback_redone")
                and any(h == arts[u]["title"] for u in c["articles"] if u in arts)):
            # an outlet headline used as the fallback before 16 Dec 2026: checked once more with the article rule
            c["off_topic_try"], c["off_topic_prev"], c["fallback_redone"] = 1, h, True
            n += 1
    if n:
        print(f"  {n} briefs showing an outlet's own headline: written again by the AI (once)")


# A brief that talks about the excerpt instead of the news ("বিস্তারিত কোনো তথ্য উল্লেখ করা হয়নি… ওয়েবসাইট ভিজিট
# করতে বলা হয়েছে", 19 Dec 2026, from bdnews24 section pages): two or more of these signs = not news, never shown.
META_SIGNS = [re.compile(p) for p in (r"উল্লেখ\s*(?:করা\s*)?(?:হয়নি|নেই)", r"ভিজিট", r"ওয়েবসাইট|পোর্টাল",
                                      r"কোনো\s*(?:তথ্য|বিবরণ|সুনির্দিষ্ট)", r"ডটকমে", r"সংবাদ পরিবেশন করা হয়েছে")]


def meta_summary(text):
    return sum(1 for r in META_SIGNS if r.search(text or "")) >= 2


def clean_summary(s):
    s = " ".join((s or "").split())
    parts = [p.strip() for p in s.replace("!", "।").split("।") if p.strip()]
    s = "। ".join(parts[:6])
    if s and not s.endswith(("।", "?")):
        s += "।"
    return s[:1200]


def mark_tried(article, status):
    """Stop re-reading a page once it answered, or after 3 failed tries (network trouble is retried)."""
    article["img_tries"] = article.get("img_tries", 0) + 1
    if status in (200, 401, 403, 404, 410) or article["img_tries"] >= 3:
        article["img_tried"] = True


FEED_SIZE = 600        # stories in news.json (more than this makes each app refresh heavier on mobile data)
IMPORTANT_KEEP = 75    # of those, the highest-scored stories are kept even when older than the newest 525
# Feed rule (16 Dec 2026): the other places go first to stories that have used the least of their "shelf life":
# big stories (3+ outlets, or AI importance 7+) last longer, minor ones (1 outlet and importance 5 or less) shorter,
# like Google News / Ground News favour timely stories that many outlets cover. To go back to the old rule (newest
# reporting first, whatever the size), set FEED_BY_SIZE = False.
FEED_BY_SIZE = True
SHELF_HOURS = {"big": 30, "normal": 10, "minor": 6}  # only the ratios matter: minor ages 1.7x faster than normal
# 17 Dec 2026: "big" was 3+ outlets OR importance 7+; ~60% of stories qualified, so big ones gained only ~1 h in the
# evening. Now only clearly big stories count (3+ outlets with importance 6+, or importance 8+), with a longer shelf.


def story_size(s):
    """'big' (3+ outlets and importance 6+, or importance 8+), 'minor' (1 outlet, importance 5 or less) or 'normal'."""
    imp, cov = s.get("importance") or 0, s.get("coverage") or 1
    if (cov >= 3 and imp >= 6) or imp >= 8:
        return "big"
    if cov <= 1 and imp <= 5:
        return "minor"
    return "normal"
IMAGE_CHECK = 3  # version of the photo check; photos judged by an older, stricter check are judged again


def usable_image(article):
    rejected = article.get("image_ok") is False and article.get("image_check") == IMAGE_CHECK
    return bool(article.get("image")) and not rejected


def note_page_photo(article, ex, url):
    """Remember the photo printed on the article's own page. It is used when the news-list photo is missing or
    dead; otherwise the news-list photo stays (page photos often carry the outlet's logo banner)."""
    if ex.get("status") in (200, 401, 403, 404, 410) or article.get("img_tries", 0) >= 3:
        article["page_done"] = True
    img = https(ex.get("image", ""), url)
    if not img:
        return False
    article["page_image"] = img
    if not usable_image(article) and img != article.get("image"):
        article["image"] = img
        article.pop("image_ok", None)
        article.pop("image_check", None)
    return True


def verify_images(state, limit=120):
    """Check the photo each story will actually show (same choice as pick_image), when not checked yet; dead links
    are dropped and the next photo is checked on the next pass. (Until 14 Dec 2026 the oldest article's photo was
    checked, while the photo shown could be another outlet's: a dead cdn.dhakapost.com link reached the app.)"""
    arts, todo = state["articles"], []
    idx = textsim.Index([a["title"] for a in arts.values()])
    raw = shared_images(state)
    stand_ins = raw | {photo_key(https(u)) for u in raw}
    for c in state["clusters"].values():
        if not c.get("brief"):
            continue
        with_photo, _ = photo_order(state, c, fit_scores(state, c, idx), stand_ins)
        if with_photo and arts[with_photo[0]].get("image_check") != IMAGE_CHECK:
            todo.append(with_photo[0])  # the photo shown now; if it fails, the next one is checked next pass
    todo = todo[:limit]
    if not todo:
        return
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda u: (u, net.image_ok(arts[u]["image"])), todo))
    bad = 0
    swapped = 0
    for u, ok in results:
        a = arts[u]
        a["image_ok"] = ok
        a["image_check"] = IMAGE_CHECK
        if not ok and a.get("page_image") and a["page_image"] != a["image"]:
            a["image"] = a["page_image"]  # news-list photo is dead: use the article page's photo instead
            a.pop("image_ok", None)
            a.pop("image_check", None)
            swapped += 1
        bad += not ok
    print(f"  checked {len(todo)} photo links, {bad} did not load" + (f", {swapped} replaced by the article page's photo" if swapped else ""))


SIZE_SUFFIX_RE = re.compile(r"([-_](\d{2,4}x\d{2,4}|thumb|thumbnail|small|medium|large|scaled|og|fb))+$", re.I)


IMG_EXT_RE = re.compile(r"\.(jpe?g|png|webp|gif|avif|bmp)$", re.I)


def photo_key(url):
    """One photo's address for comparing, without size/cache settings after "?" (photo.jpg?w=800 = photo.jpg).
    When the address names no image file and the file is in the "?" part instead, the whole address is kept:
    করতোয়া's photos are all /watermarked?source=images/...jpg, so cutting at "?" made every করতোয়া photo look
    like one picture used for many stories (a site stand-in) and none was ever shown (found 14 Dec 2026)."""
    base, _, query = url.partition("?")
    if query and not IMG_EXT_RE.search(base.rstrip("/")):
        return url
    return base


def photo_core(url):
    """The photo's own file name, without folder, size suffix ("-768x432") or extension: the part that stays the
    same in every copy of one photo on a site."""
    base, _, query = url.partition("?")
    if query and not IMG_EXT_RE.search(base.rstrip("/")):
        base = query.split("=", 1)[-1]  # the file is named in the "?" part (করতোয়া: watermarked?source=images/x.jpg)
    name = urllib.parse.unquote(base.rstrip("/").rsplit("/", 1)[-1])
    name = name.rsplit(".", 1)[0]
    return SIZE_SUFFIX_RE.sub("", name)


def confirm_photos(state, sources_by_id, limit=None):
    """Double-check the one photo chosen for each story against the article's own page. The news list (feed or
    sitemap) can pair an article with the wrong photo; the page shows what the outlet really used. If the list's
    photo is nowhere on the page, the page's own main photo is used instead. Each article page is read once."""
    limit = limit or config.PHOTO_CONFIRM_PER_RUN
    arts, clusters = state["articles"], state["clusters"]
    idx = textsim.Index([a["title"] for a in arts.values()])
    raw = shared_images(state)
    stand_ins = raw | {photo_key(https(u)) for u in raw}
    todo = []
    shown = sorted((c for c in clusters.values() if c.get("brief")),
                   key=lambda c: max(arts[u]["published"] for u in c["articles"]), reverse=True)
    for c in shown:
        u, image = pick_image(state, c, sources_by_id, fit_scores(state, c, idx), stand_ins)
        if image and not arts[u].get("photo_confirmed") and len(photo_core(arts[u]["image"])) >= 6:
            todo.append(u)
        if len(todo) >= limit:
            break
    todo = polite_subset(todo)[0]
    if not todo:
        return

    def one(u):
        status, page = net.fetch(u)
        return u, status, page

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, todo))
    replaced = 0
    for u, status, page in results:
        a = arts[u]
        if status != 200 or not page:
            a["confirm_tries"] = a.get("confirm_tries", 0) + 1
            a["photo_confirmed"] = a["confirm_tries"] >= 3  # page not reachable: keep the photo
            continue
        a["photo_confirmed"] = True
        if photo_core(a["image"]) in page:
            continue  # the list's photo is on the article page: correct
        own = https(extract.extract(page).get("image", ""), u)
        if own and photo_key(own) not in stand_ins and photo_core(own) != photo_core(a["image"]):
            a["image"] = own
            a["image_caption"] = ""
            a.pop("image_ok", None)
            a.pop("image_check", None)
            replaced += 1
    print(f"  double-checked {len(results)} story photos against their article pages, {replaced} replaced by the page's own photo")


def photo_hash(data):
    """Fingerprints of a photo: 64-bit difference hashes of its middle part at four sizes. Copies of one photo -
    resized, re-compressed, cropped a little differently or with an outlet's logo strip - get a nearly equal
    fingerprint at one of the sizes. Returns a list of 4 numbers, or None."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.draft("L", (320, 320))
        im = im.convert("L")
        w, h = im.size
        out = []
        for part in (0.5, 0.6, 0.7, 0.8):
            side = int(min(w, h) * part)
            if side < 16:
                return None
            left, top = (w - side) // 2, (h - side) // 2
            px = im.crop((left, top, left + side, top + side)).resize((9, 8), Image.LANCZOS).tobytes()
            bits = 0
            for r in range(8):
                for col in range(8):
                    bits = (bits << 1) | (px[r * 9 + col] > px[r * 9 + col + 1])
            out.append(bits)
        return out
    except Exception:
        return None


def photo_distance(a, b):
    """Smallest number of differing bits between two photos' fingerprints, over all size pairs (0 = same)."""
    return min(bin(x ^ y).count("1") for x in a for y in b)


SAME_PHOTO_BITS = 10  # fingerprints this close (out of 64) are the same photo


def agree_photos(state, sources_by_id, limit=None, per_story=6):
    """For stories covered by 3+ outlets with photos: download their photos and prefer the one that SEVERAL outlets
    use (usually the news agency's photo of the event). An outlet's own unrelated illustration (a file photo) is
    used by nobody else, so it loses. If no two outlets share a photo, nothing changes. No AI is used."""
    limit = limit or config.PHOTO_COMPARE_PER_RUN
    arts, clusters = state["articles"], state["clusters"]
    idx = textsim.Index([a["title"] for a in arts.values()])
    raw = shared_images(state)
    stand_ins = raw | {photo_key(https(u)) for u in raw}
    work = []
    shown = sorted((c for c in clusters.values() if c.get("brief")),
                   key=lambda c: max(arts[u]["published"] for u in c["articles"]), reverse=True)
    for c in shown:
        fit = fit_scores(state, c, idx)
        cands, used = [], set()
        for u in photo_order(state, {**c, "agreed_photo": None}, fit, stand_ins)[0]:
            if arts[u]["source"] not in used:
                used.add(arts[u]["source"])
                cands.append(u)
        cands = cands[:per_story]
        key = "|".join(sorted(cands))
        if len(cands) < 3 or c.get("agree_key") == key:
            continue
        work.append((c, cands, key, fit))
        if len(work) >= limit:
            break
    if not work:
        return
    need = sorted({u for _, cands, _, _ in work for u in cands
                   if "photo_hash" not in arts[u] or arts[u].get("hash_of") != arts[u]["image"]})

    def one(u):
        data = net.image_bytes(https(arts[u]["image"]))
        return u, (photo_hash(data) if data else None)

    with ThreadPoolExecutor(max_workers=8) as pool:
        for u, h in pool.map(one, need):
            arts[u]["photo_hash"], arts[u]["hash_of"] = h, arts[u]["image"]
    switched = 0
    for c, cands, key, fit in work:
        hashes = {u: arts[u].get("photo_hash") for u in cands if arts[u].get("photo_hash") is not None}
        votes = {u: sum(1 for v, hv in hashes.items() if v != u and photo_distance(h, hv) <= SAME_PHOTO_BITS)
                 for u, h in hashes.items()}
        before = pick_image(state, c, sources_by_id, fit, stand_ins)[0]
        best = max(votes.values(), default=0)
        c["agreed_photo"] = next((u for u in cands if votes.get(u) == best), None) if best >= 1 else None
        c["agree_key"] = key  # decided; looked at again only when the story gets other photos
        switched += pick_image(state, c, sources_by_id, fit, stand_ins)[0] != before
    print(f"  compared photos of {len(work)} stories across outlets, {switched} now use a photo several outlets share")


def backfill_images(state, now, limit=60):
    """Briefs without a working photo: look at the other outlets' pages for one (a few per run)."""
    arts, jobs = state["articles"], []
    for c in state["clusters"].values():
        if not c.get("brief") or any(usable_image(arts[u]) for u in c["articles"]):
            continue
        untried = [u for u in c["articles"] if not arts[u].get("page_done") and arts[u].get("img_tries", 0) < 3]
        jobs += untried[:3]
    jobs = jobs[:limit]
    if not jobs:
        return
    found = 0
    for u, ex in fetch_pages(jobs).items():
        mark_tried(arts[u], ex["status"])
        apply_page_date(arts[u], ex, now)
        if note_page_photo(arts[u], ex, u):
            found += 1
    print(f"  looked for missing photos on {len(jobs)} pages, found {found}")


# ---------------------------------------------------------------- 5. output
def fit_scores(state, c, idx):
    """How well each article's headline agrees with the OTHER headlines of the same story (0..1). An article that
    was grouped in by mistake (shares a few words, but is about something else) scores far below the rest."""
    arts = state["articles"]
    vecs = {u: idx.vec(arts[u]["title"]) for u in c["articles"]}
    if len(vecs) < 3:
        return {u: 1.0 for u in vecs}
    total = {}
    for v in vecs.values():
        textsim.add_into(total, v)
    out = {}
    for u, v in vecs.items():
        others = {k: total[k] - v.get(k, 0.0) for k in total}
        out[u] = textsim.cosine(v, textsim.normalized(others))
    return out


def shared_images(state, min_stories=3):
    """Photo links that one outlet uses for several DIFFERENT stories. That is the site's stand-in picture (logo
    banner, a stock photo) shown when an article has no photo of its own, not a photo of the news."""
    seen = {}
    for a in state["articles"].values():
        img = a.get("image")
        if img and a.get("cluster"):
            seen.setdefault(photo_key(img), set()).add(a["cluster"])
    return {img for img, cl in seen.items() if len(cl) >= min_stories}


def photo_order(state, c, fit=None, stand_ins=frozenset()):
    """Articles of a story that may give its photo, best first: the earliest reports whose headline clearly agrees
    with the story, then ones that agree less well; a far-off headline or a site's stand-in picture never."""
    arts = state["articles"]
    ordered = sorted(c["articles"], key=lambda u: arts[u]["published"])
    if fit and len(ordered) >= 3:
        best = max(fit.values())
        strong = [u for u in ordered if fit.get(u, 0) >= best * 0.6]
        ordered = strong + [u for u in ordered if u not in strong and fit.get(u, 0) >= best * 0.3]
    out = []
    for u in ordered:
        img = https(arts[u].get("image", "")) if usable_image(arts[u]) else ""
        if img and photo_key(img) not in stand_ins:
            out.append(u)
    # a photo that several outlets use (an agency photo of the event) beats one outlet's own illustration
    agreed = c.get("agreed_photo")
    if agreed in out:
        out.remove(agreed)
        out.insert(0, agreed)
    return out, ordered


def pick_image(state, c, sources_by_id, fit=None, stand_ins=frozenset()):
    """The story's photo, and the article it comes from (listed first under বিস্তারিত)."""
    arts = state["articles"]
    with_photo, ordered = photo_order(state, c, fit, stand_ins)
    if with_photo:
        u = with_photo[0]
        src = sources_by_id.get(arts[u]["source"], {})
        return u, {"url": https(arts[u]["image"]), "credit": f"ছবি: {src.get('name', arts[u]['source'])}",
                   "source": src.get("name", ""), "caption": arts[u].get("image_caption", "")[:200]}
    return (ordered[0] if ordered else None), None


# ---------------------------------------------------------------- আজকের খেলা (today's matches on TV)
# Added 19 Dec 2026. Papers post a daily "টিভিতে আজকের খেলা" list (Jugantor, Daily Star Bangla, Bangla Tribune,
# Rising BD ...). One AI call turns today's lists into one clean schedule (sport, tournament, match, time, channels),
# rebuilt at most once per slot (KHELA_SLOTS). The lists still get their normal briefs in the feed as well.
# Titles vary by outlet: "টিভিতে আজকের খেলা" (most), "আজ টিভিতে যা দেখবেন" (Prothom Alo), "টিভি সূচি" (bdnews24),
# "…টিভিতে আজকে যত খেলা" (Bangladesh Pratidin). The last three were added on 21 Dec 2026.
KHELA_TITLE_RE = re.compile(r"আজকের\s*খেলা|খেলার\s*সূচি")
# looser titles count only on a sports page and only as their own word: "আরটিভিতে আজ যা দেখবেন" (RTV's programmes)
# and "বিটিভিতে আজ থেকে নতুন ধারাবাহিক" (a drama) are not sports lists (22 Dec 2026)
KHELA_TV_TITLE_RE = re.compile(r"(?<![\u0980-\u09FF])(?:টিভিতে\s*(?:আজ|যা\s*দেখবেন)|টিভি\s*সূচি)")
KHELA_SPORTS_URL_RE = re.compile(r"sport|khel|cricket|football", re.I)
KHELA_SLOTS = (7, 11, 15, 19, 23)  # Bangladesh hours: every 4 hours from 7 AM until midnight
KHELA_KEEP_UNTIL = 12  # a day's list stays on show until the next day's list arrives, but not past noon the next day
KHELA_SYSTEM = """You turn Bangladeshi newspapers' daily "টিভিতে আজকের খেলা" lists into one clean list for a news app.
Today is {today} (Bangladesh time). The excerpts are today's lists from one to three outlets.
Return every match shown on TV or online today, once each (the same match from different outlets is one item):
- sport: the sport in Bangla, e.g. ক্রিকেট, ফুটবল, টেনিস
- tournament: the competition as the excerpt writes it (empty if none)
- match: the teams or event as the excerpt writes it, e.g. "বাংলাদেশ–দক্ষিণ আফ্রিকা". For a women's match (the list says
  নারী or মহিলা) write নারী after each team: "বাংলাদেশ নারী–নিউজিল্যান্ড নারী"; for an age-group match write the age
  group the same way: "বাংলাদেশ অ-১৯–ভারত অ-১৯"
- time: the start time exactly as the excerpt writes it, in Bangla digits, e.g. "বিকেল ৫টা ৩০ মি." or "রাত ২টা"
- channels: the TV channels and streaming apps exactly as written, e.g. "টি স্পোর্টস, নাগরিক"
Use ONLY what the excerpts say; never add a match, time or channel, and never change a time. Each match's time and
channels are the ones written right after THAT match's teams; never put one match's teams on another match's time
(e.g. the Big Bash match "স্টারস–হিট" must not become "অস্ট্রেলিয়া–নিউজিল্যান্ড"). If outlets disagree on
a time or channel, use what most of them say. Order the items by start time through the day; matches after midnight
("রাত ১টা", "রাত ২টা") come last. Write everything in Bangla script."""


def is_khela_list(title, url=""):
    if KHELA_TITLE_RE.search(title or ""):
        return True
    return bool(KHELA_TV_TITLE_RE.search(title or "")) and bool(KHELA_SPORTS_URL_RE.search(url or ""))


# a start time: "রাত ২টা", "সকাল ৬–৩০ মি.", "দুপুর ২:১৫", "৯:০৩ এএম"; not any number ("আইএলটি২০ চ্যাম্পিয়ন", "৭ ক্রিকেটার")
KHELA_CLOCK_RE = re.compile(r"(?:ভোর|সকাল|দুপুর|বেলা|বিকাল|বিকেল|সন্ধ্যা|রাত)\s*[০-৯]|[০-৯]{1,2}\s*টা|[০-৯]{1,2}\s*[:.–-]\s*[০-৯]{2}"
                            r"|[০-৯]\s*(?:এএম|পিএম)|[0-9]\s*(?:am|pm|AM|PM)")
KHELA_LETTERS = "\u0980-\u09E5\u09F0-\u09FF"  # Bangla letters and signs, without the digits ০-৯
KHELA_PAIR_RE = re.compile(f"([{KHELA_LETTERS}]+) ?– ?([{KHELA_LETTERS}]+)")
KHELA_WORD_RE = re.compile(f"[{KHELA_LETTERS}]+")
KHELA_NOT_TEAMS = ("টোয়েন্টি", "স্পোর্টস", "টেন")  # "টি-টোয়েন্টি", "টি-স্পোর্টস": a dash that does not join two teams
KHELA_CHANNEL_SKIP = {"স্পোর্টস", "সরাসরি", "অ্যাপ", "এবং", "চ্যানেল"}


class _KhelaPageText(HTMLParser):
    """All the visible text of a page, one line per block (paragraph, line, list item, table row). The normal article
    reader is no good for the lists: it leaves out tables and every line shorter than 25 letters, and a list is made
    of exactly such lines ("চেলসি–অ্যাস্টন ভিলা" / "রাত ২টা" / "টি স্পোর্টস"). Found on 21 Dec 2026: the AI only got the
    lists' opening sentences and guessed the rest."""
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "button", "svg", "select",
            "iframe", "template", "head", "title"}
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "ul",
             "ol", "dd", "dt", "blockquote", "figure"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip, self.out = 0, []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" · ")

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def khela_page_text(page):
    """The schedule part of a list page as plain text: from a little before the first match that has a time after
    it to a little after the last one (menus, sidebars and "related news" fall away). Empty when no such match."""
    p = _KhelaPageText()
    try:
        p.feed(page or "")
    except Exception:  # noqa: BLE001 - a broken page gives no list, never a crash
        return ""
    lines = [" ".join(x.split()) for x in "".join(p.out).split("\n")]
    text = re.sub(r"[‐‑‒–—―-]", "–", "\n".join(x for x in lines if x))  # one kind of dash, lines kept
    timed = [(a, b) for a, b, _, _ in khela_pairs(text) if KHELA_CLOCK_RE.search(text[b:b + 120])]
    if not timed:
        return ""
    return text[max(0, timed[0][0] - 300):timed[-1][1] + 300][:5000]


def fetch_khela_pages(urls):
    """{url: schedule text} for today's list pages (khela_page_text), read politely like other article pages."""
    urls, _, _ = polite_subset(urls)

    def one(u):
        status, page = net.fetch(u)
        return u, khela_page_text(page if status == 200 else "")
    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(one, urls))


def khela_text(text):
    """An outlet's list with every kind of dash written the same way and runs of spaces/lines made single spaces."""
    return " ".join(re.sub(r"[‐‑‒–—―-]", "–", text or "").split())


def khela_pairs(text):
    """Places in a list where two team names are joined by a dash ("চেলসি–অ্যাস্টন ভিলা"): (start, end, left words,
    right words), the words being the two next to the dash on each side."""
    found = []
    for m in KHELA_PAIR_RE.finditer(text):
        if m.group(1) == "টি" or m.group(2).startswith(KHELA_NOT_TEAMS):
            continue
        left = KHELA_WORD_RE.findall(text[max(0, m.start() - 40):m.start(1)])[-1:] + [m.group(1)]
        right = [m.group(2)] + KHELA_WORD_RE.findall(text[m.end(2):m.end(2) + 40])[:1]
        found.append((m.start(), m.end(), left, right))
    return found


def khela_side_found(side, words):
    """True when one side of a match ("নিউজিল্যান্ড", "মেলবোর্ন স্টার্স") is among the words next to a dash; two words
    written apart in the list ("নিউ জিল্যান্ড") also count."""
    mine = KHELA_WORD_RE.findall(side)
    joined = "".join(mine)
    options = words + ["".join(words[i:i + 2]) for i in range(len(words) - 1)]
    return any(same_word(a, b) for a in mine + [joined] for b in options)


KHELA_AGE_RE = re.compile(r"(?:অনূর্ধ্ব|অ)\s*–\s*([০-৯]{2})")


def khela_supported(item, texts):
    return khela_support(item, texts) is not None


def khela_support(item, texts):
    """When an outlet's list has this match's teams with the same start time (all its numbers) and, when the
    channels name one, a channel word in the stretch right after the teams, before the next match begins: the labels
    that list puts on the match (a set, e.g. {"নারী"} or {"অ-১৯"}, often empty); None when no list has it.
    Added 21 Dec 2026: the AI had put "অস্ট্রেলিয়া–নিউজিল্যান্ড" on the Big Bash match's time and on Chelsea–Aston Villa's
    channel, so the card showed the same Test three times and missed two matches."""
    sides = [x for x in khela_text(item["match"]).split("–") if KHELA_WORD_RE.search(x)]
    if len(sides) < 2:
        sides = sides or [item["match"]]
    numbers = {int(n.translate(BN2EN)) for n in re.findall(r"[০-৯0-9]+", item["time"])}
    channel_words = [w for w in KHELA_WORD_RE.findall(item["channels"]) if len(w) >= 3 and w not in KHELA_CHANNEL_SKIP]
    labels, found = set(), False
    for text in texts:
        pairs = khela_pairs(text)
        for i, (start, end, left, right) in enumerate(pairs):
            if len(sides) >= 2:
                if not (khela_side_found(sides[0], left) and khela_side_found(sides[-1], right)):
                    continue
            elif not khela_side_found(sides[0], left + right):
                continue
            stop = pairs[i + 1][0] if i + 1 < len(pairs) else len(text)
            stretch = text[end:min(stop, end + 160)]
            have = {int(n.translate(BN2EN)) for n in re.findall(r"[০-৯0-9]+", stretch)}
            if not numbers <= have:
                continue
            if channel_words and not any(same_word(c, w) for c in channel_words for w in KHELA_WORD_RE.findall(stretch)):
                continue
            found = True
            # the heading just above the teams, or their own table row: "২য় ওয়ানডে (নারী)", "অ–১৯ এশিয়া কাপ"
            line = text.rfind("\n", 0, start)
            above = text.rfind("\n", 0, line) if line > 0 else -1
            context = text[max(above + 1, start - 60):end]
            if "নারী" in context or "মহিলা" in context:
                labels.add("নারী")
            age = KHELA_AGE_RE.search(context)
            if age:
                labels.add("অ-" + age.group(1))
    return labels if found else None


def khela_labelled(match, labels):
    """"বাংলাদেশ–নিউজিল্যান্ড" + {"নারী"} -> "বাংলাদেশ নারী–নিউজিল্যান্ড নারী" (a label already written stays once)."""
    sides = [x.strip() for x in khela_text(match).split("–")]
    if len(sides) < 2 or not labels:
        return match
    ages = sorted(x for x in labels if x.startswith("অ-"))
    tail = " ".join(ages[:1] + (["নারী"] if "নারী" in labels else []))  # always in this order: "বাংলাদেশ অ-১৯ নারী"
    clean = [" ".join(re.sub(r"নারী|মহিলা|(?:অনূর্ধ্ব|অ)\s*-\s*[০-৯]{2}", " ", x.replace("–", "-")).split()) for x in sides]
    return "–".join(f"{x} {tail}" if x else x for x in clean)


def update_ajker_khela(state, ai, backup, now, sources_by_id):
    """Builds today's TV sports schedule from the outlets' lists, at most once per slot (KHELA_SLOTS); while no
    list has come yet, tried again each run as soon as one arrives."""
    bd = now.astimezone(BD_TZ)
    slots = [h for h in KHELA_SLOTS if bd.hour >= h]
    if not slots:
        return
    today, key = bd.date().isoformat(), f"{bd.date().isoformat()} {slots[-1]}"
    arts, rec = state["articles"], state.get("ajker_khela") or {}
    lists = sorted((u for u, a in arts.items() if is_khela_list(a.get("title"), u)
                    and parse_iso(a["published"]).astimezone(BD_TZ).date() == bd.date()),
                   key=lambda u: arts[u]["published"], reverse=True)
    if rec.get("date") == today and rec.get("slot") == key and rec.get("lists") == lists and rec.get("v") == 3:
        return  # done for this slot, and no new list since
    if not lists:
        return  # no list yet today: yesterday's stays on show (late-night matches) until ajker_khela_output drops it
    candidates, per_outlet = [], {}
    for u in lists:  # newest first: up to 2 per outlet, 8 in all
        n = per_outlet.get(arts[u]["source"], 0)
        if n < 2 and len(candidates) < 8:
            candidates.append(u)
            per_outlet[arts[u]["source"]] = n + 1
    bodies = fetch_khela_pages(candidates)
    best = {}  # each outlet's list naming the most matches; then the 3 outlets whose lists name the most
    for u in candidates:
        score = len(khela_pairs(bodies.get(u) or ""))
        if score and score > best.get(arts[u]["source"], (0, None))[0]:
            best[arts[u]["source"]] = (score, u)
    picked = [u for _, u in sorted(best.values(), key=lambda x: -x[0])[:3]]
    parts, source_text, texts = [], "", []
    for u in picked:
        body = bodies.get(u) or ""
        if not body:
            continue
        texts.append(body)
        name = sources_by_id.get(arts[u]["source"], {}).get("name", arts[u]["source"])
        parts.append(f"Outlet: {name}\nHeadline: {arts[u]['title']}\nText:\n{body}")
        source_text += " " + arts[u]["title"] + " " + body
    if not parts:
        print("  আজকের খেলা: today's lists could not be read yet; tried again next run")
        return
    client = pick_ai(ai, backup)
    if client is None:
        return
    schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "sport": {"type": "STRING"}, "tournament": {"type": "STRING"}, "match": {"type": "STRING"},
        "time": {"type": "STRING"}, "channels": {"type": "STRING"}},
        "required": ["sport", "tournament", "match", "time", "channels"]}}
    raw = client.json(KHELA_SYSTEM.format(today=bd_time(now).rsplit(",", 1)[0]), "\n\n---\n\n".join(parts), schema,
                      temperature=0.1)
    if not isinstance(raw, list):
        print("  আজকের খেলা: the AI gave no answer; tried again next run")
        return
    items, dropped, unsupported = [], 0, []
    for r in raw:
        item = {k: " ".join(str(r.get(k) or "").split())[:120] for k in ("sport", "tournament", "match", "time", "channels")}
        if not (has_bangla(item["match"]) and item["time"]):
            dropped += 1
            continue
        if number_problems(item["match"] + " " + item["time"], source_text):
            dropped += 1  # a time or number that is not in the outlets' lists: left out rather than shown wrong
            continue
        labels = khela_support(item, texts)
        if labels is None:
            unsupported.append(f"{item['match']} | {item['time']} | {item['channels']}")
            continue
        item["match"] = khela_labelled(item["match"], labels)  # 21 Dec 2026: "বাংলাদেশ নারী–নিউজিল্যান্ড নারী"
        items.append(item)
    state["ajker_khela"] = {
        "date": today, "slot": key, "lists": lists, "items": items, "updated_at": iso(now),
        "v": 3,  # 21 Dec 2026: lists read in full, every match checked, women's/age-group matches labelled
        "sources": [{"name": sources_by_id.get(arts[u]["source"], {}).get("name", arts[u]["source"]),
                     "url": arts[u].get("link") or u} for u in picked]}
    print(f"  আজকের খেলা: {len(items)} matches from {len(picked)} outlets' lists"
          + (f" ({dropped} left out: no match name or time, or a number not in the lists)" if dropped else ""))
    if unsupported:
        print(f"    {len(unsupported)} left out: no list has these teams with that time and channel")
        for x in unsupported[:3]:
            print(f"      e.g. {x}")


def build_output(state, sources_by_id, now):
    arts, stories = state["articles"], []
    idx = textsim.Index([a["title"] for a in arts.values()])
    raw = shared_images(state)
    stand_ins = raw | {photo_key(https(u)) for u in raw}
    if raw:
        print(f"  {len(raw)} site stand-in pictures (one picture used for 3+ different stories) not used as news photos")
    for cid, c in state["clusters"].items():
        if not c.get("brief"):
            continue
        primary, image = pick_image(state, c, sources_by_id, fit_scores(state, c, idx), stand_ins)
        times = sorted(parse_iso(arts[u]["published"]) for u in timed(state, c))
        last = max(parse_iso(arts[u]["published"]) for u in c["articles"])
        srcs, seen = [], set()
        for u in ([primary] if primary else []) + sorted(c["articles"], key=lambda u: arts[u]["published"]):
            s = arts[u]["source"]
            if s in seen:
                continue
            seen.add(s)
            srcs.append({"name": sources_by_id.get(s, {}).get("name", s), "url": arts[u].get("link") or u,
                         "title": arts[u]["title"]})
        age_h = (now - times[0]).total_seconds() / 3600
        cov = len(seen)
        score = round((c.get("importance") or 1) * 10 + min(cov, 8) * 4 - age_h * 1.5, 1)
        cat = c.get("category") if c.get("category") in CAT_NAMES else "others"
        stories.append({
            "id": cid,
            "headline": c["brief"]["headline"],
            "summary": c["brief"]["summary"],
            "category": cat,
            "category_name": CAT_NAMES[cat],
            "importance": c.get("importance"),
            "coverage": cov,
            "published_at": iso(times[0]),
            "updated_at": iso(last),
            "score": score,
            "ai": c["brief"].get("by", "gemini"),  # which AI wrote the brief (shown with ?ai in the page address)
            "image": image,
            "sources": srcs,
        })
    # the feed holds FEED_SIZE stories: the most important ones of the last 36 hours always stay (so "important first"
    # in the app never loses yesterday's big news), the rest are the newest
    top = {s["id"] for s in sorted(stories, key=lambda s: s["score"], reverse=True)[:IMPORTANT_KEEP]}
    # The rest of the room goes to the stories with the most recent reporting (their newest article), not the most
    # recent FIRST report: a story first reported yesterday that outlets cover again today stays in the feed. Until
    # 16 Dec 2026 the first report decided, and fresh briefs for such stories fell out of the feed at once (e.g. a
    # 4-outlet story first reported 24 h earlier). The order in the feed is unchanged: newest first report first.
    chosen, room = set(top), FEED_SIZE - len(top)

    def used_shelf(s):  # share of its shelf life a story has used since it was last reported
        hours = (now - parse_iso(s["updated_at"])).total_seconds() / 3600
        return hours / SHELF_HOURS[story_size(s)]

    order = (sorted(stories, key=used_shelf) if FEED_BY_SIZE
             else sorted(stories, key=lambda s: s["updated_at"], reverse=True))
    for s_ in order:
        if room <= 0:
            break
        if s_["id"] not in chosen:
            chosen.add(s_["id"])
            room -= 1
    stories.sort(key=lambda s: s["published_at"], reverse=True)  # newest first; apps can re-sort by "score"
    kept = [s for s in stories if s["id"] in chosen]
    feed_report(state, stories, kept, now, top)
    return {
        "version": 1,
        "generated_at": iso(now),
        "categories": [{"id": k, "name": v} for k, v in config.CATEGORIES],
        "count": len(kept),
        "stories": kept,
        "ajker_khela": ajker_khela_output(state, now),
    }


PAST_DAYS = 7  # past.json: briefs of the last 7 days, for search in the app (downloaded only when searching)


def update_past(state, out, now):
    """Keeps every brief shown in the last PAST_DAYS days (in state, so nothing is lost if a download fails) and
    returns them for past.json, newest first. Added 19 Dec 2026 for search in app 0.0.5: stories that have left
    the 600-story feed can still be found."""
    past = state.setdefault("past", {})
    for s_ in out["stories"]:
        past[s_["id"]] = {
            "id": s_["id"], "headline": s_["headline"], "summary": s_["summary"], "category": s_["category"],
            "category_name": s_["category_name"], "coverage": s_["coverage"], "published_at": s_["published_at"],
            "updated_at": s_["updated_at"], "image": s_.get("image"),
            "sources": [{"name": x["name"], "url": x["url"]} for x in s_["sources"]]}
    cutoff = now - timedelta(days=PAST_DAYS)
    for k in [k for k, v in past.items() if parse_iso(v["published_at"]) < cutoff]:
        del past[k]
    # 1 Jan 2027: a brief corrected after its story left the feed kept its old text in search (the Kalna Bridge clash
    # of 28 December stayed there as news of 1 January). Corrected briefs now replace it, rejected ones are taken out.
    changed = gone = 0
    for k, v in list(past.items()):
        c = state["clusters"].get(k)
        b = (c or {}).get("brief")
        if b and (b["headline"], b["summary"]) != (v["headline"], v["summary"]):
            v["headline"], v["summary"], changed = b["headline"], b["summary"], changed + 1
        elif c and not b and c.get("brief_failed", 0) >= 2:
            del past[k]
            gone += 1
            continue
        for f in ("headline", "summary"):
            v[f] = fix_dates(v[f], None, now)[0]
    if changed or gone:
        print(f"  search history: {changed} briefs replaced by their corrected text, {gone} rejected ones taken out")
    stories = sorted(past.values(), key=lambda v: v["published_at"], reverse=True)
    return {"version": 1, "generated_at": iso(now), "days": PAST_DAYS, "count": len(stories), "stories": stories}


def ajker_khela_output(state, now):
    """The TV sports schedule for the app: today's list; until it arrives, yesterday's (its matches after midnight
    are still to come), but only until noon (KHELA_KEEP_UNTIL). "date" is the day the list is for."""
    rec = state.get("ajker_khela") or {}
    bd = now.astimezone(BD_TZ)
    today, yesterday = bd.date().isoformat(), (bd - timedelta(days=1)).date().isoformat()
    if rec.get("items") and (rec.get("date") == today or (rec.get("date") == yesterday and bd.hour < KHELA_KEEP_UNTIL)):
        return {k: rec.get(k) for k in ("date", "updated_at", "items", "sources")}
    return {"date": today, "updated_at": None, "items": [], "sources": []}


def feed_report(state, stories, kept, now, top=()):
    """Log lines: how far back the feed reaches, and stories whose brief was written in THIS run but that did not
    fit in the feed (the feed is ordered by when the news was first published, so a brief written now for news first
    reported many hours ago can fall outside the 600). Added 15 Dec 2026 to find a missing story; log only."""
    if not kept:
        return
    in_feed = {s["id"] for s in kept}
    rest = [s for s in kept if s["id"] not in top] or kept  # the 75 most important stay whatever their age
    reach = min(parse_iso(s["updated_at"]) for s in rest)
    print(f"  feed holds stories reported in the last {(now - reach).total_seconds() / 3600:.1f} h "
          f"(+ the {len(top)} most important of 36 h; {len(kept)} stories)")
    if FEED_BY_SIZE:
        parts = []
        for size in ("big", "normal", "minor"):
            group = [s for s in rest if story_size(s) == size]
            if group:
                back = max((now - parse_iso(s["updated_at"])).total_seconds() / 3600 for s in group)
                parts.append(f"{len(group)} {size} (back {back:.0f} h)")
        print("  feed by story size: " + ", ".join(parts))
    fresh = iso(now)
    cut = [s for s in stories if s["id"] not in in_feed and state["clusters"][s["id"]].get("summarized_at") == fresh]
    if cut:
        print(f"  {len(cut)} briefs written this run did not fit in the feed (no outlet reported it lately):")
        for s in cut[:3]:
            age = (now - parse_iso(s["published_at"])).total_seconds() / 3600
            print(f"    e.g. {s['headline'][:60]} (first reported {age:.0f} h ago, {s['coverage']} outlets)")


def ai_budget(state, now):
    """Spread the daily free quota over the day: per-run limit = fair share of what is left (bursts allowed)."""
    pacific = now - timedelta(hours=8)  # quota day starts at midnight US Pacific
    rec = state.setdefault("ai_day", {})
    if rec.get("date") != pacific.strftime("%Y-%m-%d"):
        rec.clear()
        rec.update(date=pacific.strftime("%Y-%m-%d"), calls=0)
    used = rec.setdefault("models", {})
    remaining = sum(max(0, config.model_daily_limit(m) - used.get(m, 0)) for m in config.GEMINI_MODELS)
    runs_left = max(1.0, (24 - pacific.hour - pacific.minute / 60) * config.RUNS_PER_HOUR)
    per_run = min(config.MAX_LLM_CALLS_PER_RUN, remaining, max(4, math.ceil(2 * remaining / runs_left)))
    return per_run, rec


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="site")
    ap.add_argument("--state-in", help="read previous state from this file instead of STATE_URL")
    ap.add_argument("--mock", action="store_true", help="use a fake AI (offline test)")
    ap.add_argument("--discover", action="store_true", help="only report which feeds work for each source")
    args = ap.parse_args()

    sources = config.load_sources()
    sources_by_id = {s["id"]: s for s in sources}

    if args.discover:
        for s in sources:
            urls, notes = (s["feeds"], ["(set in sources.json)"]) if s.get("feeds") else feeds.discover(s)
            print(f"{s['id']:<14} {'OK ' if urls else 'NONE'} {'; '.join(notes)}")
        return

    now = now_utc()
    state = load_state(args)
    state["runs"] = state.get("runs", 0) + 1
    report = {"started": iso(now), "sources": {}}
    ai = llm.MockLLM() if args.mock else llm.Gemini()
    backup = None if args.mock else llm.Groq()
    if backup is not None and not backup.key:
        backup = None  # no GROQ_API_KEY secret: no emergency backup
    if not args.mock:
        ai.helpers = llm.make_helpers()  # free backups tried in order when Gemini is out
        resting = state.setdefault("helpers_failed", {})
        for h in ai.helpers:
            failed = parse_iso(resting.get(h.label))
            if failed and now - failed < timedelta(minutes=config.HELPER_REST_MIN):
                h.exhausted = True  # failed in a recent run: skipped for now so the outage costs less time
                h.resting = True
    budget, ai_day = ai_budget(state, now)
    if not args.mock:
        ai.max_calls = budget
        ai.day_counts = ai_day["models"]  # shared: counts are saved with the state
        for h in getattr(ai, "helpers", []):
            if hasattr(h, "day_counts"):
                h.day_counts = ai_day["models"]  # Gemma models count against their own daily allowance
        today = ", ".join(f"{m.replace('gemini-', '')} {ai_day['models'].get(m, 0)}/{config.model_daily_limit(m)}"
                          for m in config.GEMINI_MODELS if config.model_daily_limit(m) > 0)
        print(f"AI budget this run: {budget} answers (used today: {today})")
        for h in getattr(ai, "helpers", []):
            if getattr(h, "resting", False):
                print(f"Backup {h.label} skipped this run (failed at {state['helpers_failed'][h.label][11:16]} UTC; "
                      f"tried again {config.HELPER_REST_MIN} minutes after that)")
            else:
                print(h.ready_line(ai_day))
        if backup is not None:
            backup.day_by = dict(ai_day.get("groq_by_model") or {})
            if not backup.day_by and ai_day.get("groq_tokens"):
                backup.day_by[config.GROQ_MODEL] = ai_day["groq_tokens"]  # saved by an older version
            print(backup.ready_line())
        down_at = parse_iso(state.get("gemini_down_at"))
        if down_at and now - down_at < timedelta(minutes=90):
            ai.quick = True
            print("Gemini was down in a recent run: short retries this time, so the backup starts sooner")
    if not args.mock and not ai.key:
        print("WARNING: GEMINI_API_KEY is not set; collecting only, no briefs this run.")

    t0 = now_utc()

    def took():
        sec = int((now_utc() - t0).total_seconds())
        return f"[{sec // 60}m{sec % 60:02d}s]"

    today = now.timestamp() / 86400
    net.load_gaps(state.get("gaps"), today)
    print("1) Collecting")
    prune(state, now)
    same_links(state)
    clean_stored_titles(state, sources_by_id)
    new_urls = collect(sources, state, now, report)
    recheck_undated(state, now)
    new_urls = [u for u in new_urls if u in state["articles"]]
    print(f"2) Grouping same-event headlines {took()}")
    group(state, new_urls)
    # the AI time limit counts from here, so a slow collecting step never eats into the AI's time
    ai.deadline = time.time() + config.AI_TIME_LIMIT_MIN * 60
    print(f"3) AI editor: importance, category, duplicates {took()}")
    run_editor(state, ai, backup)
    print(f"4) AI briefs {took()}")
    write_briefs(state, ai, sources_by_id, now, backup)
    update_ajker_khela(state, ai, backup, now, sources_by_id)
    verify_images(state)
    backfill_images(state, now)
    agree_photos(state, sources_by_id)
    confirm_photos(state, sources_by_id)
    verify_images(state)
    print(f"5) Writing output {took()}")
    ai_day["calls"] += ai.calls
    if getattr(ai, "ok_calls", 0):
        state.pop("gemini_down_at", None)  # Gemini answered: back to normal retries
    elif getattr(ai, "all_down", False):
        state["gemini_down_at"] = iso(now)
    if backup is not None:
        ai_day["groq_by_model"] = backup.day_by
    for h in getattr(ai, "helpers", []):
        if h.ok_calls:
            state.setdefault("helpers_failed", {}).pop(h.label, None)  # it works again
        elif h.calls and h.exhausted and not getattr(h, "resting", False):
            state.setdefault("helpers_failed", {})[h.label] = iso(now)  # tried and failed: rest for a while
    state["gaps"] = net.save_gaps(state.get("gaps"), today)
    out = build_output(state, sources_by_id, now)

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "news.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    past = update_past(state, out, now)
    with open(os.path.join(args.out, "past.json"), "w", encoding="utf-8") as f:
        json.dump(past, f, ensure_ascii=False, separators=(",", ":"))
    print(f"  past.json: {past['count']} briefs of the last {PAST_DAYS} days (for search in the app)")
    with open(os.path.join(args.out, "state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, separators=(",", ":"))
    report["source_health"] = []
    for s_ in sources:
        f = state["feeds"].get(s_["id"], {})
        if f.get("down_since"):
            why = (f.get("notes") or ["no news found"])[-1]
            report["source_health"].append(
                f"{s_['id']}: NOT WORKING since {f['down_since'][:16]} UTC; last worked {(f.get('last_ok') or 'never')[:16]}; "
                f"next check {f.get('next_check', '')[:16]} UTC; reason: {why}")
        else:
            report["source_health"].append(f"{s_['id']}: working (last news {(f.get('last_ok') or '')[:16]} UTC)")
    report["photo_problems"] = [f"{host}: {what} x{n}" for (host, what), n in net.PHOTO_PROBLEMS.most_common(20)]
    report["stories_without_photo"] = sum(1 for s in out["stories"] if not s.get("image"))
    report.update({"finished": iso(now_utc()), "stories": out["count"], "ai_calls": ai.calls,
                   "ai_model": ai.used_model, "tokens_in": ai.tokens_in, "tokens_out": ai.tokens_out,
                   "articles_tracked": len(state["articles"]), "groups": len(state["clusters"])})
    with open(os.path.join(args.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    web = os.path.join(config.ROOT, "web", "index.html")
    if os.path.exists(web):
        shutil.copy(web, os.path.join(args.out, "index.html"))
    by = ", ".join(f"{m.replace('gemini-', '')}: {n}" for m, n in getattr(ai, "answered_by", {}).items()) or "Gemini: 0"
    answers, t_in, t_out = getattr(ai, "ok_calls", ai.calls), ai.tokens_in, ai.tokens_out
    if backup is not None and backup.ok_calls:
        by = ", ".join([by] + [f"Groq {m.split('/')[-1]}: {n}" for m, n in backup.answered_by.items()])
        answers += backup.ok_calls
        t_in, t_out = t_in + backup.tokens_in, t_out + backup.tokens_out
    fails = getattr(ai, "errors", 0) + (backup.errors if backup is not None else 0)
    for helper in getattr(ai, "helpers", []):
        label = helper.label
        fails += helper.errors
        if helper.ok_calls:
            by = f"{by}, {label}: {helper.ok_calls}"
            answers += helper.ok_calls
            t_in, t_out = t_in + helper.tokens_in, t_out + helper.tokens_out
    print(f"Done in {took()[1:-1]}: {out['count']} stories in feed | AI answers {answers} ({by}), failed tries {fails} | "
          f"tokens in/out {t_in}/{t_out}")
    for name, client in [("Gemini", ai)] + [(h.label, h) for h in getattr(ai, "helpers", [])] + [("Groq", backup)]:
        note = llm.timing_note(name, getattr(client, "times", []) if client is not None else [])
        if note:
            print("  " + note)

if __name__ == "__main__":
    main()
