"""Printable sheet with the Labdoo labels, without the website around
them. The texts come from labdoo.org's tag-one-dooject page
(labdoo.fetch_labels); the QR codes link to the same address as there."""

import html
import io

from . import labdoo


def qr_url(labdoo_id):
    return f"http://platform.labdoo.org/laptop/{labdoo_id}"


def qr_png(labdoo_id, scale=6):
    import segno

    buf = io.BytesIO()
    segno.make(qr_url(labdoo_id), error="m").save(buf, kind="png", scale=scale, border=1)
    return buf.getvalue()


def resources(labels):
    """{name: PNG bytes} of the QR codes the sheet refers to."""
    return {f"qr-{e['id']}.png": qr_png(e["id"]) for e in labels}


def sheet_html(labels, logo=True):
    """HTML for QTextDocument: per laptop one row with the three tags
    (logo, caption, ID, QR code), the battery watt-hours and the note."""
    def esc(text):  # captions and IDs do not wrap
        return html.escape(text).replace(" ", "&nbsp;")

    parts = [
        "<html><body style='font-family: monospace; font-size: 7pt; color: #000;'>",
    ]
    for e in labels:
        lid = esc(e["id"])
        cells = []
        for tag in e["tags"] or ["Device tag", "Power adap. tag", "Batt. comp. tag"]:
            logo_img = "<img src='logo.png' width='60'><br>" if logo else "<b>Labdoo</b><br>"
            cells.append(
                f"<td valign='middle'>{logo_img}<b>{esc(tag)}<br>ID:&nbsp;{lid}</b></td>"
                f"<td width='64' valign='middle'><img src='qr-{lid}.png' width='58' height='58'></td>"
            )
        battery = "<br>".join(html.escape(x) for x in e.get("battery") or [])
        cells.append(f"<td valign='middle'><b>Battery<br>watt-hours:<br>{battery}</b></td>")
        note = f"<tr><td colspan='7'><b style='color: #d00;'>{html.escape(e['note'])}</b></td></tr>" if e.get("note") else ""
        parts.append(
            "<table width='100%' cellspacing='0' cellpadding='3' style='margin-bottom: 16px;'>"
            f"<tr>{''.join(cells)}</tr>{note}</table>"
        )
    parts.append("</body></html>")
    return "".join(parts)


def fetch(labdoo_ids):
    """(labels, logo PNG or None) from labdoo.org."""
    labels = labdoo.fetch_labels(labdoo_ids)
    return labels, labdoo.fetch_logo() if labels else None
