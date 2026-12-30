"""Find and read each portal's list of new articles: RSS, Atom, or Google News sitemap."""
import email.utils
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from . import net

COMMON_PATHS = [
    "/news_sitemap.xml", "/sitemap/news.xml", "/news-sitemap.xml", "/sitemap-news.xml",
    "/sitemap_news.xml", "/rss.xml", "/rss/rss.xml", "/feed", "/rss", "/feed/rss.xml",
]
RSS_LINK_RE = re.compile(r"<link[^>]+type=[\"']application/(?:rss|atom)\+xml[\"'][^>]*>", re.I)
HREF_RE = re.compile(r"href=[\"']([^\"']+)[\"']", re.I)
BAD_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")
TAG_RE = re.compile(r"<[^>]+>")
IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)


def now_utc():
    return datetime.now(timezone.utc)


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = email.utils.parsedate_to_datetime(s)
        except (TypeError, ValueError, IndexError):
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone(timedelta(hours=6)))  # Bangladesh time
    return d.astimezone(timezone.utc)


DAY_ONLY_RE = re.compile(r"\s*\d{4}-\d{2}-\d{2}\s*$")


def day_only(s):
    """True for a date without a clock time ("2026-12-30"). It is read as 12:00 AM, which is not the real time."""
    return bool(DAY_ONLY_RE.match(s or ""))


# "৪ মিনিট আগে" / "২ ঘণ্টা আগে" / "১ দিন আগে": how long ago something was published
AGO_RE = re.compile(r"([0-9০-৯]{1,3})\s*(সেকেন্ড|মিনিট|ঘণ্টা|ঘন্টা|দিন)\s*আগে")
AGO_SECONDS = {"সেকেন্ড": 1, "মিনিট": 60, "ঘণ্টা": 3600, "ঘন্টা": 3600, "দিন": 86400}
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def parse_ago(s):
    """The time meant by a text that STARTS with "... আগে" (None when it does not)."""
    m = AGO_RE.match((s or "").strip())
    if not m:
        return None
    return now_utc() - timedelta(seconds=int(m.group(1).translate(BN_DIGITS)) * AGO_SECONDS[m.group(2)])


def clean_url(url):
    if not url:
        return url
    url = html.unescape(url.strip())
    p = urllib.parse.urlsplit(url)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "fbclid"))]
    return urllib.parse.urlunsplit((p.scheme or "https", p.netloc, p.path, urllib.parse.urlencode(q), ""))


def strip_html(s):
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", s or ""))).strip()


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _text(el, name):
    c = _child(el, name)
    return (c.text or "").strip() if c is not None and c.text else ""


def _xml_root(text):
    if not text:
        return None
    text = text.lstrip("﻿ \r\n\t")
    if not text.startswith("<"):
        return None
    for attempt in (text, BAD_AMP_RE.sub("&amp;", text)):
        try:
            return ET.fromstring(attempt.encode("utf-8"))
        except ET.ParseError:
            continue
    return None


def section_from_url(url):
    path = urllib.parse.urlsplit(url).path.strip("/").split("/")
    return path[0] if path and path[0] and not path[0].isdigit() else ""


