"""Pull the headline, photo and main text out of an article page."""
import email.utils
import html
import json
import re
from datetime import datetime
from html.parser import HTMLParser

from .feeds import parse_ago

try:
    import trafilatura  # better text extraction; optional
except ImportError:  # pragma: no cover
    trafilatura = None

META_RE = re.compile(r"<meta\s+[^>]*>", re.I)
ATTR_RE = re.compile(r"([a-zA-Z:_-]+)\s*=\s*(\"[^\"]*\"|'[^']*')")
LDJSON_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
JUNK_LINES = ("আরও পড়ুন", "আরও পড়ুন", "আরো পড়ুন", "আরো পড়ুন", "বিজ্ঞাপন", "সংশ্লিষ্ট খবর",
              "ফেসবুক পেজে", "ইউটিউব চ্যানেল", "গুগল নিউজ", "Read more", "READ MORE", "Also read", "ALSO READ", "Also Read", "Advertisement")


def _meta(page):
    out = {}
    for tag in META_RE.findall(page):
        attrs = {k.lower(): html.unescape(v[1:-1]) for k, v in ATTR_RE.findall(tag)}
        key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
        if key and "content" in attrs and key.lower() not in out:
            out[key.lower()] = attrs["content"].strip()
    return out


FIELDS = ("articleBody", "headline", "articleSection", "image", "datePublished")


def _walk(obj, found, articles):
    if isinstance(obj, dict):
        kind = obj.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if any(isinstance(k, str) and ("Article" in k or k == "BlogPosting") for k in kinds):
            articles.append(obj)
        for k, v in obj.items():
            if k in FIELDS and k not in found and v:
                found[k] = v
            _walk(v, found, articles)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found, articles)


def _describes_homepage(obj, title):
    """True for data that calls the site's HOMEPAGE an article. Ekhon TV (30 Dec 2026) puts it on every page, dated
    2024-03-19 with the site's name as headline, so all its fresh news looked 2 years old and was thrown away.
    Both must hold: the entry points to the homepage, and its headline is not this page's headline."""
    if not isinstance(obj, dict) or not title:
        return False
    main, head = obj.get("mainEntityOfPage"), obj.get("headline")
    link = (main.get("@id") or main.get("url")) if isinstance(main, dict) else main
    if not isinstance(link, str) or not isinstance(head, str) or not head.strip():
        return False
    if not re.match(r"https?://[^/]+/?$", link.strip()):
        return False
    a, b = html.unescape(head).strip(), html.unescape(title).strip()
    return a[:20] not in b and b[:20] not in a


def _ldjson(page, title=""):
    found, articles = {}, []
    for block in LDJSON_RE.findall(page):
        try:
            data = json.loads(block.strip())
            if _describes_homepage(data, title):
                continue
            _walk(data, found, articles)
        except (ValueError, RecursionError):
            continue
    # Pages often also describe OTHER articles (related news, "most read") in the same data. When the page names
    # its own article, take the facts from that one only, so a related story's photo or date is never used.
    if articles:
        own = articles[0]
        found = {k: own[k] for k in FIELDS if own.get(k)}
    img = found.get("image")
    if isinstance(img, dict):
        img = img.get("url", "")
    elif isinstance(img, list):
        img = img[0] if img and isinstance(img[0], str) else (img[0].get("url", "") if img and isinstance(img[0], dict) else "")
    found["image"] = img if isinstance(img, str) else ""
    sec = found.get("articleSection")
    found["articleSection"] = sec[0] if isinstance(sec, list) and sec else (sec if isinstance(sec, str) else "")
    return found


