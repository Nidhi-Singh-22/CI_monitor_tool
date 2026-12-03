"""Reads a single press release / item page and pulls out the clean news text."""
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup

from scanner import fetch, _clean

WIRES = r"(GLOBE ?NEWSWIRE|BUSINESS ?WIRE|PR ?NEWSWIRE|PRNewswire|ACCESS ?WIRE|ACCESS Newswire|Accesswire|MARKETWIRED|EQS[- ]News|Newsfile)"
RE_WIRE = re.compile(WIRES, re.I)
RE_DATELINE = re.compile(
    r"^[A-Z][A-Za-zÀ-ÿ.'\- ]{2,40},(?:\s*[A-Za-z.' ]{2,25},)?\s*(?:\(?[A-Za-z]{3,9}\.?\s+\d{1,2},\s+\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})")
RE_END = re.compile(
    r"^(About\s+[A-Z\w]|About the\s|Forward[- ]?Looking Statements?|Cautionary (Note|Statement)|"
    r"Safe Harbor|Contacts?\s*:?$|Investor (Relations )?Contacts?|Media (Relations )?Contacts?|"
    r"Investor and Media Contacts?|Source:|###|Disclaimer|Note to editors|"
    r"Chi è\s|Informazioni su\s)", re.I)
BLOCK_TAGS = ["p", "h2", "h3", "h4", "h5", "li", "tr", "pre", "blockquote"]


def _ptext_len(node):
    return sum(len(_clean(p.get_text(" "))) for p in node.find_all("p"))


def _link_density(node):
    total = len(_clean(node.get_text(" "))) or 1
    links = sum(len(_clean(a.get_text(" "))) for a in node.find_all("a"))
    return links / total


def _main_node(soup):
    scores = {}
    nodes = {}
    for p in soup.find_all("p"):
        n = len(_clean(p.get_text(" ")))
        if n < 40:
            continue
        par = p.parent
        if par is not None:
            scores[id(par)] = scores.get(id(par), 0) + n
            nodes[id(par)] = par
            gp = par.parent
            if gp is not None:
                scores[id(gp)] = scores.get(id(gp), 0) + n / 2
                nodes[id(gp)] = gp
    if not scores:
        return soup.find("main") or soup.find("article") or soup.body or soup
    best = nodes[max(scores, key=scores.get)]
    while best.parent is not None and best.parent.name not in ("body", "html", "[document]"):
        par = best.parent
        if _ptext_len(par) > _ptext_len(best) * 1.15 and _link_density(par) < 0.25:
            best = par
        else:
            break
    return best


def _blocks(node):
    out = []
    for el in node.find_all(BLOCK_TAGS):
        anc = el.find_parent(BLOCK_TAGS)
        if anc is not None and any(p is node for p in anc.parents):
            continue  # already captured as part of an outer block
        if el.name == "tr":
            cells = [_clean(c.get_text(" ")) for c in el.find_all(["td", "th"])]
            cells = [c for c in cells if c]
            t = " | ".join(cells)
        else:
            t = _clean(el.get_text(" "))
        if t:
            out.append(t)
    return out


def clean_body(blocks, title=""):
    """Start at the dateline (e.g. 'NORCROSS, Ga., Nov. 16, 2026 (GLOBE NEWSWIRE) --'),
    stop before 'About …', forward-looking statements, contacts."""
    start = 0
    for i, b in enumerate(blocks[:15]):
        if RE_WIRE.search(b[:250]) or RE_DATELINE.match(b):
            start = i
            break
    else:
        while start < len(blocks) and (blocks[start] == title or len(blocks[start]) < 30):
            start += 1
        if start >= len(blocks):
            start = 0
    body = []
    for b in blocks[start:]:
        if body and RE_END.match(b):
            break
        body.append(b)
    return "\n\n".join(body).strip()


def read_item(url, want_body=True):
    """Returns dict with keys: is_pdf, pdf_bytes(optional), title, body, pdf_url, date_text."""
    r = fetch(url)
    ctype = r.headers.get("content-type", "").lower()
    if "pdf" in ctype or r.content[:5] == b"%PDF-":
        return {"is_pdf": True, "title": "", "body": "", "pdf_url": url}
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "noscript", "template", "svg", "iframe", "form"]):
        t.decompose()
    h1 = soup.find("h1")
    page_title = _clean(h1.get_text(" ")) if h1 else ""
    pdf_url = ""
    for a in soup.find_all("a", href=True):
        h = a["href"].lower()
        if h.endswith(".pdf") or ".pdf?" in h or "static-files" in h:
            pdf_url = urljoin(r.url, a["href"])
            break
    for t in soup.find_all(["header", "footer", "nav", "aside"]):
        t.decompose()
    body = ""
    if want_body:
        node = _main_node(soup)
        body = clean_body(_blocks(node), page_title)
    else:
        body = _clean(_main_node(soup).get_text(" "))[:4000]
    return {"is_pdf": False, "title": page_title, "body": body, "pdf_url": pdf_url,
            "html": r.text, "final_url": r.url}
