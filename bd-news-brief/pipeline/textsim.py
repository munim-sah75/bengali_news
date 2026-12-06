"""Group headlines about the same event, using character 3-grams (works with Bangla word endings
such as ঢাকা / ঢাকায় / ঢাকার) weighted by how rare each piece is today."""
import math
import re
import unicodedata
from collections import Counter

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
TOKEN_RE = re.compile(r"[ঀ-৿]+|[a-z]+|\d+")
STOP = set("""
ও এবং বা না এ যে করে করা করল করলেন হয় হলো হল হলেন থেকে জন্য নিয়ে নিয়ে বলে সঙ্গে সাথে মধ্যে পর পরে আর কী কি কেন
এক একটি একজন তার তাঁর তাদের এই সেই এর ওই যা তবে আরও আরো শুরু চলছে বললেন দিলেন দিল হবে হচ্ছে হয়েছে হয়েছে নেই আছে
দেওয়া দেয়া নতুন আজ আজকের গতকাল কাল প্রতি সব সবাই বিষয়ে নিয়ে হাজার লাখ কোটি টাকা জন the a an of to in on for and
""".split())


def tokens(text):
    text = unicodedata.normalize("NFC", text or "").replace("‌", "").replace("‍", "")
    text = text.translate(BN_DIGITS).lower()
    return [t for t in TOKEN_RE.findall(text) if t not in STOP]


def features(text):
    c = Counter()
    for t in tokens(text):
        c["w:" + t] += 1
        if not t.isdigit() and len(t) >= 3:
            padded = f"_{t}_"
            for i in range(len(padded) - 2):
                c[padded[i:i + 3]] += 1
    return c


class Index:
    """IDF over today's headlines + cosine similarity."""

    def __init__(self, texts):
        self.n = max(1, len(texts))
        df = Counter()
        for t in texts:
            df.update(set(features(t)))
        self.df = df

    def vec(self, text):
        f = features(text)
        v = {}
        for k, tf in f.items():
            idf = math.log((self.n + 1) / (self.df.get(k, 0) + 1)) + 1
            weight = 2.0 if k.startswith("w:") else 1.0
            v[k] = (1 + math.log(tf)) * idf * weight
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {k: x / norm for k, x in v.items()}


def cosine(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(k, 0.0) for k, x in a.items())


def add_into(centroid, v):
    for k, x in v.items():
        centroid[k] = centroid.get(k, 0.0) + x


def normalized(c):
    norm = math.sqrt(sum(x * x for x in c.values())) or 1.0
    return {k: x / norm for k, x in c.items()}
