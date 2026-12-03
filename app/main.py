"""Pharma CI Monitor - starts a small local web page at http://127.0.0.1:8765"""
import os
import sys
import json
import threading
import traceback
import webbrowser
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP_DIR)
DATA = os.path.join(ROOT, "data")
EXPORTS = os.path.join(ROOT, "Exports")
sys.path.insert(0, APP_DIR)

try:
    import truststore  # use Windows certificate store (helps on company networks)
    truststore.inject_into_ssl()
except Exception:
    pass

try:
    import requests  # noqa
    import bs4  # noqa
    import openpyxl  # noqa
except ImportError as e:
    print("\nA required part is missing:", e)
    print("Fix: delete the 'runtime' folder next to 'Start CI Monitor.bat', then start the tool again.")
    input("\nPress Enter to close...")
    sys.exit(1)

from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import scanner
import extract
import tagger
import translate
import exporter

LOCK = threading.Lock()
JOB = {"running": False, "kind": "", "log": [], "done": 0, "total": 0, "error": "", "export": None}


# ---------------------------------------------------------------- storage
def _path(name):
    return os.path.join(DATA, name)


def load(name, default):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save(name, obj):
    tmp = _path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
    os.replace(tmp, _path(name))


def log(msg):
    line = dt.datetime.now().strftime("%H:%M:%S ") + msg
    print(line)
    with LOCK:
        JOB["log"].append(line)
        JOB["log"] = JOB["log"][-800:]


def start_job(kind, total=0):
    with LOCK:
        if JOB["running"]:
            return False
        JOB.update(running=True, kind=kind, log=[], done=0, total=total, error="", export=None)
    return True


# ---------------------------------------------------------------- scanning
def enrich(item, company, rules):
    """Open the item page, pull text, translate if Korean, apply keyword rules."""
    translated = False
    try:
        info = extract.read_item(item["url"], want_body=(item["type"] == "News"))
        if info["is_pdf"]:
            item["is_pdf"] = True
            item["pdf_url"] = item["url"]
        else:
            if item["title"].endswith(("...", "…")) and info["title"]:
                item["title"] = info["title"]
            if info.get("pdf_url") and not item.get("pdf_url"):
                item["pdf_url"] = info["pdf_url"]
            if item["type"] == "News":
                item["commentary"] = info["body"]
            else:
                item["body_text"] = info["body"]
    except Exception as e:
        item["warning"] = f"Could not open the item page: {e}"
    try:
        if translate.needs_translation(item["title"]):
            item["title_original"] = item["title"]
            item["title"] = translate.translate(item["title"])
            translated = True
        if translate.needs_translation(item.get("commentary", "")):
            item["commentary_original"] = item["commentary"]
            item["commentary"] = translate.translate(item["commentary"])
            translated = True
        if translate.needs_translation(item.get("body_text", "")):
            item["body_text"] = translate.translate(item["body_text"][:3000])
            translated = True
    except Exception as e:
        item["warning"] = (item.get("warning", "") + f" Translation failed: {e}").strip()
    tagger.analyze(item, company, rules, translated=translated)
    item.pop("body_text", None)
    return item


def run_scan(start, end, names):
    try:
        cfg = load("companies.json", {"companies": [], "settings": {}})
        rules = load("rules.json", {})
        max_pages = int(cfg.get("settings", {}).get("max_pages", 20))
        comps = [c for c in cfg["companies"] if not names or c["name"] in names]
        JOB["total"] = sum(len(c.get("sources", [])) for c in comps)
        log(f"Scanning {len(comps)} companies for {start:%d %b %Y} to {end:%d %b %Y}")
        found = []
        for c in comps:
            log(f"{c['name']}")
            seen = set()
            for src in c.get("sources", []):
                log(f"  {src.get('type', 'News')}: {src['url']}")
                try:
                    items = scanner.scan_source(c, src, start, end, log, max_pages)
                except Exception as e:
                    log(f"    error: {e}")
                    items = []
                for it in items:
                    if it["url"] in seen:
                        continue
                    seen.add(it["url"])
                    it["company_name"] = c["name"]
                    it["date"] = it["date"].isoformat()
                    it["id"] = scanner.item_id(it["url"])
                    found.append((it, c))
                JOB["done"] += 1
        log(f"Found {len(found)} items. Reading each page and filling the fields...")
        JOB["done"], JOB["total"] = 0, len(found)
        rules = load("rules.json", {})

        def work(pair):
            it, c = pair
            enrich(it, c, rules)
            with LOCK:
                JOB["done"] += 1
            return it
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(work, found))
        history = set(load("history.json", []))
        for it in results:
            it["seen"] = it["url"] in history
            it["selected"] = not it["seen"]
        results.sort(key=lambda x: (x["date"], x["company_name"]), reverse=True)
        save("last_results.json", {"start": start.isoformat(), "end": end.isoformat(),
                                   "scanned_at": dt.datetime.now().isoformat(timespec="minutes"),
                                   "items": results})
        log(f"Done. {len(results)} items ready to review.")
    except Exception as e:
        JOB["error"] = str(e)
        log("Scan stopped by an error: " + str(e))
        traceback.print_exc()
    finally:
        JOB["running"] = False


