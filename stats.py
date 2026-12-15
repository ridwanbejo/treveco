"""Right sidebar widgets: traffic stats (top) and tracking log (bottom)."""
from datetime import datetime

from counter import ARROWS, LABELS

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from counter import CLASSES

# Blue/orange: tells apart for colorblind viewers too (green/orange did not).
IN_COLOR, OUT_COLOR = "#257de0", "#eb6c00"
COMPASS = [  # (row, col, direction, arrow)
    (0, 0, "diagonal up-left", "↖"), (0, 1, "up", "↑"), (0, 2, "diagonal up-right", "↗"),
    (1, 0, "left", "←"), (1, 2, "right", "→"),
    (2, 0, "diagonal down-left", "↙"), (2, 1, "down", "↓"), (2, 2, "diagonal down-right", "↘"),
]
STYLE = """
QFrame#card { background: palette(base); border: 1px solid palette(mid); border-radius: 6px; }
QLabel { font-size: 11px; }
QLabel#title { font-size: 13px; font-weight: 600; }
QLabel#muted { color: gray; }
QLabel#head { color: gray; font-size: 10px; font-weight: 600; }
QLabel#tile { border: 1px solid palette(mid); border-radius: 4px; padding: 1px; }
"""


def card(title):
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(8, 6, 8, 6)
    layout.setSpacing(2)
    layout.addWidget(QLabel(title, objectName="head"))
    return frame, layout


class StatsPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.setStyleSheet(STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)

        # Header: camera, status pill, elapsed time.
        self.camera = QLabel(objectName="title")
        self.status = QLabel()
        self.elapsed = QLabel(objectName="muted")
        self.model = QLabel(toolTip="YOLO model used for counting")
        self.model.setStyleSheet("border: 1px solid palette(mid); border-radius: 8px; padding: 0px 6px;")
        top = QHBoxLayout()
        top.addWidget(self.status, 0, Qt.AlignTop)
        top.addWidget(self.model, 0, Qt.AlignTop)
        top.addWidget(self.elapsed)
        top.addStretch()
        root.addWidget(self.camera)
        root.addLayout(top)

        self.empty = QLabel("Not counting yet.\nChoose Tracking > Start Counting.",
                            objectName="muted", alignment=Qt.AlignCenter)
        root.addWidget(self.empty)

        # Counts: incoming | vehicle | leaving, like "100 cars 0".
        self.counts_card, layout = card("VEHICLES")
        grid = QGridLayout()
        grid.setVerticalSpacing(0)
        layout.addLayout(grid)
        for col, (text, color) in enumerate((("↓ Incoming", IN_COLOR), ("", None), ("Leaving ↑", OUT_COLOR))):
            head = QLabel(text, objectName="head", alignment=Qt.AlignCenter)
            if color:
                head.setStyleSheet(f"color: {color};")
            grid.addWidget(head, 0, col)
        self.count_labels = {}
        for row, name in enumerate(CLASSES + ["total"], start=1):
            n_in, n_out = self._number(IN_COLOR), self._number(OUT_COLOR)
            label = QLabel(name.capitalize(), alignment=Qt.AlignCenter)
            if name == "total":
                grid.addWidget(QFrame(frameShape=QFrame.HLine, frameShadow=QFrame.Sunken), row, 0, 1, 3)
                row += 1
                label.setStyleSheet("font-weight: 600;")
            grid.addWidget(n_in, row, 0)
            grid.addWidget(label, row, 1)
            grid.addWidget(n_out, row, 2)
            self.count_labels[name] = (n_in, n_out)
        grid.setColumnStretch(1, 1)
        root.addWidget(self.counts_card)

        # Directions: a compass of 8 tiles.
        self.dir_card, layout = card("DIRECTIONS")
        grid = QGridLayout()
        grid.setSpacing(3)
        layout.addLayout(grid)
        self.dir_labels = {}
        for r, c, name, arrow in COMPASS:
            tile = QLabel(objectName="tile", alignment=Qt.AlignCenter)
            tile.setToolTip(name)
            grid.addWidget(tile, r, c)
            self.dir_labels[name] = (tile, arrow)
        self.center = QLabel(objectName="muted", alignment=Qt.AlignCenter)
        grid.addWidget(self.center, 1, 1)
        root.addWidget(self.dir_card)
        root.addStretch()

    @staticmethod
    def _number(color):
        label = QLabel("0", alignment=Qt.AlignCenter)
        label.setStyleSheet(f"color: {color}; font-size: 13px; font-weight: 700;")
        return label

    def show_session(self, camera, session, others=()):
        self.camera.setText(camera or "")
        has = session is not None
        for w in (self.counts_card, self.dir_card, self.elapsed, self.model):
            w.setVisible(has)
        self.empty.setVisible(not has)
        tail = f"   Also counting: {', '.join(others)}" if others else ""
        if not has:
            self.status.setText(tail.strip())
            self.status.setStyleSheet("")
            return
        if getattr(session, "saved", False):
            state, color = "Saved session", "#5470c6"
        elif session.error:
            state, color = "Error", "#c62828"
        elif session.running:
            state, color = ("Counting" if session.status == "counting" else session.status.capitalize()), "#2e9d4f"
        else:
            state, color = "Stopped", "gray"
        self.status.setText(f" ● {state} ")
        self.status.setStyleSheet(f"color: white; background: {color}; border-radius: 8px; padding: 1px 6px;")
        self.status.setToolTip(session.error or "")
        device = getattr(session, "device", None)  # saved sessions don't have one
        self.model.setText(f"◆ {session.model_name}" + (f" · {device.upper()}" if device else ""))
        end = session.stopped_at or datetime.now()
        duration = str(end - session.started_at).split(".")[0]
        if getattr(session, "saved", False):
            self.elapsed.setText("")  # the session window shows time cards instead
        else:
            self.elapsed.setText(f"{duration} since {session.started_at:%H:%M:%S}{tail}")
        data = session.to_dict()
        counts = data["counts"]
        for name, (n_in, n_out) in self.count_labels.items():
            if name == "total":
                a = sum(v["incoming"] for v in counts.values())
                b = sum(v["leaving"] for v in counts.values())
            else:
                a, b = counts[name]["incoming"], counts[name]["leaving"]
            n_in.setText(str(a))
            n_out.setText(str(b))
        total = 0
        for name, (tile, arrow) in self.dir_labels.items():
            n = sum(data["by_direction"].get(name, {}).values())
            total += n
            tile.setText(f"{arrow}  {n}")
        self.center.setText(f"{total} total")


