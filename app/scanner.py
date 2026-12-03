"""Finds dated news/presentation/filing items on company listing pages, following pagination."""
import re
import time
import hashlib
import datetime as dt
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ko;q=0.8,it;q=0.7",
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)

DOC_TYPES = {"Presentation", "SEC filing", "Publication", "Financial results"}


def fetch(url, timeout=40):
    r = SESSION.get(url, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r


# ---------------------------------------------------------------- dates
MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
    # Italian
    "gennaio": 1, "gen": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "mag": 5,
    "giugno": 6, "giu": 6, "luglio": 7, "lug": 7, "agosto": 8, "ago": 8, "settembre": 9,
    "set": 9, "ottobre": 10, "ott": 10, "novembre": 11, "dicembre": 12, "dic": 12,
}
_MON = "|".join(sorted(MONTHS, key=len, reverse=True))
RE_MDY = re.compile(rf"\b({_MON})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
RE_DMY_TXT = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MON})\.?,?\s+(\d{{4}})\b", re.I)
RE_YMD = re.compile(r"\b((?:19|20)\d{2})\s*[-./]\s*(\d{1,2})\s*[-./]\s*(\d{1,2})\b")
RE_KO = re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일")
RE_NUM = re.compile(r"\b(\d{1,2})[-./](\d{1,2})[-./]((?:19|20)\d{2})\b")
RE_URLDATE = re.compile(r"/((?:19|20)\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)")


def _mk(y, m, d):
    try:
        y, m, d = int(y), int(m), int(d)
        if 1990 <= y <= 2100:
            return dt.date(y, m, d)
    except (ValueError, TypeError):
        pass
    return None


def find_dates(text, order="MDY"):
    """All dates in text as (position, date), in reading order."""
    found = []
    if not text:
        return found
    for m in RE_MDY.finditer(text):
        found.append((m.start(), _mk(m.group(3), MONTHS[m.group(1).lower()], m.group(2))))
    for m in RE_DMY_TXT.finditer(text):
        found.append((m.start(), _mk(m.group(3), MONTHS[m.group(2).lower()], m.group(1))))
    for m in RE_YMD.finditer(text):
        found.append((m.start(), _mk(m.group(1), m.group(2), m.group(3))))
    for m in RE_KO.finditer(text):
        found.append((m.start(), _mk(m.group(1), m.group(2), m.group(3))))
    for m in RE_NUM.finditer(text):
        a, b, y = m.group(1), m.group(2), m.group(3)
        d = _mk(y, b, a) if order == "DMY" else _mk(y, a, b)
        found.append((m.start(), d))
    found = [(p, d) for p, d in found if d]
    found.sort(key=lambda x: x[0])
    return found


def parse_date(text, order="MDY"):
    f = find_dates(text, order)
    return f[0][1] if f else None


def date_from_url(url):
    m = RE_URLDATE.search(urlparse(url).path)
    return _mk(*m.groups()) if m else None


# ---------------------------------------------------------------- listing pages
GENERIC = {
    "read more", "learn more", "more", "view", "details", "download", "pdf", "html", "webcast",
    "presentation", "view presentation", "view webcast", "click here", "here", "continue reading",
    "press release", "link", "rtf", "xls", "xlsx", "xbrl", "zip", "audio", "slides", "replay",
    "event details", "see more", "read", "open", "view pdf", "download pdf", "view all",
    "watch", "listen", "transcript", "materials", "supplemental materials", "add to calendar",
    "자세히", "자세히 보기", "더보기", "다운로드", "보기", "leggi", "leggi di più", "scopri di più",
    "approfondisci", "continua", "vai",
}
NEXT_WORDS = {"next", "next ›", "next »", "›", "»", ">", "next page", "older", "older posts",
              "older entries", "다음", "다음 페이지", "successivo", "successiva", "avanti",
              "next>", "→", "pagina successiva", "next →", "›› next"}
PAGE_PARAMS = ["page", "pageNo", "pageIndex", "cpage", "currentPage", "pg", "paged", "p"]


def _clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def is_generic(text):
    t = _clean(text).lower().strip(" ›»>→:-")
    return (not t) or t in GENERIC or len(t) < 12


