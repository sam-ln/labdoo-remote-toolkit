"""Application icon: the Labdoo laptop."""

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300">
  <g fill="#f14e00" transform="translate(4 -6)">
    <path fill-rule="evenodd" d="M93 18h155a35 35 0 0 1 35 35v78a35 35 0 0 1-35 35H93a35 35 0 0 1-35-35V53a35 35 0 0 1 35-35zM113 70v42h121V70z"/>
    <rect x="133" y="176" width="73" height="18"/>
    <path d="M92 216h168l-50 68H26z" stroke="#f14e00" stroke-width="26" stroke-linejoin="round"/>
  </g>
</svg>
"""


def app_icon():
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(QByteArray(SVG))
    icon = QIcon()
    for n in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(n, n)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        renderer.render(p)
        p.end()
        icon.addPixmap(pm)
    return icon