def parse_feed(text):
    """Return (items, child_sitemaps). Each item: url, title, published, image, image_caption, keywords, description."""
    root = _xml_root(text)
    if root is None:
        return [], []
    kind = _local(root.tag)
    items, children = [], []

    if kind == "sitemapindex":
        for sm in _children(root, "sitemap"):
            loc = _text(sm, "loc")
            if loc:
                children.append((loc, parse_date(_text(sm, "lastmod"))))
        return [], children

    if kind == "urlset":
        # Bonik Barta (30 Dec 2026) puts its list of daily news sitemaps inside a <urlset>, next to 4 menu pages
        # (categories, topics, polls, home). Only the menu pages were read, so it never gave any news.
        nested = [_text(sm, "loc") for sm in _children(root, "sitemap")]
        if any(nested):
            return [], [(loc, None) for loc in nested if loc]
        for u in _children(root, "url"):
            loc = _text(u, "loc")
            if not loc:
                continue
            news = _child(u, "news")
            title, pub, kw = "", None, ""
            raw = ""
            if news is not None:
                title = _text(news, "title")
                raw = _text(news, "publication_date")
                pub = parse_date(raw)
                kw = _text(news, "keywords")
            lastmod_only = pub is None
            if pub is None:
                raw = _text(u, "lastmod")
                pub = parse_date(raw)
            img, cap = "", ""
            im = _child(u, "image")
            if im is not None:
                img, cap = _text(im, "loc"), _text(im, "caption") or _text(im, "title")
            items.append(dict(url=loc, title=html.unescape(title), published=pub, image=img,
                              image_caption=html.unescape(cap), keywords=html.unescape(kw), description="",
                              lastmod_only=lastmod_only, day_only=pub is not None and day_only(raw)))
        return items, []

    if kind == "rss" or kind == "rdf":
        channel = _child(root, "channel")
        entries = _children(channel if channel is not None else root, "item")
        if kind == "rdf":
            entries = _children(root, "item")
        for it in entries:
            link = _text(it, "link") or _text(it, "guid")
            desc_raw = _text(it, "description") or _text(it, "encoded")
            img = ""
            for c in it:
                name = _local(c.tag)
                if name in ("enclosure", "content", "thumbnail") and c.get("url"):
                    if name != "enclosure" or (c.get("type") or "image").startswith("image"):
                        img = c.get("url")
                        break
            if not img:
                m = IMG_RE.search(html.unescape(desc_raw))
                img = m.group(1) if m else ""
            items.append(dict(url=link, title=strip_html(_text(it, "title")),
                              published=parse_date(_text(it, "pubdate") or _text(it, "date")),
                              day_only=day_only(_text(it, "pubdate") or _text(it, "date")),
                              image=img, image_caption="", keywords=_text(it, "category"),
                              description=strip_html(desc_raw)[:600]))
        return items, []

    if kind == "feed":  # Atom
        for e in _children(root, "entry"):
            link = ""
            for l in _children(e, "link"):
                if l.get("rel", "alternate") == "alternate" and l.get("href"):
                    link = l.get("href")
                    break
            img = ""
            for c in e:
                if _local(c.tag) in ("content", "thumbnail") and c.get("url"):
                    img = c.get("url")
                    break
            items.append(dict(url=link, title=strip_html(_text(e, "title")),
                              published=parse_date(_text(e, "published") or _text(e, "updated")),
                              image=img, image_caption="", keywords="",
                              description=strip_html(_text(e, "summary"))[:600]))
        return items, []

    return [], []


def _recent(items, hours=48):
    cutoff = now_utc().timestamp() - hours * 3600
    return [i for i in items if (i["title"] or i["published"]) and (i["published"] is None or i["published"].timestamp() >= cutoff)]