class SavedSession:
    """A session loaded from a saved JSON file, shaped like CountingSession
    so the same stats and log widgets can show it."""
    saved = True
    running = False
    error = None
    status = "saved"

    def __init__(self, data):
        self.data = data
        self.camera = data["camera"]
        self.model_name = data.get("model") or "Unknown"  # files saved before models were recorded
        self.started_at = datetime.fromisoformat(data["started_at"])
        end = data.get("stopped_at") or data.get("saved_at")
        self.stopped_at = datetime.fromisoformat(end) if end else self.started_at
        for name in ("counts", "by_direction"):
            if not isinstance(data.get(name), dict):
                raise ValueError(f"missing '{name}'")
        if "log" in data:
            self.log = [tuple(entry) for entry in data["log"]]
        else:  # files saved before the log existed: rebuild it from events
            self.log = [(e["time"][11:19], e["track_id"], LABELS.get(e["vehicle"], e["vehicle"]),
                         f"{e['flow']} {ARROWS.get(e['direction'], e['direction'])}")
                        for e in data.get("events", [])]

    def to_dict(self):
        return self.data


class LogPanel(QWidget):
    MAX_ROWS = 5000

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        head = QHBoxLayout()
        head.addWidget(QLabel("<b>Tracking log</b>"))
        self.filter = QLineEdit(placeholderText="Filter: ID or vehicle, e.g. 12 or bus")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        head.addWidget(self.filter, 1)
        layout.addLayout(head)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Time", "ID", "Vehicle", "Event"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(20)  # compact rows
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        # Columns size to their text and never cut it to "..."; scroll sideways if narrow.
        self.table.setTextElideMode(Qt.ElideNone)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.table.horizontalHeader()
        for col in range(4):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.setWordWrap(False)
        layout.addWidget(self.table)
        self.source = None
        self.shown = 0

    def show_session(self, session):
        if session is not self.source:
            self.source, self.shown = session, 0
            self.table.setRowCount(0)
        if session is None:
            return
        new = session.log[self.shown:]
        if not new:
            return
        self.shown += len(new)
        new = new[-self.MAX_ROWS:]  # older rows would be dropped right away anyway
        bar = self.table.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 2
        # Add the batch with one row insert and one dataChanged. Per-cell signals made the
        # view (column auto-size, macOS accessibility) walk the whole table on every cell:
        # quadratic, so opening a long saved session froze the app.
        model = self.table.model()
        first = self.table.rowCount()
        self.table.setRowCount(first + len(new))
        model.blockSignals(True)
        try:
            for row, (time_, tid, vehicle, message) in enumerate(new, start=first):
                for col, value in enumerate((time_, f"#{tid}", vehicle, message)):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.table.setItem(row, col, item)
        finally:
            model.blockSignals(False)
        model.dataChanged.emit(model.index(first, 0), model.index(self.table.rowCount() - 1, 3))
        for row in range(first, self.table.rowCount()):
            self.table.setRowHidden(row, not self._matches(row))
        extra = self.table.rowCount() - self.MAX_ROWS
        if extra > 0:
            model.removeRows(0, extra)
        if at_bottom:  # follow new entries unless the user scrolled up
            self.table.scrollToBottom()

    def _matches(self, row):
        text = self.filter.text().strip().lower().lstrip("#")
        if not text:
            return True
        tid = self.table.item(row, 1).text().lstrip("#")
        return text == tid or text in self.table.item(row, 2).text().lower()

    def _apply_filter(self):
        for row in range(self.table.rowCount()):
            self.table.setRowHidden(row, not self._matches(row))
