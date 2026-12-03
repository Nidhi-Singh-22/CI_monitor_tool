"""Writes the Excel sheet in your database column order and saves each item as a PDF."""
import os
import re
import shutil
import subprocess
import tempfile
import datetime as dt

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

from scanner import SESSION

COLUMNS = [
    ("Title", 45), ("Source", 40), ("Date", 13), ("News Tags", 28), ("Region", 12),
    ("Company", 22), ("MOA", 28), ("Disease State / Indication / Characteristics", 32),
    ("Therapeutic Area", 18), ("Commentary", 70), ("Attach", 24), ("Notes", 55), ("Item type", 14),
]
EXCEL_CELL_LIMIT = 32000


def _slug(s, n=60):
    s = re.sub(r"[^\w\s-]", "", s or "", flags=re.U)
    s = re.sub(r"\s+", "_", s).strip("_")
    return s[:n] or "item"


def find_browser():
    cands = []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    for c in cands:
        if os.path.exists(c):
            return c
    for name in ("msedge", "google-chrome", "chromium", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def print_to_pdf(url, out_path, browser):
    """Prints a web page to PDF with Edge/Chrome in the background. Tries a few flag sets."""
    attempts = [
        ["--headless", "--no-pdf-header-footer", "--print-to-pdf-no-header", "--virtual-time-budget=8000"],
        ["--headless=new", "--no-pdf-header-footer"],
        ["--headless"],
    ]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # no console window
    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
        attempts = [a + ["--no-sandbox"] for a in attempts]
    for flags in attempts:
        profile = tempfile.mkdtemp(prefix="cimon_")
        args = [browser, *flags, "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                f"--user-data-dir={profile}", f"--print-to-pdf={out_path}", url]
        try:
            subprocess.run(args, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        except Exception:
            pass
        finally:
            shutil.rmtree(profile, ignore_errors=True)
        if os.path.exists(out_path) and os.path.getsize(out_path) > 1000:
            return True
    return False


def download_pdf(url, out_path):
    r = SESSION.get(url, timeout=90)
    r.raise_for_status()
    if r.content[:5] != b"%PDF-":
        return False
    with open(out_path, "wb") as f:
        f.write(r.content)
    return True


def save_attachment(item, pdf_dir, browser, log):
    base = f"{item['date']}_{_slug(item['company_name'], 25)}_{_slug(item['title'])}"
    out = os.path.join(pdf_dir, base + ".pdf")
    i = 2
    while os.path.exists(out):
        out = os.path.join(pdf_dir, f"{base}_{i}.pdf")
        i += 1
    targets = []
    if item.get("is_pdf"):
        targets.append(item["url"])
    if item.get("pdf_url") and item.get("type") != "News":
        targets.append(item["pdf_url"])
    for t in targets:
        try:
            if download_pdf(t, out):
                return out
        except Exception as e:
            log(f"    PDF download failed ({e}); trying browser print")
    if browser and print_to_pdf(item["url"], out, browser):
        return out
    # last resort: keep an HTML copy so nothing is lost
    html_out = out[:-4] + ".html"
    try:
        r = SESSION.get(item["url"], timeout=60)
        with open(html_out, "wb") as f:
            f.write(r.content)
        log("    saved as .html instead of PDF (Edge/Chrome could not print this page)")
        return html_out
    except Exception as e:
        log(f"    could not save attachment: {e}")
        return ""


def export(items, root_dir, scan_info, log, make_pdfs=True):
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    folder = os.path.join(root_dir, f"CI_Export_{stamp}")
    pdf_dir = os.path.join(folder, "PDFs")
    os.makedirs(pdf_dir, exist_ok=True)
    browser = find_browser() if make_pdfs else None
    if make_pdfs and not browser:
        log("Microsoft Edge / Chrome not found: web pages will be saved as .html files.")

    wb = Workbook()
    ws = wb.active
    ws.title = "CI entries"
    hdr_font = Font(name="Arial", bold=True, color="FFFFFF", size=10)
    hdr_fill = PatternFill("solid", start_color="1F4E5F")
    body_font = Font(name="Arial", size=10)
    link_font = Font(name="Arial", size=10, color="0563C1", underline="single")
    thin = Side(style="thin", color="D0D7DE")
    for c, (name, width) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=c, value=name)
        cell.font, cell.fill = hdr_font, hdr_fill
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[cell.column_letter].width = width
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"

    for n, it in enumerate(items, 1):
        r = n + 1
        log(f"[{n}/{len(items)}] {it['company_name']}: {it['title'][:70]}")
        attach = ""
        if make_pdfs:
            attach = save_attachment(it, pdf_dir, browser, log)
        commentary = it.get("commentary", "") if it.get("type") == "News" else ""
        if len(commentary) > EXCEL_CELL_LIMIT:
            commentary = commentary[:EXCEL_CELL_LIMIT] + "\n[...cut: Excel cell limit reached, see attached PDF]"
        try:
            date_val = dt.date.fromisoformat(it["date"])
        except Exception:
            date_val = it.get("date", "")
        values = [it["title"], it["url"], date_val, "; ".join(it.get("tags", [])), it.get("region", ""),
                  it.get("companies", ""), it.get("moa", ""), it.get("indication", ""), it.get("ta", ""),
                  commentary, os.path.basename(attach) if attach else "", it.get("notes", ""),
                  it.get("type", "")]
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.font = body_font
            cell.alignment = Alignment(vertical="top", wrap_text=c in (1, 4, 7, 8, 10, 12))
            cell.border = Border(bottom=thin)
        ws.cell(row=r, column=3).number_format = "DD-MMM-YYYY"
        ws.cell(row=r, column=2).hyperlink = it["url"]
        ws.cell(row=r, column=2).font = link_font
        if attach:
            ws.cell(row=r, column=11).hyperlink = "PDFs/" + os.path.basename(attach)
            ws.cell(row=r, column=11).font = link_font
        ws.row_dimensions[r].height = 90 if commentary else 45
    ws.auto_filter.ref = f"A1:{ws.cell(row=1, column=len(COLUMNS)).column_letter}{len(items) + 1}"

    info = wb.create_sheet("Scan info")
    rows = [("Exported", dt.datetime.now().strftime("%d-%b-%Y %H:%M")),
            ("Date range scanned", f"{scan_info.get('start', '')} to {scan_info.get('end', '')}"),
            ("Items exported", len(items)),
            ("Note", "Tags, Region, MOA, Indication and Therapeutic Area are filled by keyword rules. "
                     "Please review before adding to the database."),
            ("Attach column", "Click a file name to open the PDF. Keep the PDFs folder next to this file.")]
    for i, (k, v) in enumerate(rows, 1):
        info.cell(row=i, column=1, value=k).font = Font(name="Arial", bold=True, size=10)
        info.cell(row=i, column=2, value=v).font = Font(name="Arial", size=10)
    info.column_dimensions["A"].width = 22
    info.column_dimensions["B"].width = 90

    xlsx = os.path.join(folder, f"CI_entries_{stamp}.xlsx")
    wb.save(xlsx)
    if not os.listdir(pdf_dir):
        os.rmdir(pdf_dir)
    return folder, xlsx