class _ParaParser(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "aside", "header", "form", "noscript", "figcaption", "button"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_p = False
        self.buf = []
        self.paras = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag == "p" and not self.skip_depth:
            self.in_p, self.buf = True, []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag == "p" and self.in_p:
            self.in_p = False
            text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            if text:
                self.paras.append(text)

    def handle_data(self, data):
        if self.in_p and not self.skip_depth:
            self.buf.append(data)


BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
MONTHS = {
    "জানুয়ারি": 1, "জানুয়ারী": 1, "জানুয়ারি": 1, "ফেব্রুয়ারি": 2, "ফেব্রুয়ারী": 2, "ফেব্রুয়ারি": 2,
    "মার্চ": 3, "এপ্রিল": 4, "মে": 5, "জুন": 6, "জুলাই": 7, "আগস্ট": 8, "অগাস্ট": 8, "আগষ্ট": 8,
    "সেপ্টেম্বর": 9, "অক্টোবর": 10, "নভেম্বর": 11, "ডিসেম্বর": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONTH_ALT = "|".join(sorted((re.escape(m) for m in MONTHS), key=len, reverse=True))
# "০৮ অক্টোবর ২০২৬, ১১:০৪" / "24 November 2026 05:59 PM" / "২৪ নভেম্বর ২০২৬, ০৫:৫৯ পিএম"
TEXT_DATE_RE = re.compile(
    r"([0-9০-৯]{1,2})\s*(" + _MONTH_ALT + r")[,\s]+([0-9০-৯]{4})[,\s|]*(?:[^0-9০-৯<]{0,12})?"
    r"(?:([0-9০-৯]{1,2})\s*[:.]\s*([0-9০-৯]{2})\s*(am|pm|এএম|পিএম|এ\.এম|পি\.এম)?)?",
    re.I)
# "December 17, 2026, 08:51 PM" (month first; UNB writes its dates like this), used only after a publish label
MDY_DATE_RE = re.compile(
    r"(" + _MONTH_ALT + r")\s+([0-9০-৯]{1,2})(?:st|nd|rd|th)?,?\s+([0-9০-৯]{4})[,\s|]*"
    r"(?:([0-9০-৯]{1,2})\s*[:.]\s*([0-9০-৯]{2})\s*(am|pm|এএম|পিএম|এ\.এম|পি\.এম)?)?",
    re.I)
PUBLISHED_LABEL_RE = re.compile(r"(প্রকাশ|প্রকাশিত|প্রকাশের সময়|Published|Publish\b)", re.I)
TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)


def _text_date(page):
    """Publish date printed in the page text, for pages with no machine-readable date. Prefers a date that follows
    a "প্রকাশ" label; otherwise the first date with a time after the headline (<h1>). A date in the site's top bar is
    usually today's date, so dates before the headline are never used without the label."""
    # scripts and styles are not printed text: Khaborer Kagoj's JSON-LD "datePublished": "08:06 pm, 21 December 2026"
    # was taken as a "Published" label followed by a date without its time (12:00 instead of 20:06)
    page = SCRIPT_STYLE_RE.sub(" ", page)
    h1 = page.lower().find("<h1")
    text = html.unescape(TAG_RE.sub(" ", page))
    after = html.unescape(TAG_RE.sub(" ", page[h1:])) if h1 >= 0 else ""

    def build(m, month_first=False):
        try:
            d, mo = (m.group(2), m.group(1)) if month_first else (m.group(1), m.group(2))
            day, mon, year = int(d.translate(BN_DIGITS)), MONTHS[mo.lower()], int(m.group(3).translate(BN_DIGITS))
            hour = int(m.group(4).translate(BN_DIGITS)) if m.group(4) else 12
            minute = int(m.group(5).translate(BN_DIGITS)) if m.group(5) else 0
            half = (m.group(6) or "").lower().replace(".", "")
            if half in ("pm", "পিএম") and hour < 12:
                hour += 12
            elif half in ("am", "এএম") and hour == 12:
                hour = 0
            if not (2000 <= year <= 2100 and 1 <= day <= 31 and hour < 24 and minute < 60):
                return ""
            return f"{year:04d}-{mon:02d}-{day:02d}T{hour:02d}:{minute:02d}:00+06:00"
        except (KeyError, ValueError):
            return ""

    for lab in PUBLISHED_LABEL_RE.finditer(text):
        m = TEXT_DATE_RE.search(text, lab.end(), lab.end() + 80)
        if m and build(m):
            return build(m)
        m = MDY_DATE_RE.search(text, lab.end(), lab.end() + 80)  # "Publish- December 17, 2026, 08:51 PM" (UNB)
        if m and m.start() - lab.end() <= 5 and build(m, month_first=True):
            return build(m, month_first=True)
    for m in TEXT_DATE_RE.finditer(after[:6000]):
        if m.group(4) and build(m):  # with a time: an article's own date line, not a stray date in the text
            return build(m)
    return ""


def _readable_date(s):
    """True when the pipeline can read this date (ISO "2026-12-21T20:06:00+06:00" or e-mail style
    "Mon, 21 Dec 2026 20:06:00 +0600"), the two forms feeds.parse_date understands."""
    s = (s or "").strip()
    if not s:
        return False
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00"))
        return True
    except ValueError:
        pass
    try:
        email.utils.parsedate_to_datetime(s)
        return True
    except (TypeError, ValueError, IndexError):
        return False


def _clean_text(text):
    lines = []
    for line in re.split(r"\n+", text or ""):
        line = line.strip()
        if len(line) < 25 or any(j in line for j in JUNK_LINES):
            continue
        lines.append(line)
    return "\n".join(lines)


def extract(page):
    """Return dict(title, image, description, text, section, published). Empty strings when missing."""
    if not page:
        return dict(title="", image="", description="", text="", section="", published="")
    meta = _meta(page)
    ld = _ldjson(page, meta.get("og:title", ""))

    text = ""
    if trafilatura is not None:
        try:
            text = trafilatura.extract(page, include_comments=False, include_tables=False, favor_precision=True) or ""
        except Exception:  # noqa: BLE001 - never let one page stop the run
            text = ""
    if len(text) < 200 and isinstance(ld.get("articleBody"), str):
        text = html.unescape(re.sub(r"<[^>]+>", " ", ld["articleBody"]))
    if len(text) < 200:
        p = _ParaParser()
        try:
            p.feed(page)
        except Exception:  # noqa: BLE001
            pass
        text = "\n".join(p.paras)

    title = meta.get("og:title") or (ld.get("headline") if isinstance(ld.get("headline"), str) else "") or ""
    return dict(
        title=html.unescape(title).strip(),
        image=meta.get("og:image") or meta.get("twitter:image") or ld.get("image", ""),
        description=meta.get("og:description") or meta.get("description", ""),
        text=_clean_text(text),
        section=meta.get("article:section") or ld.get("articleSection", ""),
        published=_published(meta, ld, page),
    )


def _published(meta, ld, page):
    """The page's publish date: the machine-readable one if it can be read, else the one printed on the page.
    Khaborer Kagoj (21 Dec 2026) writes "datePublished": "08:06 pm, 21 December 2026, Mon", which nothing reads, so
    every link from its homepage counted as undated and was thrown away, although the page also prints
    "প্রকাশ: ২১ ডিসেম্বর ২০২৬, ০৮:০৬ পিএম"."""
    machine = meta.get("article:published_time") or meta.get("datepublished") \
        or (ld.get("datePublished") if isinstance(ld.get("datePublished"), str) else "") or ""
    if _readable_date(machine):
        return machine
    return _labelled_time(page) or _clock_date(page) or _text_date(page) or machine


def _labelled_time(page):
    """<time datetime="2026-12-30T11:22:26Z">Published: ...</time> (Ekhon TV). Only with a publish label inside,
    because pages also use <time> for other stories."""
    for m in re.finditer(r"<time\b[^>]*\bdatetime=[\"']([^\"']+)[\"'][^>]*>(.{0,200})", page, re.I | re.S):
        inside = TAG_RE.sub(" ", m.group(2).split("</time")[0]).strip()
        if PUBLISHED_LABEL_RE.match(inside) and _readable_date(m.group(1)):
            return m.group(1)
    return ""


def _clock_date(page):
    """Date after the page's only clock icon: "১ ঘণ্টা আগে" or "১৪ ডিসেম্বর, ২০২৬" (Protidiner Sangbad, 30 Dec 2026: it
    prints no "প্রকাশ" label, so all its news counted as undated and was thrown away). Only for pages with no <h1>
    headline and exactly one such icon, so another site's top-bar clock is never taken as an article's date."""
    page = SCRIPT_STYLE_RE.sub(" ", page)
    marks = [m.end() for m in re.finditer(r"<i\b[^>]*\bfa-clock[^>]*>", page, re.I)]
    if len(marks) != 1 or "<h1" in page.lower():
        return ""
    text = html.unescape(TAG_RE.sub(" ", page[marks[0]:marks[0] + 400])).replace("\xa0", " ").strip()
    ago = parse_ago(text)
    if ago:
        return ago.isoformat(timespec="seconds")
    m = TEXT_DATE_RE.match(text)
    return _text_date("প্রকাশ: " + m.group(0)) if m else ""
