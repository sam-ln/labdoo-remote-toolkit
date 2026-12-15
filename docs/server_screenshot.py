"""Screenshot of the server window with made-up laptops for the README.

QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python docs/server_screenshot.py docs/server.png
"""

import sys

from mock_server import build, gui

from labdoo_rtk.server import details

app, db, backend, cfg = build()
w = gui.MainWindow(cfg, db, backend, gui.Bridge())
w.resize(1440, 800)
w.show()
for row in range(w.proxy.rowCount()):
    if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) == "PF0KX3LM":
        w.table.selectRow(row)
app.processEvents()
for er in w.detail.findChildren(details.ExpandableRow):
    if er.key == "info:Hardware:Battery":
        er.toggle()
app.processEvents()
w.grab().save(sys.argv[1])
