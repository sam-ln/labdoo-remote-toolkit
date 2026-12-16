"""Printable sheet with the Labdoo labels: the label tables of labdoo.org's
tag-one-dooject page (labdoo.fetch_labels) as they are, without the
website around them. Only the pictures are local: the Labdoo logo
(downloaded from labdoo.org) and the QR codes, made with segno from the
same link the page puts into them."""

import html
import io
import re
import urllib.parse

from . import labdoo

# what the page's style sheet (Bootstrap 2) gives the tables
BASE_CSS = (
    "body { font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; font-size: 14px; color: #000; }"
    " p { margin: 0 0 10px 0; line-height: 20px; }"
    " td { line-height: 20px; }"
    " table { margin-bottom: 20px; }"
)
PAGE_WIDTH = 780  # px, the width of the tables on the page


def qr_url(labdoo_id):
    return f"http://platform.labdoo.org/laptop/{labdoo_id}"


def qr_png(data, scale=6):
    import segno

    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="png", scale=scale, border=1)
    return buf.getvalue()


def _qr_data(src):
    """The link inside a QR code picture of the page (api.qrserver.com/...&data=...)."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(html.unescape(src)).query)
    return (q.get("data") or [None])[0]


def _table(entry):
    """The page's table of one laptop, with local pictures, or None."""
    t = entry.get("html")
    if not t:
        return None

    def img(m):
        tag = m.group(0)
        src = re.search(r'src\s*=\s*"([^"]*)"', tag)
        src = src.group(1) if src else ""
        data = _qr_data(src) if "qr" in src.lower() else None
        if data:
            return f'<img src="qr:{html.escape(data, quote=True)}" width="60" height="60">'
        width = re.search(r'width\s*=\s*"?(\d+)', tag)
        return f'<img src="logo.png" width="{width.group(1) if width else 70}">'

    t = re.sub(r"<img\b[^>]*>", img, t, flags=re.IGNORECASE)
    # Qt's HTML reads widths from attributes, not from style="width: ..px"
    t = re.sub(r'<(td|table)\b([^>]*?)style="\s*width:\s*(\d+)px;?\s*"', r'<\1\2width="\3"', t, flags=re.IGNORECASE)
    return t


def resources(labels, logo=None):
    """{name: PNG bytes} of the pictures the sheet refers to."""
    out = {}
    for e in labels:
        for m in re.finditer(r'src="qr:([^"]+)"', _table(e) or ""):
            out[f"qr:{m.group(1)}"] = qr_png(html.unescape(m.group(1)))
        if not e.get("html"):
            out[f"qr-{e['id']}.png"] = qr_png(qr_url(e["id"]))
    if logo:
        out["logo.png"] = logo
    return out


def sheet_html(labels, logo=True):
    """HTML for QTextDocument: the label tables of the page, one after the other."""
    parts = [f"<html><head><style>{BASE_CSS}</style></head><body>"]
    for e in labels:
        t = _table(e) or _drawn(e)
        if not logo:
            t = re.sub(r'<img src="logo.png"[^>]*>', "<b>Labdoo</b>", t)
        parts.append(t)
    parts.append("</body></html>")
    return "".join(parts)


def _drawn(e):
    """A table like the page's, from the parsed texts (when the page's HTML is missing)."""

    def esc(text):
        return html.escape(text)

    cells = []
    for tag in e.get("tags") or ["Device tag", "Power adap. tag", "Batt. comp. tag"]:
        cells.append(
            f"<td width='110'><img src='logo.png' width='70'><p><strong style='font-family: monospace; font-size: 11px;'>"
            f"{esc(tag)} ID: {esc(e['id'])}</strong></p></td>"
            f"<td width='100'><img src='qr-{esc(e['id'])}.png' width='60' height='60'></td>"
        )
    battery = "<br>".join(esc(x) for x in e.get("battery") or [])
    cells.append(
        f"<td width='150'><p><strong style='font-family: monospace; font-size: 11px;'>Battery<br>watt-hours:<br>{battery}</strong></p></td>"
    )
    note = (
        f"<tr><td colspan='2'><strong style='color: red; font-family: monospace; font-size: 10px;'>{esc(e['note'])}</strong></td></tr>"
        if e.get("note")
        else ""
    )
    return f"<table border='0' cellpadding='1' cellspacing='1' width='{PAGE_WIDTH}'><tr>{''.join(cells)}</tr>{note}</table>"


def fetch(labdoo_ids):
    """(labels, logo PNG or None) from labdoo.org."""
    labels = labdoo.fetch_labels(labdoo_ids)
    return labels, labdoo.fetch_logo() if labels else None