def run_export(items, make_pdfs):
    try:
        JOB["total"] = len(items)
        info = load("last_results.json", {})
        folder, xlsx = exporter.export(items, EXPORTS, info, log, make_pdfs)
        hist = set(load("history.json", []))
        hist.update(i["url"] for i in items)
        save("history.json", sorted(hist))
        # remember edits made on screen
        last = load("last_results.json", {})
        edited = {i["id"]: i for i in items}
        for i, it in enumerate(last.get("items", [])):
            if it["id"] in edited:
                last["items"][i] = {**edited[it["id"]], "seen": True}
        save("last_results.json", last)
        JOB["export"] = {"folder": folder, "file": xlsx}
        log(f"Excel saved: {xlsx}")
        try:
            if os.name == "nt":
                os.startfile(folder)
        except Exception:
            pass
    except Exception as e:
        JOB["error"] = str(e)
        log("Export stopped by an error: " + str(e))
        traceback.print_exc()
    finally:
        JOB["running"] = False


# ---------------------------------------------------------------- rules editor helpers
def rules_to_text(rules):
    out = {}
    out["tags"] = "\n".join(f"{k}: {', '.join(v)}" for k, v in rules.get("tags", {}).items())
    out["regions"] = "\n".join(f"{k}: {', '.join(v)}" for k, v in rules.get("regions", {}).items())
    out["diseases"] = "\n".join(f"{k} = {v}" for k, v in rules.get("diseases", {}).items())
    out["drugs"] = "\n".join(f"{k} = {v}" for k, v in rules.get("drugs", {}).items())
    out["partner_companies"] = "\n".join(rules.get("partner_companies", []))
    return out


def text_to_rules(txt, old):
    def kv_list(s):
        d = {}
        for line in s.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                d[k.strip()] = [x.strip() for x in v.split(",") if x.strip()]
            elif line.strip():
                d[line.strip()] = []
        return d

    def kv_eq(s):
        d = {}
        for line in s.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                if k.strip():
                    d[k.strip()] = v.strip()
        return d
    new = dict(old)
    new["tags"] = kv_list(txt.get("tags", ""))
    new["regions"] = kv_list(txt.get("regions", ""))
    new["diseases"] = kv_eq(txt.get("diseases", ""))
    new["drugs"] = kv_eq(txt.get("drugs", ""))
    new["partner_companies"] = [x.strip() for x in txt.get("partner_companies", "").splitlines() if x.strip()]
    return new


# ---------------------------------------------------------------- web server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            with open(os.path.join(APP_DIR, "static", "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if p == "/api/companies":
            return self._send(200, load("companies.json", {"companies": [], "settings": {"max_pages": 20}}))
        if p == "/api/results":
            return self._send(200, load("last_results.json", {"items": []}))
        if p == "/api/status":
            with LOCK:
                return self._send(200, dict(JOB))
        if p == "/api/rules":
            return self._send(200, rules_to_text(load("rules.json", {})))
        self._send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path
        try:
            data = self._body()
        except Exception:
            return self._send(400, {"error": "bad request"})
        try:
            if p == "/api/scan":
                start = dt.date.fromisoformat(data["start"])
                end = dt.date.fromisoformat(data["end"])
                if start > end:
                    start, end = end, start
                if not start_job("scan"):
                    return self._send(409, {"error": "Another job is still running."})
                threading.Thread(target=run_scan, args=(start, end, data.get("companies") or []),
                                 daemon=True).start()
                return self._send(200, {"ok": True})
            if p == "/api/export":
                items = data.get("items", [])
                if not items:
                    return self._send(400, {"error": "Tick at least one item to export."})
                if not start_job("export", len(items)):
                    return self._send(409, {"error": "Another job is still running."})
                threading.Thread(target=run_export, args=(items, data.get("pdfs", True)), daemon=True).start()
                return self._send(200, {"ok": True})
            if p == "/api/save_results":
                last = load("last_results.json", {"items": []})
                last["items"] = data.get("items", [])
                save("last_results.json", last)
                return self._send(200, {"ok": True})
            if p == "/api/companies":
                save("companies.json", data)
                return self._send(200, {"ok": True})
            if p == "/api/rules":
                save("rules.json", text_to_rules(data, load("rules.json", {})))
                return self._send(200, {"ok": True})
            if p == "/api/test_source":
                return self._send(200, scanner.test_source(data, data.get("date_order", "MDY")))
            if p == "/api/discover":
                return self._send(200, {"pages": scanner.discover_pages(data["url"])})
            if p == "/api/guess_type":
                return self._send(200, {"type": scanner.guess_type(data.get("url", ""))})
            if p == "/api/open_folder":
                folder = data.get("folder") or EXPORTS
                if os.name == "nt" and os.path.isdir(folder):
                    os.startfile(folder)
                return self._send(200, {"ok": True})
            if p == "/api/clear_history":
                save("history.json", [])
                return self._send(200, {"ok": True})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


def main():
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(EXPORTS, exist_ok=True)
    server = None
    for port in range(8765, 8785):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if not server:
        print("Could not start: ports 8765-8784 are all busy.")
        input("Press Enter to close...")
        return
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print("=" * 60)
    print(" Pharma CI Monitor is running.")
    print(f" Open in your browser: {url}")
    print(" Keep this window open while you use the tool. Close it to stop.")
    print("=" * 60)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
