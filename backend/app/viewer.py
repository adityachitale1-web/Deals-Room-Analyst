"""Click-through citations: show the exact page, paragraph or spreadsheet cells a finding rests on.

Every citation carries the file and either a page and a bounding box (PDF), a block id (Word, text, transcripts)
or a sheet and cell range (Excel). These helpers turn that into something a reviewer can look at: the PDF page
rendered with the cited lines highlighted, the paragraph in its context, or the worksheet window with the cited
cells marked and their formulas shown. Access is checked first, so a deal-team user never sees a restricted source.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from app.config import get_settings
from app.vdr.acl import allowed
from app.vdr.ingest import connect

HIGHLIGHT = (255, 213, 79)


def _doc(file: str) -> dict | None:
    with connect() as con:
        r = con.execute("SELECT doc_id, file, path, access, doc_type FROM documents WHERE file=?", [file]).fetchone()
    return dict(zip(("doc_id", "file", "path", "access", "doc_type"), r)) if r else None


def resolve(ev: dict) -> Path | None:
    """The file on disk behind a citation: in the data room, or among the seller's uploads."""
    s = get_settings()
    rel = ev.get("path") or (_doc(ev.get("file") or "") or {}).get("path")
    for root in (s.dataroom_dir, s.uploads_dir):
        if rel and (root / rel).exists():
            return root / rel
    name = ev.get("file")
    if name:
        for root in (s.dataroom_dir, s.uploads_dir):
            hit = next(iter(root.rglob(name)), None) if root.exists() else None
            if hit:
                return hit
    return None


def can_open(ev: dict, role: str) -> bool:
    d = _doc(ev.get("file") or "")
    return allowed(role, (d or {}).get("access") or ev.get("access"))


def pdf_page(path: Path, page: int, bbox=None, quote: str | None = None, scale: float = 1.6, crop: bool = False) -> bytes:
    """The cited page as a PNG, with the cited lines highlighted (from the bounding box, or by finding the quote).
    With crop=True, only the band of the page around the highlight, so the cited lines are in view straight away."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw

    pdf = pdfium.PdfDocument(str(path))
    idx = max(0, min(int(page or 1) - 1, len(pdf) - 1))
    pg = pdf[idx]
    img = pg.render(scale=scale).to_pil().convert("RGB")
    boxes = []
    if isinstance(bbox, str):
        import json
        try:
            bbox = json.loads(bbox)
        except ValueError:
            bbox = None
    if bbox and len(bbox) == 4:
        boxes.append(bbox)  # x0, top, x1, bottom in PDF points from the top-left (pdfplumber's convention)
    elif quote:
        boxes += _find_quote_boxes(path, idx, quote)
    if boxes:
        over = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dr = ImageDraw.Draw(over)
        for x0, top, x1, bottom in boxes:
            dr.rectangle([x0 * scale - 3, top * scale - 3, x1 * scale + 3, bottom * scale + 3],
                         fill=HIGHLIGHT + (90,), outline=(230, 140, 0, 255), width=3)
        img = Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")
        if crop:
            top = max(0, int(min(b[1] for b in boxes) * scale - 140))
            bottom = min(img.height, int(max(b[3] for b in boxes) * scale + 140))
            img = img.crop((0, top, img.width, bottom))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _find_quote_boxes(path: Path, idx: int, quote: str) -> list[tuple]:
    import pdfplumber

    words = re.findall(r"\w+", quote.lower())[:8]
    if not words:
        return []
    with pdfplumber.open(str(path)) as pdf:
        for line in pdf.pages[idx].extract_text_lines():
            if sum(w in line["text"].lower() for w in words) >= max(2, len(words) // 2):
                return [(line["x0"], line["top"], line["x1"], line["bottom"])]
    return []


def passage(ev: dict, around: int = 2) -> list[dict]:
    """The cited paragraph with its neighbours: [{'text', 'page', 'cited'}]."""
    d = _doc(ev.get("file") or "")
    if not d:
        return []
    with connect() as con:
        rows = con.execute("SELECT block_id, seq, page, text FROM blocks WHERE doc_id=? ORDER BY seq", [d["doc_id"]]).fetchall()
    if not rows:
        return []
    q = (ev.get("quote") or "").lower()[:80]
    pos = next((i for i, r in enumerate(rows) if ev.get("block_id") and r[0] == ev["block_id"]), None)
    if pos is None and q:
        pos = next((i for i, r in enumerate(rows) if q[:50] and q[:50] in (r[3] or "").lower()), None)
    if pos is None:
        return []
    lo, hi = max(0, pos - around), min(len(rows), pos + around + 1)
    return [{"text": r[3], "page": r[2], "cited": i == pos} for i, r in enumerate(rows[lo:hi], lo)]


def _cols(a: str) -> int:
    n = 0
    for ch in a:
        n = n * 26 + ord(ch) - 64
    return n


def _addr(a: str) -> tuple[int, int]:
    m = re.match(r"\$?([A-Z]{1,3})\$?(\d+)", a.upper())
    return int(m.group(2)), _cols(m.group(1))


def sheet_window(ev: dict, pad: int = 3):
    """The worksheet around the cited range: (DataFrame with Excel row numbers and column letters,
    set of (row, col letter) cited, {address: formula})."""
    import pandas as pd

    d = _doc(ev.get("file") or "")
    sheet, rng = ev.get("sheet"), ev.get("range") or ""
    if not d or not sheet or not rng:
        return None
    a, b = (rng.split(":") + [rng])[:2]
    (r0, c0), (r1, c1) = _addr(a), _addr(b)
    r0, r1, c0, c1 = min(r0, r1), max(r0, r1), min(c0, c1), max(c0, c1)
    with connect() as con:
        cells = con.execute("""SELECT row, col, address, value, formula FROM cells WHERE doc_id=? AND sheet=?
                               AND row BETWEEN ? AND ? AND col BETWEEN ? AND ?""",
                            [d["doc_id"], sheet, max(1, r0 - pad), r1 + pad, max(1, c0 - 1), c1 + 2]).fetchall()
    if not cells:
        return None
    from openpyxl.utils import get_column_letter as _col_letter

    rows = sorted({c[0] for c in cells})
    cols = sorted({c[1] for c in cells})
    grid = {(r, c): v for r, c, _, v, _ in cells}
    df = pd.DataFrame([[grid.get((r, c), "") for c in cols] for r in rows], index=rows, columns=[_col_letter(c) for c in cols])
    df.index.name = "Row"
    cited = {(r, _col_letter(c)) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)}
    formulas = {addr: f for r, c, addr, _, f in cells if f and (r, _col_letter(c)) in cited}
    return df, cited, formulas