def _looks_pdf(link):
    u = link["url"].lower()
    a = link["a"]
    meta = " ".join([link["text"].lower(), (a.get("title") or "").lower(),
                     " ".join(a.get("class") or []).lower(), (a.get("type") or "").lower()])
    return u.endswith(".pdf") or ".pdf?" in u or "static-files" in u or "pdf" in meta


def _strip_dates(text, order, everywhere=False):
    out = _clean(text)
    for rx in (RE_MDY, RE_DMY_TXT, RE_YMD, RE_KO, RE_NUM):
        if everywhere:
            out = rx.sub(" ", out)
        else:
            out = re.sub(r"^\s*(?:" + rx.pattern + r")[\s|:–—-]*", "", out, flags=rx.flags)
            out = re.sub(r"[\s|:–—-]*(?:" + rx.pattern + r")\s*$", "", out, flags=rx.flags)
    return _clean(out).strip(" |-–—:,")


def _title_from_node(node, order):
    cand = node.find(class_=re.compile(r"title|headline|heading", re.I))
    if cand:
        t = _strip_dates(_clean(cand.get_text(" ")), order)
        if len(t) >= 5:
            return t
    for tag in ("h1", "h2", "h3", "h4", "h5", "h6", "strong", "b"):
        h = node.find(tag)
        if h:
            t = _strip_dates(_clean(h.get_text(" ")), order)
            if len(t) >= 5:
                return t
    if node.name == "tr":
        cells = [_strip_dates(_clean(td.get_text(" ")), order) for td in node.find_all(["td", "th"])]
        cells = [c for c in cells if c and not is_generic_cell(c) and _strip_dates(c, order, True)]
        if cells:
            return " – ".join(cells)[:250]
    return _strip_dates(_clean(node.get_text(" ")), order)[:250]


FILE_WORDS = {"pdf", "html", "htm", "rtf", "xls", "xlsx", "xbrl", "zip", "download", "view", "doc", "docx"}


def is_generic_cell(c):
    words = re.findall(r"\w+", c.lower())
    return c.lower() in GENERIC or (words and all(w in FILE_WORDS for w in words))


def _find_next(soup, base_url, page_no):
    """Returns (next_url or None, javascript_paging_detected)."""
    js = False
    anchors = soup.find_all("a")
    for a in anchors:
        rel = [r.lower() for r in (a.get("rel") or [])]
        href = (a.get("href") or "").strip()
        if "next" in rel:
            if href and not href.lower().startswith("javascript"):
                return urljoin(base_url, href), js
            js = True
    for a in anchors:
        href = (a.get("href") or "").strip()
        txt = _clean(a.get_text(" ")).lower()
        lab = ((a.get("aria-label") or "") + " " + (a.get("title") or "")).lower()
        cls = " ".join(a.get("class") or []).lower()
        pcls = " ".join(a.parent.get("class") or []).lower() if a.parent else ""
        if txt in NEXT_WORDS or "next" in lab or "다음" in lab or "next" in cls.split() \
                or re.search(r"\bnext\b", cls) or re.search(r"\bnext\b", pcls):
            if href and not href.lower().startswith(("javascript", "#")):
                u = urljoin(base_url, href)
                if u != base_url:
                    return u, js
            else:
                js = True
    target = str(page_no + 1)
    for a in anchors:
        if _clean(a.get_text(" ")) == target:
            href = (a.get("href") or "").strip()
            if href and not href.lower().startswith(("javascript", "#")):
                return urljoin(base_url, href), js
            js = True
    return None, js


