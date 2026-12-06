"""Offline end-to-end test: fake feeds + fake AI, two runs (the second one incremental).

Run from the project folder:  python tests/test_offline.py
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
OUT = os.path.join(HERE, "out")


def ts(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def rfc(hours_ago):
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%a, %d %b %Y %H:%M:%S +0000")


def sitemap(items):
    rows = []
    for url, title, h, img in items:
        rows.append(f"""<url><loc>{url}</loc>
<image:image><image:loc>{img}</image:loc><image:caption>ছবির ক্যাপশন</image:caption></image:image>
<news:news><news:publication><news:name>X</news:name><news:language>bn</news:language></news:publication>
<news:publication_date>{ts(h)}</news:publication_date><news:title>{title}</news:title></news:news></url>""")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9" '
            'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">' + "".join(rows) + "</urlset>")


def rss(items):
    rows = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{rfc(h)}</pubDate>"
                   f"<description>&lt;img src=\"{img}\"&gt; বিবরণ &nbsp; এখানে</description></item>"
                   for u, t, h, img in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>{rows}</channel></rss>'


def page(title, img, body):
    ld = json.dumps({"@type": "NewsArticle", "headline": title, "articleBody": body, "image": {"url": img}},
                    ensure_ascii=False)
    return (f'<html><head><meta property="og:title" content="{title}"><meta property="og:image" content="{img}">'
            f'<script type="application/ld+json">{ld}</script></head><body><nav><p>মেনু মেনু মেনু মেনু মেনু মেনু মেনু মেনু</p></nav>'
            f'<article><p>{body}</p><p>আরও পড়ুন: অন্য খবর অন্য খবর অন্য খবর</p></article></body></html>')


BODY_ACC = ("রাজধানীর মিরপুর-১০ নম্বর গোলচত্বরে আজ সকালে দ্রুতগতির একটি বাসের চাপায় দুই পথচারী নিহত হয়েছেন। "
            "পুলিশ জানায়, চালককে আটক করা হয়েছে এবং বাসটি জব্দ করা হয়েছে। নিহতদের পরিচয় শনাক্তের কাজ চলছে।")
BODY_CRI = ("চট্টগ্রাম টেস্টে জিম্বাবুয়েকে ৮ উইকেটে হারিয়েছে বাংলাদেশ। এই জয়ে দুই ম্যাচের সিরিজ ২-০ ব্যবধানে "
            "জিতে নিল স্বাগতিকেরা। ম্যাচসেরা হয়েছেন বাংলাদেশের এক স্পিনার, যিনি দুই ইনিংসে নয় উইকেট নেন।")


def build_fixtures(second_run=False):
    shutil.rmtree(FIX, ignore_errors=True)
    os.makedirs(FIX)
    files = {}

    def put(url, text):
        name = f"f{len(files)}.txt"
        with open(os.path.join(FIX, name), "w", encoding="utf-8") as f:
            f.write(text)
        files[url] = name

    img = "https://images.example.com/{}.jpg"
    pa = [("https://www.prothomalo.com/bangladesh/acc1", "রাজধানীর মিরপুরে বাসচাপায় দুই পথচারী নিহত", 3, img.format("pa1")),
          ("https://www.prothomalo.com/sports/cricket/cri1", "চট্টগ্রাম টেস্টে জিম্বাবুয়েকে ৮ উইকেটে হারাল বাংলাদেশ", 5, img.format("pa2")),
          ("https://www.prothomalo.com/opinion/col1", "মতামত: আমাদের সড়ক কবে নিরাপদ হবে", 4, img.format("pa3")),
          ("https://www.prothomalo.com/lifestyle/ras1", "আজকের রাশিফল", 2, img.format("pa4"))]
    ju = [("https://www.jugantor.com/national/acc2", "মিরপুরে বাসের চাপায় প্রাণ গেল দুজনের", 2, img.format("ju1")),
          ("https://www.jugantor.com/sports/cri2", "জিম্বাবুয়েকে হারিয়ে সিরিজ জিতল বাংলাদেশ", 4, img.format("ju2")),
          ("https://www.jugantor.com/national/flood", "সিলেটে বন্যা পরিস্থিতির অবনতি, পানিবন্দি লাখো মানুষ", 6, img.format("ju3"))]
    jg = [("https://www.jagonews24.com/national/acc3", "ঢাকার মিরপুরে সড়ক দুর্ঘটনায় দুই পথচারীর মৃত্যু", 2.5, img.format("jg1")),
          ("https://www.jagonews24.com/sports/cri3", "চট্টগ্রামে জিম্বাবুয়ের বিপক্ষে বাংলাদেশের ৮ উইকেটের জয়", 4.5, img.format("jg2")),
          ("https://www.jagonews24.com/old/old1", "অনেক পুরোনো খবর", 80, img.format("old"))]
    if second_run:
        jg.append(("https://www.jagonews24.com/national/flood2", "সিলেটে বন্যায় পানিবন্দি লাখো মানুষ, বাড়ছে দুর্ভোগ", 1, img.format("jg3")))

    put("https://www.prothomalo.com/robots.txt", "User-agent: *\nDisallow: /api/\nSitemap: https://www.prothomalo.com/news_sitemap.xml\n")
    put("https://www.prothomalo.com/news_sitemap.xml", sitemap(pa))
    put("https://www.jugantor.com/robots.txt", "User-agent: *\nSitemap: https://www.jugantor.com/sitemap.xml\n")
    put("https://www.jugantor.com/", '<html><head><link rel="alternate" type="application/rss+xml" href="/feed/rss.xml"></head></html>')
    put("https://www.jugantor.com/feed/rss.xml", rss(ju))
    put("https://www.jagonews24.com/rss/rss.xml", rss(jg))
    for u, t, h, im in pa + ju + jg:
        body = BODY_ACC if "acc" in u else BODY_CRI if "cri" in u else "সিলেট অঞ্চলে টানা বৃষ্টিতে নদীর পানি বেড়ে বন্যা পরিস্থিতির অবনতি হয়েছে। লাখো মানুষ পানিবন্দি।"
        put(u, page(t, im, body))
    with open(os.path.join(FIX, "index.json"), "w", encoding="utf-8") as f:
        json.dump(files, f, ensure_ascii=False)


def run(state_in):
    env = dict(os.environ, FIXTURE_DIR=FIX, MIN_REQUEST_INTERVAL="0")
    cmd = [sys.executable, "-m", "pipeline.run", "--out", OUT, "--mock", "--state-in", state_in]
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    print(r.stdout, r.stderr)
    assert r.returncode == 0, "pipeline failed"
    with open(os.path.join(OUT, "news.json"), encoding="utf-8") as f:
        return json.load(f)


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    build_fixtures()
    news = run(os.path.join(OUT, "nostate.json"))
    heads = {s["id"]: s for s in news["stories"]}
    print("RUN 1 stories:", [(s["category"], s["coverage"], s["sources"][0]["title"]) for s in news["stories"]])
    acc = [s for s in news["stories"] if any("মিরপুর" in x["title"] for x in s["sources"])]
    cri = [s for s in news["stories"] if any("জিম্বাবুয়ে" in x["title"] for x in s["sources"])]
    assert len(acc) == 1 and acc[0]["coverage"] == 3, "accident should be ONE story from 3 outlets"
    assert len(cri) == 1 and cri[0]["coverage"] == 3 and cri[0]["category"] == "sports", "cricket should be one sports story"
    assert not any("রাশিফল" in x["title"] for s in news["stories"] for x in s["sources"]), "horoscope must be dropped"
    assert not any("/opinion/" in x["url"] for s in news["stories"] for x in s["sources"]), "opinion must be skipped"
    assert not any("পুরোনো" in x["title"] for s in news["stories"] for x in s["sources"]), "old news must be skipped"
    for s in news["stories"]:
        assert s["image"] and s["image"]["credit"].startswith("ছবি: "), "every story needs an image credit"
        assert s["sources"][0]["url"].startswith("https://")

    shutil.copy(os.path.join(OUT, "state.json"), os.path.join(OUT, "prev_state.json"))
    build_fixtures(second_run=True)
    news2 = run(os.path.join(OUT, "prev_state.json"))
    flood = [s for s in news2["stories"] if any("সিলেট" in x["title"] for x in s["sources"])]
    print("RUN 2 flood:", [(s["coverage"], [x["name"] for x in s["sources"]]) for s in flood])
    assert len(flood) == 1 and flood[0]["coverage"] == 2, "new flood report should join the existing flood story"
    assert len(news2["stories"]) == len(news["stories"]), "no duplicate stories on the second run"
    print("\nALL CHECKS PASSED")


if __name__ == "__main__":
    main()
