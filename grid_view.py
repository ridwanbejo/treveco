"""Window > Monitor Grid: many cameras at once, with paging.

Left quarter: camera list with search and status dots. Right three quarters:
a grid of the online cameras on the current page and the paging controls.
Only cameras on the current page have a stream open.
"""
import math
import re

import cv2
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QProgressBar, QPushButton, QSizePolicy, QSplitter,
    QVBoxLayout, QWidget,
)

from cameras import source_of
import enhance
from stream import StreamReader

PER_PAGE_CHOICES = [1, 2, 4, 6, 9, 12]
ALL_GROUPS = "All groups"
ALL_SOURCES = "All sources"
DEFAULT_SOURCE = "pelindung.bandung.go.id"


def fill_combo(combo, all_label, keys, default=None):
    """Fill a filter dropdown: "All ... (n)" then each key with its count,
    keeping the current choice (or else default) when it exists."""
    current = combo.currentData() or default
    counts = {}
    for k in keys:
        counts[k] = counts.get(k, 0) + 1
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(f"{all_label} ({len(keys)})", all_label)
    for k in sorted(counts):
        combo.addItem(f"{k} ({counts[k]})", k)
    combo.setCurrentIndex(max(0, combo.findData(current)))
    combo.blockSignals(False)


SKIP_WORDS = {"JL", "JLN", "JALAN", "SIMPANG"}  # street words, skipped when grouping


def group_of(name):
    """CCTV group: the first two words of the name, splitting on spaces,
    underscores and hyphens, ignoring case and skipping SKIP_WORDS (with or
    without a dot): "CCTV JL. KEMBAR 01" -> "CCTV KEMBAR"."""
    words = [w for w in re.split(r"[\s_-]+", name.strip().upper())
             if w and w.rstrip(".") not in SKIP_WORDS]
    return " ".join(words[:2])


def page_numbers(page, pages):
    """Page buttons to show: first, last and two either side of the current
    page, with None for a gap. Keeps the pager narrow with hundreds of pages."""
    keep = sorted({0, pages - 1, *range(page - 2, page + 3)} & set(range(pages)))
    out = []
    for p in keep:
        if out and p - out[-1] > 1:
            out.append(None)
        out.append(p)
    return out
TILE_STYLE = """
QFrame#tile { background: black; border: 1px solid palette(mid); border-radius: 6px; }
QLabel#tiletitle { color: white; background: rgba(0, 0, 0, 150); padding: 3px 8px;
                   border-top-left-radius: 6px; border-top-right-radius: 6px; }
"""


class Tile(QFrame):
    def __init__(self, name, icon):
        super().__init__(objectName="tile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        self.title = QLabel(objectName="tiletitle")
        self.title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # long names must not widen the grid
        self.set_title(name, icon)
        self.video = QLabel("Connecting...", alignment=Qt.AlignCenter)
        self.video.setStyleSheet("color: #aaa;")
        self.video.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        layout.addWidget(self.title)
        layout.addWidget(self.video, 1)
        self.name = name
        self.last_id = 0

    def set_title(self, name, icon):
        self.title.setText(f"{icon}  {name}")

    def show_frame(self, frame):
        if any(enhance.enabled.values()):
            # Shrink to the tile first: filtering 12 full-size streams would cost real CPU.
            h, w = frame.shape[:2]
            scale = min(self.video.width() / w, self.video.height() / h, 1)
            if scale < 1:
                frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                                   interpolation=cv2.INTER_AREA)
            frame = enhance.apply(frame)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, _ = rgb.shape
        image = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
        # Fast scaling: with up to 12 tiles, smooth scaling costs real CPU.
        self.video.setPixmap(QPixmap.fromImage(image).scaled(
            self.video.size(), Qt.KeepAspectRatio, Qt.FastTransformation))


