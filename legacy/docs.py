"""Turn common school files (PDF, Word, PowerPoint, HTML, text) into plain text."""
import html
import io
import re
import zipfile

try:
    from pypdf import PdfReader
except ImportError:  # PDF support is optional
    PdfReader = None


def _xml_text(xml, para_tag):
    xml = re.sub(rf"</{para_tag}>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def pdf_text(data):
    if PdfReader is None:
        return "(PDF support missing: run  python -m pip install pypdf)"
    pages = PdfReader(io.BytesIO(data)).pages
    return "\n\n".join(f"[page {i + 1}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(pages))


def docx_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return _xml_text(z.read("word/document.xml").decode("utf-8", "replace"), "w:p")


def pptx_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.findall(r"\d+", n)[-1]))
        return "\n\n".join(f"[slide {i + 1}]\n" + _xml_text(z.read(s).decode("utf-8", "replace"), "a:p").strip()
                           for i, s in enumerate(slides))


def html_text(data):
    t = data.decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def xlsx_text(data, max_rows=500):
    try:
        from openpyxl import load_workbook
    except ImportError:
        return "(Excel support missing: run  python -m pip install openpyxl)"
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append(f"[sheet: {ws.title}]")
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= max_rows:
                out.append(f"... (more rows not shown; sheet has {ws.max_row} rows)")
                break
            if any(v is not None for v in row):
                out.append(" | ".join("" if v is None else str(v) for v in row).rstrip(" |"))
    return "\n".join(out)


def to_text(name, data):
    """Best-effort text from a file's name and bytes. Returns None if it's not readable."""
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    if ext == "pdf" or data[:5] == b"%PDF-":
        return pdf_text(data)
    if ext == "docx":
        return docx_text(data)
    if ext == "pptx":
        return pptx_text(data)
    if ext in ("xlsx", "xlsm"):
        return xlsx_text(data)
    if ext in ("html", "htm"):
        return html_text(data)
    if b"\x00" in data[:4000]:
        return None
    return data.decode("utf-8", errors="replace")
