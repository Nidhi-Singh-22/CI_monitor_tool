"""Keyword rules -> News tags, Region, MOA, Indication, Therapeutic area, Companies, Notes."""
import re
from urllib.parse import urlparse

_cache = {}


def _rx(kw):
    if kw not in _cache:
        letters = re.sub(r"[^A-Za-z]", "", kw)
        flags = 0 if (letters and letters.isupper() and len(letters) <= 6) else re.I
        _cache[kw] = re.compile(r"(?<![A-Za-z0-9])" + re.escape(kw) + r"(?![A-Za-z0-9])", flags)
    return _cache[kw]


def _has(text, kws):
    return any(_rx(k).search(text) for k in kws if k)


def _root(host):
    parts = host.lower().split(":")[0].split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "or", "ac", "go") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _spans(text, phrases):
    hits = []
    for ph in phrases:
        for m in _rx(ph).finditer(text):
            hits.append((m.start(), m.end(), ph))
    # drop matches that sit inside a longer match (e.g. "cancer" inside "ovarian cancer")
    keep = []
    for h in sorted(hits, key=lambda x: -(x[1] - x[0])):
        if not any(k[0] <= h[0] and h[1] <= k[1] for k in keep):
            keep.append(h)
    return sorted(keep)


def _sentences(text):
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(])", text)
    out = []
    for p in parts:
        if out and re.search(r"\b(Inc|Ltd|Co|Corp|Dr|No|U\.S|e\.g|i\.e|vs|Ph|St|Jr|Mr|Ms|approx)\.$", out[-1]):
            out[-1] += " " + p
        else:
            out.append(p)
    return [s.strip() for s in out if s.strip()]


RE_LEAD = re.compile(
    r"^.{0,160}?(?:\(\s*(?:GLOBE ?NEWSWIRE|BUSINESS ?WIRE|PR ?Newswire|PRNewswire|ACCESS ?WIRE|ACCESS Newswire)\s*\)\s*[-–—]+\s*"
    r"|\d{4}\s*[-–—]+\s*|\d{4}\s*/[A-Za-z ]+/\s*[-–—]*\s*)", re.I)


def make_notes(item):
    typ = item.get("type", "News")
    body = item.get("commentary") or ""
    if typ == "News" and body:
        first = body.split("\n\n")
        text = " ".join(first[:4])
        text = RE_LEAD.sub("", text, count=1)
        sents = _sentences(text)
        note = ""
        for s in sents:
            if len(note) + len(s) > 480 and note:
                break
            note = (note + " " + s).strip()
            if len(note) > 220 and note.count(".") >= 2:
                break
        return note[:600]
    date = item.get("date", "")
    try:
        import datetime as _dt
        date = _dt.date.fromisoformat(date).strftime("%d %b %Y")
    except Exception:
        pass
    who = item.get("company_name", "")
    if typ == "SEC filing":
        return f"{who} filed \"{item['title']}\" on {date}."
    if typ == "Financial results":
        return f"{who} posted financial results material \"{item['title']}\" on {date}."
    if typ == "Publication":
        return f"{who} posted the publication/poster \"{item['title']}\" on {date}."
    if typ == "Presentation":
        return f"{who} posted \"{item['title']}\" on {date}."
    return item["title"]


def analyze(item, company, rules, translated=False):
    """Fills tags/region/moa/indication/ta/companies/notes on the item dict."""
    title = item.get("title", "")
    body = item.get("body_text") or item.get("commentary") or ""
    lead = body[:1800]
    focus = title + "\n" + lead
    wide = title + "\n" + body[:6000]

    tags = []
    for tag, kws in rules.get("tags", {}).items():
        if kws and _has(focus, kws):
            tags.append(tag)
    typ = item.get("type")
    if typ == "Financial results" and "Financial/Earnings" not in tags:
        tags.append("Financial/Earnings")
    if typ == "Publication" and "Conference/Publication" not in tags:
        tags.append("Conference/Publication")
    if typ == "SEC filing" and re.search(r"\b10-[QK]\b", title) and "Financial/Earnings" not in tags:
        tags.append("Financial/Earnings")
    # third-party source: the link is not on the company's own domain
    comp_roots = {_root(urlparse(s["url"]).netloc) for s in company.get("sources", []) if s.get("url")}
    if item.get("url") and _root(urlparse(item["url"]).netloc) not in comp_roots:
        tags.append("Third party source")
    if translated:
        tags.append("Use of Google Translate")
    if not [t for t in tags if t not in ("Third party source", "Use of Google Translate")]:
        tags.insert(0, "Others")

    regions = [r for r, kws in rules.get("regions", {}).items() if _has(focus, kws)]
    if not regions:
        regions = [company.get("region") or "Global"]

    # indications + therapeutic area
    dis = rules.get("diseases", {})
    mods = rules.get("indication_modifiers", [])
    inds, tas = [], []
    for s, e, ph in _spans(wide, list(dis)):
        before = wide[max(0, s - 45):s]
        mod = [m for m in mods if re.search(r"(?<![A-Za-z])" + re.escape(m) + r"[\s,]*$", before, re.I)]
        label = (" ".join(mod[-1:]) + " " + wide[s:e]).strip()
        low = label.lower()
        if any(low in i.lower() for i in inds):
            pass
        else:
            inds = [i for i in inds if i.lower() not in low] + [label]
        if dis[ph] not in tas:
            tas.append(dis[ph])
        if len(inds) >= 3:
            break

    # MOA: known drug list first, then "a/an ... inhibitor"-style phrases
    moas = []
    for drug, moa in rules.get("drugs", {}).items():
        if _rx(drug).search(wide):
            v = f"{drug}: {moa}"
            if moa not in " ".join(moas):
                moas.append(v)
    if not moas:
        words = "|".join(re.escape(w) for w in sorted(rules.get("moa_words", []), key=len, reverse=True))
        if words:
            m = re.search(r"\b(?:an?|the)\s+((?:[A-Za-z0-9β\-/]+\s){0,4}?(?:" + words + r"))\b", focus)
            if m:
                phrase = re.sub(r"^(novel|potential|investigational|first-in-class|best-in-class|oral|"
                                r"once-daily|proprietary|leading|potent|differentiated|new)\s+", "",
                                m.group(1), flags=re.I)
                moas.append(phrase)

    comps = [company["name"]]
    if "M&A/Partnership/Licensing" in tags:
        own = company["name"].split()[0].lower()
        for pc in rules.get("partner_companies", []):
            if pc.lower().startswith(own):
                continue
            if _rx(pc).search(focus) and pc not in comps:
                comps.append(pc)

    item.update({
        "tags": tags, "region": "; ".join(dict.fromkeys(regions)),
        "moa": "; ".join(moas[:3]), "indication": "; ".join(inds),
        "ta": "; ".join(tas), "companies": "; ".join(comps),
    })
    item["notes"] = make_notes(item)
    return item
