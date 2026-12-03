"""Free Google Translate endpoint (no key). Used for Korean (or other non-English) pages."""
import re
import time
import requests

URL = "https://translate.googleapis.com/translate_a/single"
RE_HANGUL = re.compile(r"[\uac00-\ud7a3]")


def needs_translation(text):
    return len(RE_HANGUL.findall(text or "")) >= 3


def _chunks(text, size=1500):
    paras = text.split("\n")
    buf = ""
    for p in paras:
        while len(p) > size:
            cut = p.rfind(" ", 0, size)
            cut = cut if cut > 200 else size
            if buf:
                yield buf
                buf = ""
            yield p[:cut]
            p = p[cut:]
        if len(buf) + len(p) + 1 > size and buf:
            yield buf
            buf = ""
        buf = (buf + "\n" + p) if buf else p
    if buf:
        yield buf


def translate(text, target="en"):
    if not text:
        return text
    out = []
    for ch in _chunks(text):
        if not ch.strip():
            out.append(ch)
            continue
        r = requests.get(URL, params={"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": ch},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        out.append("".join(seg[0] for seg in data[0] if seg and seg[0]))
        time.sleep(0.3)
    return "\n".join(out)