A_RE = re.compile(r"<a\s[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
HOMEPAGE = "homepage:"


def has_bangla(s):
    return any("\u0980" <= ch <= "\u09FF" for ch in s or "")


HEAD_RE = re.compile(r"<(h[1-6]|strong|b)\b[^>]*>(.*?)</\1>", re.I | re.S)
ALT_RE = re.compile(r"\balt=[\"']([^\"']{12,})[\"']", re.I)
TITLE_ATTR_RE = re.compile(r"\btitle=[\"']([^\"']{12,})[\"']", re.I)


def _nearby_title(page, m):
    """Headline for a link with no text of its own (a card whose whole area is a link): the link's title
    attribute, else the closest heading or bold text just before it, else the picture's description."""
    t = TITLE_ATTR_RE.search(m.group(0))
    if t and has_bangla(t.group(1)):
        return strip_html(t.group(1))
    start = max(0, m.start() - 1200)
    prev = page.rfind("</a>", start, m.start())  # never reach back into the previous link's card
    before = page[(prev + 4 if prev >= 0 else start):m.start()]
    best = (-1, "")
    for tag, group in ((HEAD_RE, 2), (ALT_RE, 1)):
        for x in tag.finditer(before):
            text = strip_html(x.group(group))
            if len(text) >= 12 and has_bangla(text) and x.start() > best[0]:
                best = (x.start(), text)  # the closest one before the link wins
    return best[1]


def _card_title(inner):
    """(headline, time) of a homepage card that starts with its age, like Ekhon TV's
    "৪ মিনিট আগে | ● | বিদেশে এখন | নাইজেরিয়ায় ভয়াবহ ট্রাক দুর্ঘটনা". (None, None) for every other link."""
    parts = [p for p in (strip_html(x) for x in TAG_RE.split(inner)) if p]
    if not parts or AGO_RE.fullmatch(parts[0]) is None:
        return None, None
    when = parse_ago(parts[0])
    parts = parts[1:]
    if parts and parts[0] in ("●", "•", "|", "·"):
        parts = parts[2:]  # the dot and the section name after it
    title = next((p for p in parts if len(p) >= 12 and has_bangla(p)), None)
    return (title, when) if title else (None, None)


def homepage_items(home):
    """Fallback for sites with no feed: article links on the homepage (headline = link text)."""
    page = net.get(home)
    host = urllib.parse.urlsplit(home).netloc.replace("www.", "")
    items, seen = [], set()
    page = page or ""
    for m in A_RE.finditer(page):
        href, inner = m.group(1), m.group(2)
        url = clean_url(urllib.parse.urljoin(home.rstrip("/") + "/", html.unescape(href.strip())))
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.replace("www.", "") != host or url in seen:
            continue
        segs = [x for x in parts.path.split("/") if x]
        if not (len(segs) >= 2 or any(re.search(r"\d{4,}", x) for x in segs) or any(len(x) >= 25 for x in segs)):
            continue
        card, when = _card_title(inner)  # the age printed on the card is its date: no need to open the page
        title = card or strip_html(inner) or _nearby_title(page, m)
        if len(title) < 12 or not has_bangla(title):
            continue
        seen.add(url)
        items.append(dict(url=url, title=title, published=when, image="", image_caption="", keywords="",
                          description="", from_home=True))
    return items[:150]


def json_items(text, url):
    """Articles from a site's own JSON news list (DBC News, 30 Dec 2026: its homepage holds no article links until
    this list is loaded). Each entry has id, title, teaser, thumbnail and its age ("১৪ মিনিট আগে")."""
    try:
        rows = json.loads(text)
    except ValueError:
        return []
    p = urllib.parse.urlsplit(url)
    out = []
    for r in rows if isinstance(rows, list) else []:
        when = parse_ago(r.get("created_at_humans")) if isinstance(r, dict) else None
        if not when or not r.get("id") or not r.get("title"):
            continue
        thumb = r.get("thumbnail") if isinstance(r.get("thumbnail"), dict) else {}
        out.append(dict(url=f"{p.scheme}://{p.netloc}/articles/{r['id']}", title=strip_html(r["title"]),
                        published=when, image=thumb.get("original") or "", image_caption="",
                        keywords=r.get("category") or "", description=strip_html(r.get("teaser"))[:600]))
    return out


def _newsy(url):
    """A sitemap or feed meant for news: "news" in its PATH. The site's name does not count: on bdnews24.com,
    jagonews24.com, deeptonews.com and the like every link contains "news" (19 Dec 2026: bdnews24's index sitemap
    then gave its list of SECTION pages, which turned into empty "stories")."""
    return "news" in urllib.parse.urlsplit(url).path.lower()


NOT_NEWS_LIST_RE = re.compile(r"section|static|categor|tag|topic|author|page|video|photo|gallery|comment", re.I)


def read_feed(url, depth=0):
    """Read one feed URL; follows a sitemap index one level down to its news/latest children."""
    if url.startswith(HOMEPAGE):
        return homepage_items(url[len(HOMEPAGE):])
    text = net.get(url)
    if (text or "").lstrip().startswith("["):
        return json_items(text, url)
    items, children = parse_feed(text)
    if children and depth == 0:
        children = [c for c in children if not NOT_NEWS_LIST_RE.search(urllib.parse.urlsplit(c[0]).path)]
        newsy = [c for c in children if _newsy(c[0])]
        if not newsy:
            children.sort(key=lambda c: c[1].timestamp() if c[1] else 0, reverse=True)
            newsy = children[:2]
        for loc, _ in newsy[:3]:
            items += read_feed(loc, depth=1)
    for i in items:
        i["url"] = clean_url(i["url"])
    return [i for i in items if i["url"]]


def discover(source):
    """Find working feed URLs for a source. Returns (urls, notes)."""
    home = source["homepage"].rstrip("/")
    p = urllib.parse.urlsplit(home)
    root = f"{p.scheme}://{p.netloc}"
    candidates = []

    notes = []
    status, robots = net.fetch(root + "/robots.txt", check_robots=False)
    if status != 200:
        notes.append(f"robots.txt HTTP {status}")
    robots = robots or ""
    sitemaps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)
    candidates += [s for s in sitemaps if _newsy(s)]

    status, page = net.fetch(home + "/")
    if status != 200:
        notes.append(f"homepage HTTP {status}")
    page = page or ""
    for tag in RSS_LINK_RE.findall(page):
        m = HREF_RE.search(tag)
        if m and "comment" not in m.group(1).lower():  # never a comments feed (WordPress sites list one)
            candidates.append(urllib.parse.urljoin(home + "/", html.unescape(m.group(1))))

    candidates += [root + path for path in COMMON_PATHS]
    candidates += [s for s in sitemaps if not _newsy(s)]

    found, seen, recent = [], set(), 0
    for url in candidates:
        if url in seen:
            continue
        seen.add(url)
        items = _recent(read_feed(url))
        if items:
            found.append(url)
            recent += len(items)
            notes.append(f"{url} ({len(items)} recent)")
            if len(found) >= 2:
                break
    if recent < 5 and page:
        # no feed, or one that lists almost nothing (an old or broken feed): read the homepage's article links too
        links = homepage_items(home + "/")
        if len(links) >= 8:
            why = f"feeds list only {recent} recent" if found else "no feed"
            found.append(HOMEPAGE + home + "/")
            notes.append(f"{why}; using homepage links ({len(links)})")
    if not found:
        notes.append("nothing found")
    return found, notes