class EnhanceBadge(QWidget):
    """Chip naming the enhancement filters in use, with a busy bar while a change is being applied."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(
            "EnhanceBadge { background: rgba(37, 125, 224, 200); border-radius: 4px; }"
            " QLabel { color: white; font-size: 10px; font-weight: 600; background: transparent; }"
            " QProgressBar { background: rgba(255, 255, 255, 70); border: none; border-radius: 2px; }"
            " QProgressBar::chunk { background: white; border-radius: 2px; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(6)
        self.label = QLabel()
        layout.addWidget(self.label)
        self.bar = QProgressBar(maximum=0, textVisible=False)  # maximum 0 = busy animation
        self.bar.setFixedSize(36, 4)
        self.bar.hide()
        layout.addWidget(self.bar)
        self.pending = False
        self.anchor = None  # (right, bottom) when floating over a video, so it grows left and up
        # The bar only appears when the new picture is slow (>150 ms), so quick changes don't flicker.
        self.slow = QTimer(self, singleShot=True, interval=150, timeout=self.show_bar)
        self.give_up = QTimer(self, singleShot=True, interval=10000, timeout=self.done)  # e.g. stream down
        self.refresh()

    def refresh(self):
        names = [enhance.LABELS[k] for k in enhance.ORDER if enhance.enabled[k]]
        self.label.setText("Enhanced: " + " → ".join(names) if names else "Enhancements off")
        self.setVisible(bool(names) or self.pending)
        self.adjustSize()

    def place(self, right, bottom):
        self.anchor = (right, bottom)
        self.move(right - self.width(), bottom - self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.anchor:
            self.place(*self.anchor)

    def show_bar(self):
        self.bar.show()
        self.adjustSize()

    def start_busy(self):
        self.pending = True
        self.refresh()
        self.slow.start()
        self.give_up.start()

    def done(self):
        """Call when a picture with the current filters is on screen."""
        if self.pending:
            self.pending = False
            self.slow.stop()
            self.give_up.stop()
            self.bar.hide()
            self.refresh()


class MonitorGridWindow(QMainWindow):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Monitor Grid")
        self.main = main_window
        self.readers = {}    # streams this window opened (camera -> StreamReader)
        main_window.grid_readers = self.readers  # playing streams need no status request
        self.tiles = []
        self.page = 0
        self.page_names = []

        # Left: search + camera list with status dots.
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("<b>CCTV</b>"))
        self.search = QLineEdit(placeholderText="Search CCTV...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.search_changed)
        left_layout.addWidget(self.search)
        self.listing = QListWidget()
        self.listing.itemClicked.connect(self.jump_to)
        left_layout.addWidget(self.listing, 1)

        # Right: toolbar, grid, pager.
        right = QWidget()
        right.setStyleSheet(TILE_STYLE)
        right_layout = QVBoxLayout(right)
        bar = QHBoxLayout()
        self.summary = QLabel()
        bar.addWidget(self.summary)
        bar.addStretch()
        bar.addWidget(QLabel("Source:"))
        self.source = QComboBox()
        fill_combo(self.source, ALL_SOURCES, [source_of(c) for c in self.main.cameras.values()], DEFAULT_SOURCE)
        self.source.currentIndexChanged.connect(self.source_changed)
        self.main.grid_source = self.source.currentData()
        self.main.source_chosen()
        bar.addWidget(self.source)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Group:"))
        self.group = QComboBox()
        self.group.setMaxVisibleItems(25)
        self.fill_groups()
        self.group.currentIndexChanged.connect(self.search_changed)
        bar.addWidget(self.group)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Per page:"))
        self.per_page = QComboBox()
        self.per_page.addItems([str(n) for n in PER_PAGE_CHOICES])
        self.per_page.setCurrentText("4")
        self.per_page.currentTextChanged.connect(lambda: self.go_to(0))
        bar.addWidget(self.per_page)
        right_layout.addLayout(bar)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        right_layout.addWidget(self.grid_host, 1)
        self.empty = QLabel("No online cameras match.", alignment=Qt.AlignCenter)
        self.empty.setStyleSheet("color: gray;")
        right_layout.addWidget(self.empty, 1)
        self.pager = QHBoxLayout()
        bottom = QHBoxLayout()  # pager in the middle, enhancement badge in the bottom-right corner
        bottom.addLayout(self.pager, 1)
        self.enh_badge = EnhanceBadge()
        bottom.addWidget(self.enh_badge, 0, Qt.AlignRight | Qt.AlignVCenter)
        right_layout.addLayout(bottom)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        self.split = split
        self.setCentralWidget(split)

        self.shown_status = None
        self.items = {}
        for name in self.main.cameras:  # built once; refresh only updates dots
            item = QListWidgetItem(name)
            self.listing.addItem(item)
            self.items[name] = item
        self.refresh(force=True)
        QTimer(self, interval=40, timeout=self.update_tiles).start()  # ~25 fps
        QTimer(self, interval=1000, timeout=self.refresh).start()     # status changes

    def showEvent(self, event):
        super().showEvent(event)
        w = self.split.width()
        self.split.setSizes([w // 4, w - w // 4])

    # Data ----------------------------------------------------------------

    def online(self):
        """Cameras for the grid: matching the search and not known to be down
        (cameras still being checked are included so the grid fills at once)."""
        return [n for n in self.main.cameras
                if self.matches(n) and self.main.status[n][0] is not False]

    def in_source(self, name):
        source = self.source.currentData()
        return source == ALL_SOURCES or source_of(self.main.cameras[name]) == source

    def matches(self, name):
        group = self.group.currentData()
        return (all(w in name.lower() for w in self.search.text().lower().split())
                and self.in_source(name)
                and (group == ALL_GROUPS or group_of(name) == group))

    def fill_groups(self):
        """Groups (and their counts) of the chosen source only."""
        fill_combo(self.group, ALL_GROUPS, [group_of(n) for n in self.main.cameras if self.in_source(n)])

    def source_changed(self):
        self.main.grid_source = self.source.currentData()  # its cameras get status checks too
        self.main.source_chosen()
        self.fill_groups()
        self.search_changed()

    def page_size(self):
        return int(self.per_page.currentText())

    # Building ------------------------------------------------------------

    def refresh(self, force=False):
        status = dict(self.main.status)
        if not force and status == self.shown_status:
            return
        previous, self.shown_status = self.shown_status or {}, status
        for name, item in self.items.items():
            if status[name] != previous.get(name):
                item.setIcon(self.main.status_icon(name))
                item.setToolTip(self.main.status_text(name))
        self.go_to(self.page)

    def search_changed(self):
        for name, item in self.items.items():
            item.setHidden(not self.matches(name))
        self.go_to(0)

    def go_to(self, page):
        names = self.online()
        pages = max(1, math.ceil(len(names) / self.page_size()))
        self.page = min(max(0, page), pages - 1)
        start = self.page * self.page_size()
        page_names = names[start:start + self.page_size()]
        if page_names != self.page_names or not self.tiles:
            self.build_grid(page_names)
        else:
            for tile in self.tiles:
                tile.set_title(tile.name, self.main.status_dot(tile.name))
        self.build_pager(pages)
        self.summary.setText(f"{len(names)} online camera{'s' * (len(names) != 1)}"
                             f" · page {self.page + 1} of {pages}")

    def build_grid(self, page_names):
        self.page_names = page_names
        for tile in self.tiles:
            tile.setParent(None)
            tile.deleteLater()
        self.tiles = []
        # Open streams for this page, close the ones that left it.
        for name in list(self.readers):
            if name not in page_names:
                self.readers.pop(name).stop()
        for name in page_names:
            if name not in self.readers and name not in self.main.readers:
                self.readers[name] = StreamReader(self.main.cameras[name]["url"]).start()
        # Responsive: as square as possible for the cameras on this page.
        n = len(page_names)
        cols = math.ceil(math.sqrt(n)) if n else 1
        rows = math.ceil(n / cols) if n else 1
        for i, name in enumerate(page_names):
            tile = Tile(name, self.main.status_dot(name))
            self.grid.addWidget(tile, i // cols, i % cols)
            self.tiles.append(tile)
        for r in range(4):
            self.grid.setRowStretch(r, 1 if r < rows else 0)
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        self.grid_host.setVisible(n > 0)
        self.empty.setVisible(n == 0)

    def build_pager(self, pages):
        while self.pager.count():
            widget = self.pager.takeAt(0).widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        self.pager.addStretch()
        prev = QPushButton("‹ Prev", enabled=self.page > 0)
        prev.clicked.connect(lambda: self.go_to(self.page - 1))
        self.pager.addWidget(prev)
        for p in page_numbers(self.page, pages):
            if p is None:
                self.pager.addWidget(QLabel("…"))
                continue
            btn = QPushButton(str(p + 1), checkable=True, checked=p == self.page)
            btn.setFixedWidth(36)
            btn.clicked.connect(lambda _=False, p=p: self.go_to(p))
            self.pager.addWidget(btn)
        nxt = QPushButton("Next ›", enabled=self.page < pages - 1)
        nxt.clicked.connect(lambda: self.go_to(self.page + 1))
        self.pager.addWidget(nxt)
        self.pager.addStretch()

    def jump_to(self, item):
        names = self.online()
        if item.text() in names:
            self.go_to(names.index(item.text()) // self.page_size())

    # Playback ------------------------------------------------------------

    def update_tiles(self):
        for tile in self.tiles:
            reader = self.readers.get(tile.name) or self.main.readers.get(tile.name)
            if reader is None:  # the main window let go of a stream we shared
                reader = self.readers[tile.name] = StreamReader(self.main.cameras[tile.name]["url"]).start()
            frame_id, frame = reader.read()
            if frame is not None and frame_id != tile.last_id:
                tile.last_id = frame_id
                tile.show_frame(frame)
        if all(tile.last_id is not None for tile in self.tiles):
            self.enh_badge.done()

    def closeEvent(self, event):
        StreamReader.stop_all(self.readers.values())
        self.readers.clear()
        self.main.grid_readers = {}
        self.main.grid_source = None
        super().closeEvent(event)


if __name__ == "__main__":  # self-check: python grid_view.py
    assert group_of("Cicadas - Cikutra 01") == "CICADAS CIKUTRA"
    assert group_of("TAMAN TEGALEGA_01") == group_of("taman-tegalega 02") == "TAMAN TEGALEGA"
    assert group_of("SP LIMA") == "SP LIMA" and group_of("SP SAMSAT") == "SP SAMSAT"
    assert group_of("CCTV SIMPANG DAGO") == group_of("CCTV JL. DAGO") == "CCTV DAGO"
    assert group_of("CCTV JLN. ABC") == group_of("cctv jalan abc_01") == "CCTV ABC"
    assert page_numbers(0, 3) == [0, 1, 2]
    assert page_numbers(50, 436) == [0, None, 48, 49, 50, 51, 52, None, 435]
    print("ok")
