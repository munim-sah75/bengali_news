"""Pull the headline, photo and main text out of an article page."""
import html
import json
import re
from html.parser import HTMLParser

try:
    import trafilatura  # better text extraction; optional
except ImportError:  # pragma: no cover
    trafilatura = None

META_RE = re.compile(r"<meta\s+[^>]*>", re.I)
ATTR_RE = re.compile(r"([a-zA-Z:_-]+)\s*=\s*(\"[^\"]*\"|'[^']*')")
LDJSON_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.I | re.S)
JUNK_LINES = ("আরও পড়ুন", "আরও পড়ুন", "আরো পড়ুন", "আরো পড়ুন", "বিজ্ঞাপন", "সংশ্লিষ্ট খবর",
              "ফেসবুক পেজে", "ইউটিউব চ্যানেল", "গুগল নিউজ", "Read more", "Advertisement")


def _meta(page):
    out = {}
    for tag in META_RE.findall(page):
        attrs = {k.lower(): html.unescape(v[1:-1]) for k, v in ATTR_RE.findall(tag)}
        key = attrs.get("property") or attrs.get("name") or attrs.get("itemprop")
        if key and "content" in attrs and key.lower() not in out:
            out[key.lower()] = attrs["content"].strip()
    return out


def _walk(obj, found):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("articleBody", "headline", "articleSection", "image", "datePublished") and k not in found and v:
                found[k] = v
            _walk(v, found)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found)


def _ldjson(page):
    found = {}
    for block in LDJSON_RE.findall(page):
        try:
            _walk(json.loads(block.strip()), found)
        except (ValueError, RecursionError):
            continue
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
    ld = _ldjson(page)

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
        published=meta.get("article:published_time") or meta.get("datepublished")
        or (ld.get("datePublished") if isinstance(ld.get("datePublished"), str) else "") or "",
    )