def guess_page_urls(first_url, page_no):
    """Candidate URLs for page N when the site gives no usable 'next' link."""
    p = urlparse(first_url)
    q = parse_qs(p.query)
    cands = []
    for name in PAGE_PARAMS:
        if name in q:
            q2 = dict(q)
            q2[name] = [str(page_no)]
            cands.append(urlunparse(p._replace(query=urlencode(q2, doseq=True))))
            return cands
    if re.search(r"/page/\d+/?$", p.path):
        return [urlunparse(p._replace(path=re.sub(r"/page/\d+/?$", f"/page/{page_no}/", p.path)))]
    for name in ("page", "pageIndex", "pageNo", "cpage"):
        q2 = dict(q)
        q2[name] = [str(page_no)]
        cands.append(urlunparse(p._replace(query=urlencode(q2, doseq=True))))
    if p.path.endswith("/") or "." not in p.path.rsplit("/", 1)[-1]:
        cands.append(urlunparse(p._replace(path=p.path.rstrip("/") + f"/page/{page_no}/")))
    return cands


def parse_listing(html, base_url, source_type="News", order="MDY", page_no=1):
    """Returns (items, next_url, js_paging)."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "template", "svg"]):
        t.decompose()
    next_url, js = _find_next(soup, base_url, page_no)
    for t in soup.find_all(["header", "footer", "nav"]):
        t.decompose()

    containers, order_keys = {}, []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = urljoin(base_url, href).split("#")[0]
        if url.rstrip("/") == base_url.rstrip("/"):
            continue
        text = _clean(a.get_text(" ")) or _clean(a.get("title") or a.get("aria-label") or "")
        if re.fullmatch(r"[\d\s›»<>‹«|.\-]*", text or "x"):
            continue
        node, found, title_date = a, None, None
        for _ in range(7):
            node = node.parent
            if node is None or node.name in ("body", "html", "[document]"):
                break
            t = _clean(node.get_text(" "))
            if len(t) > 3000:
                break
            title_links = {x["href"] for x in node.find_all("a", href=True)
                           if len(_clean(x.get_text(" "))) >= 25 and not is_generic(x.get_text(" "))}
            if len(title_links) > 1:
                break  # this element holds several items -> went too far up
            dates = find_dates(t.replace(text, " ") if len(text) >= 12 else t, order)
            if title_date is None:
                td_ = find_dates(text, order)
                title_date = td_[0][1] if td_ else False
            if not dates:
                tm = node.find("time")
                if tm and tm.get("datetime"):
                    d = parse_date(tm["datetime"], order)
                    dates = [(0, d)] if d else []
            if dates:
                if len({d for _, d in dates}) > 2:
                    break
                found = (node, dates[0][1])
                break
        if not found:
            d = date_from_url(url) or title_date
            if not d:
                continue
            found = (a.parent or a, d)
        node, d = found
        key = id(node)
        if key not in containers:
            containers[key] = {"node": node, "date": d, "links": []}
            order_keys.append(key)
        containers[key]["links"].append({"url": url, "text": text, "a": a})

    items, seen = [], set()
    for key in order_keys:
        c = containers[key]
        links = c["links"]
        tlinks = [l for l in links if not is_generic(l["text"])]
        if tlinks:
            best = max(tlinks, key=lambda l: len(l["text"]))
            title = _strip_dates(best["text"], order) or best["text"]
        else:
            best = None
            title = _title_from_node(c["node"], order)
        if source_type in DOC_TYPES and c["node"].name == "tr":
            title = _title_from_node(c["node"], order) or title
        pdfs = [l for l in links if _looks_pdf(l)]
        if source_type in DOC_TYPES and pdfs:
            url = pdfs[0]["url"]
        elif best:
            url = best["url"]
        else:
            url = links[0]["url"]
        title = _clean(title)[:400]
        if len(title) < 4 or url in seen:
            continue
        seen.add(url)
        items.append({"title": title, "url": url, "date": c["date"],
                      "pdf_url": pdfs[0]["url"] if pdfs else ""})
    return items, next_url, js


# ---------------------------------------------------------------- scanning
def item_id(url):
    return hashlib.md5(url.encode("utf-8")).hexdigest()[:12]


def scan_source(company, src, start, end, log, max_pages=20):
    first = src["url"].strip()
    order = src.get("date_order") or company.get("date_order") or "MDY"
    stype = src.get("type") or "News"
    url, page_no = first, 1
    visited, seen_urls, out = set(), set(), []
    good_param_url = None

    while url and page_no <= max_pages and url not in visited:
        visited.add(url)
        try:
            r = fetch(url)
        except Exception as e:  # noqa
            log(f"    could not open page {page_no}: {e}")
            break
        ctype = r.headers.get("content-type", "")
        if "html" not in ctype and "xml" not in ctype and ctype:
            log(f"    page is not a web page ({ctype}); skipped")
            break
        items, nxt, js = parse_listing(r.text, r.url, stype, order, page_no)
        new = [i for i in items if i["url"] not in seen_urls]
        if page_no == 1 and not items:
            log("    no dated items found on this page. The site may load its list with "
                "JavaScript, or show dates in an unusual format. Use 'Test' on the Companies tab.")
            break
        if not new:
            break
        for i in new:
            seen_urls.add(i["url"])
        hits = [i for i in new if start <= i["date"] <= end]
        out.extend(hits)
        log(f"    page {page_no}: {len(new)} items, {len(hits)} in date range")
        if min(i["date"] for i in new) < start:
            break  # lists run newest-first, so later pages are all older than the window

        page_no += 1
        if nxt:
            url = nxt
        elif good_param_url:
            url = good_param_url(page_no)
        else:
            # try to guess the URL for the next page
            url = None
            for cand in guess_page_urls(first, page_no):
                if cand in visited:
                    continue
                try:
                    r2 = fetch(cand)
                    items2, _, _ = parse_listing(r2.text, r2.url, stype, order, page_no)
                except Exception:
                    continue
                if any(i["url"] not in seen_urls for i in items2):
                    url = cand
                    pattern = cand

                    def _builder(n, pattern=pattern, cur=page_no):
                        return pattern.replace(f"={cur}", f"={n}").replace(f"/page/{cur}/", f"/page/{n}/")
                    good_param_url = _builder
                    break
        time.sleep(0.6)

    if page_no > max_pages:
        log(f"    stopped after {max_pages} pages (limit set on the Companies tab)")
    for i in out:
        i["source_page"] = first
        i["type"] = stype
    return out


def test_source(src, order="MDY"):
    """Quick check used by the Companies tab: what does the first page yield?"""
    r = fetch(src["url"])
    items, nxt, js = parse_listing(r.text, r.url, src.get("type", "News"),
                                   src.get("date_order") or order, 1)
    return {"count": len(items),
            "sample": [{"date": i["date"].isoformat(), "title": i["title"], "url": i["url"]}
                       for i in items[:8]],
            "next_page": nxt or ("JavaScript paging (will try to guess)" if js else "none found")}


DISCOVER_WORDS = {
    "News": ["press", "news", "release", "media", "보도", "뉴스", "notizie", "comunicati"],
    "Presentation": ["presentation", "events", "event", "webcast", "ir event", "발표", "행사", "eventi"],
    "SEC filing": ["sec filing", "sec-filings", "filings", "공시"],
    "Financial results": ["financial", "quarterly", "earnings", "annual report", "실적", "재무"],
    "Publication": ["publication", "posters", "scientific", "journal", "pubblicazioni"],
}


def discover_pages(home_url):
    r = fetch(home_url)
    soup = BeautifulSoup(r.text, "html.parser")
    host = urlparse(r.url).netloc.split(":")[0]
    root = ".".join(host.split(".")[-2:])
    found, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(("javascript", "mailto", "#", "tel")):
            continue
        url = urljoin(r.url, href).split("#")[0]
        if root not in urlparse(url).netloc or url in seen:
            continue
        text = _clean(a.get_text(" "))
        hay = (text + " " + url).lower()
        for typ, words in DISCOVER_WORDS.items():
            if any(w in hay for w in words):
                seen.add(url)
                found.append({"url": url, "text": text[:80] or url, "type": typ})
                break
    return found[:40]


def guess_type(url):
    u = url.lower()
    if "sec" in u and "fil" in u:
        return "SEC filing"
    if any(w in u for w in ("presentation", "event", "webcast")):
        return "Presentation"
    if any(w in u for w in ("publication", "poster", "scientific")):
        return "Publication"
    if any(w in u for w in ("financial", "quarterly", "earning", "result")):
        return "Financial results"
    return "News"
