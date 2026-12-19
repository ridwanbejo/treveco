"""Treveco: live CCTV viewer with vehicle counting.

Camera list on the left, video in the middle, traffic stats on the right.
"""
import argparse
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import cv2
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QFileDialog, QLabel, QLineEdit, QMainWindow, QMessageBox,
    QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from cameras import CAMERAS, source_of
from counter import CountingSession
import enhance
import theme
from grid_view import ALL_SOURCES, DEFAULT_SOURCE, EnhanceBadge, MonitorGridWindow, fill_combo
from session_view import SessionWindow
from stats import LogPanel, SavedSession, StatsPanel
from stream import StreamReader, check_stream

STATUS_COLORS = {True: "#2e9d4f", False: "#d93025", None: "#a1a1a6"}  # active, inactive, not checked yet
STATUS_TTL = 6 * 3600  # seconds a camera's status is trusted before it is checked again
DEVICES = {"cpu": "CPU", "gpu": "GPU (Apple Silicon or NVIDIA)",
           "both": "Both: split counting sessions between CPU and GPU"}
CHECK_GAP = 0.5     # seconds between two requests, one at a time, so the servers never see a burst
# Detector for counting: COCO-trained, so all share the same vehicle classes.
# Ultralytics downloads a model the first time it's used (yolo26 needs ultralytics >= 8.4).

# MODELS = {"yolo11n.pt": "5 MB", "yolo26n.pt": "6 MB", "yolo26s.pt": "20 MB",
#           "yolo26m.pt": "44 MB", "yolo26l.pt": "53 MB", "yolo26x.pt": "119 MB"}

MODELS = {"yolo11n.pt": "5 MB", "yolo26n.pt": "6 MB", "yolo26s.pt": "20 MB"}
DEFAULT_MODEL = "yolo11n.pt"
APP_NAME = "Treveco"
REFRESH_COOLDOWN = 300  # seconds before View > Refresh CCTV Status can be used again
_ICONS = {}


def dot_icon(color):
    if color in _ICONS:  # 436 buttons share three icons
        return _ICONS[color]
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(3, 3, 10, 10)
    painter.end()
    _ICONS[color] = QIcon(pixmap)
    return _ICONS[color]



class MainWindow(QMainWindow):
    def __init__(self, cameras):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.cameras = cameras
        self.current = None
        self.readers = {}   # camera -> StreamReader (kept alive while counting)
        self.sessions = {}  # camera -> latest CountingSession
        self.shown = None   # (source, frame id) last drawn
        self.busy = None    # (dialog, "start"/"stop", session) while a popup shows
        self.status = {name: (None, "not checked yet: choose its source to check it")
                       for name in cameras}  # name -> (active, detail)
        self.checked_at = {}   # name -> time.monotonic() of the last check; kept in memory only
        self.check_source = None  # sources whose cameras get checked: the main window's ...
        self.grid_source = None   # ... and the Monitor Grid's (set by the grid)
        self.wake = threading.Event()  # set to make the checker re-plan now
        self.shown_status = {}
        self.cam_filter = "all"

        # Left sidebar: one button per camera.
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("<b>CCTV</b>"))
        self.search = QLineEdit(placeholderText="Search CCTV...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_cameras)
        left_layout.addWidget(self.search)
        self.source = QComboBox(toolTip="Source site")
        fill_combo(self.source, ALL_SOURCES, [source_of(c) for c in cameras.values()], DEFAULT_SOURCE)
        self.source.currentIndexChanged.connect(self.filter_cameras)
        left_layout.addWidget(self.source)
        self.count_label = QLabel(styleSheet="color: gray;")
        left_layout.addWidget(self.count_label)
        self.no_match = QLabel("No camera found", styleSheet="color: gray;")
        self.no_match.hide()
        # Buttons live in a scroll area: hundreds of cameras must not stretch the window.
        button_box = QWidget()
        button_layout = QVBoxLayout(button_box)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(2)
        button_scroll = QScrollArea(widgetResizable=True, frameShape=QScrollArea.NoFrame)
        button_scroll.setWidget(button_box)
        button_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # long names: see tooltip
        left_layout.addWidget(button_scroll, 1)
        self.buttons = QButtonGroup(self)
        for name in cameras:
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setToolTip(name)
            btn.setStyleSheet("text-align: left; padding: 4px 6px;")  # dot on the left of the name
            btn.setProperty("camera", name)
            btn.clicked.connect(lambda _=False, n=name: self.open_camera(n))
            self.buttons.addButton(btn)
            button_layout.addWidget(btn)
        button_layout.addWidget(self.no_match)
        button_layout.addStretch()

        # Middle: the video, centered and scaled to fit.
        self.video = QLabel("Select a camera")
        self.video.setAlignment(Qt.AlignCenter)
        self.video.setStyleSheet("background: black; color: #aaa;")
        self.video.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        # Badge over the top-left corner of the video while this camera is counted.
        self.badge = QLabel(self.video)
        self.badge.setStyleSheet("color: white; background: rgba(200, 30, 30, 210); border-radius: 6px;"
                                 " padding: 4px 10px; font-weight: 700;")
        self.badge.move(12, 12)
        self.badge.hide()
        self.enh_badge = EnhanceBadge(self.video)  # bottom-right: which enhancements are on
        self.enh_pool = ThreadPoolExecutor(1)
        self.enh_job = None  # Future of the frame being enhanced
        self.enh_gen = 0     # bumped on every filter change

        # Right sidebar: stats on top, tracking log below, divider draggable.
        self.stats = StatsPanel()
        stats_scroll = QScrollArea(widgetResizable=True, frameShape=QScrollArea.NoFrame)
        stats_scroll.setWidget(self.stats)
        self.logs = LogPanel()
        self.right_panel = QSplitter(Qt.Vertical)
        self.right_panel.addWidget(stats_scroll)
        self.right_panel.addWidget(self.logs)
        self.right_panel.setSizes([330, 570])

        splitter = QSplitter(Qt.Horizontal)
        for w in (left, self.video, self.right_panel):
            splitter.addWidget(w)
        splitter.setStretchFactor(1, 1)  # extra space goes to the video
        splitter.setSizes([270, 850, 400])
        self.setCentralWidget(splitter)

        menu = self.menuBar()
        about_action = QAction(f"&About {APP_NAME}", self, triggered=self.show_about)
        if sys.platform == "darwin":  # Qt moves an AboutRole action into the macOS app menu
            about_action.setMenuRole(QAction.AboutRole)
        else:
            menu.addMenu(APP_NAME).addAction(about_action)
        file_menu = menu.addMenu("&File")
        if sys.platform == "darwin":
            file_menu.addAction(about_action)  # needs a menu to be merged from; not shown under File
        file_menu.addAction(QAction("&View Tracking Session...", self,
                                    shortcut=QKeySequence.Open, triggered=self.open_session))
        self.save_action = QAction("&Save Tracking Session...", self,
                                   shortcut=QKeySequence.Save, triggered=self.save_session)
        file_menu.addAction(self.save_action)
        file_menu.addSeparator()
        exit_action = QAction("E&xit", self, shortcut=QKeySequence.Quit, triggered=self.close)
        exit_action.setMenuRole(QAction.NoRole)  # keep it under File on macOS too
        file_menu.addAction(exit_action)

        view_menu = menu.addMenu("&View")
        cctv_menu = view_menu.addMenu("CCTV")
        filters = QActionGroup(self)
        for label, key in (("All", "all"), ("Active only", "active"), ("Inactive only", "inactive")):
            action = QAction(label, self, checkable=True, checked=key == "all")
            action.triggered.connect(lambda _=False, k=key: self.set_camera_filter(k))
            filters.addAction(action)
            cctv_menu.addAction(action)
        self.refresh_action = QAction("Refresh CCTV Status", self, triggered=self.refresh_status)
        view_menu.addAction(self.refresh_action)
        view_menu.addSeparator()
        for label, panel in (("CCTV List", left), ("Traffic Stats", self.right_panel),
                             ("Tracking Logs", self.logs)):
            action = QAction(label, self, checkable=True, checked=True)
            action.toggled.connect(panel.setVisible)
            view_menu.addAction(action)

        settings_menu = menu.addMenu("&Settings")
        theme_menu = settings_menu.addMenu("&Theme")
        themes = QActionGroup(self)
        for label, dark in (("Dark Mode", True), ("Light Mode", False)):
            action = QAction(label, self, checkable=True, checked=theme.is_dark() == dark)
            action.triggered.connect(lambda _=False, d=dark: self.set_theme(d))
            themes.addAction(action)
            theme_menu.addAction(action)

        tracking_settings = settings_menu.addMenu("T&racking")
        model_menu = tracking_settings.addMenu("YOLO Models")
        models = QActionGroup(self)
        self.model = theme.settings().value("model", DEFAULT_MODEL)
        if self.model not in MODELS:
            self.model = DEFAULT_MODEL
        for name, size in MODELS.items():
            label = f"{name}  ({size}{', default' if name == DEFAULT_MODEL else ''})"
            action = QAction(label, self, checkable=True, checked=name == self.model)
            action.triggered.connect(lambda _=False, n=name: self.set_model(n))
            models.addAction(action)
            model_menu.addAction(action)

        device_menu = tracking_settings.addMenu("Run Detection On")
        devices = QActionGroup(self)
        self.device = theme.settings().value("device", "cpu")
        if self.device not in DEVICES:
            self.device = "cpu"
        for key, label in DEVICES.items():
            action = QAction(label, self, checkable=True, checked=key == self.device)
            action.triggered.connect(lambda _=False, k=key: self.set_device(k))
            devices.addAction(action)
            device_menu.addAction(action)

        enhance_menu = settings_menu.addMenu("&Enhancements")
        for key in enhance.ORDER:  # menu order = the order the filters are applied
            enhance.enabled[key] = theme.settings().value(f"enhance/{key}", False, type=bool)
            action = QAction(enhance.LABELS[key], self, checkable=True, checked=enhance.enabled[key])
            action.toggled.connect(lambda on, k=key: self.set_enhancement(k, on))
            enhance_menu.addAction(action)

        tracking_menu = menu.addMenu("&Tracking")
        self.start_action = QAction("Start Counting", self, triggered=self.start_counting)
        self.stop_action = QAction("Stop Counting", self, triggered=self.stop_counting)
        tracking_menu.addAction(self.start_action)
        tracking_menu.addAction(self.stop_action)

        window_menu = menu.addMenu("&Window")
        window_menu.addAction(QAction("Monitor Grid", self, shortcut="Ctrl+G", triggered=self.open_grid))

        QTimer(self, interval=15, timeout=self.update_frame).start()
        QTimer(self, interval=500, timeout=self.update_stats).start()

        self.update_status_dots()
        self.check_source = self.source.currentData()
        self.grid_readers = {}  # streams the Monitor Grid has open (it sets this)
        threading.Thread(target=self._check_cameras, daemon=True).start()

        first = self.buttons.buttons()[0]
        first.setChecked(True)
        first.click()

    # Camera status -------------------------------------------------------

    def _check_one(self, name):
        """Returns True when it had to ask the camera's server."""
        reader = self.readers.get(name) or self.grid_readers.get(name)
        if reader and reader.read()[1] is not None and reader.fresh():
            active, detail, asked = True, "receiving video", False  # playing now: no request needed
        else:
            (active, detail), asked = check_stream(self.cameras[name]["url"]), True
        self.status[name] = (active, f"{detail} (checked {datetime.now():%H:%M:%S})")
        return asked

    def _in_checked_sources(self, name):
        sources = {self.check_source, self.grid_source}
        return ALL_SOURCES in sources or source_of(self.cameras[name]) in sources

    def _check_cameras(self):
        """Background loop (daemon thread, so quitting never waits for it). Checks only
        the cameras of the source chosen in the main window or the Monitor Grid, one at
        a time with a pause between cameras. A result is kept for 6 hours, so switching
        back to a source asks nothing again. The camera on screen goes first."""
        while True:
            self.wake.clear()
            now = time.monotonic()
            due = [n for n in self.cameras if self._in_checked_sources(n)
                   and now - self.checked_at.get(n, -STATUS_TTL) >= STATUS_TTL]
            due.sort(key=lambda n: n != self.current)
            for name in due:
                if self.wake.is_set():
                    break  # source changed or refresh asked: plan again
                if self._check_one(name):
                    time.sleep(CHECK_GAP)
                self.checked_at[name] = time.monotonic()
            else:
                self.wake.wait(60)  # then look again for results older than 6 hours

    def source_chosen(self):
        """A Source dropdown changed: check that source's cameras that aren't fresh."""
        self.wake.set()

    def refresh_status(self):
        for name in self.cameras:  # forget the cached results of the chosen source(s)
            if self._in_checked_sources(name):
                self.checked_at.pop(name, None)
        self.wake.set()
        self.refresh_action.setEnabled(False)  # cooldown, so it can't be used to hammer the servers
        QTimer.singleShot(REFRESH_COOLDOWN * 1000, lambda: self.refresh_action.setEnabled(True))

    def status_icon(self, name):
        return dot_icon(STATUS_COLORS[self.status[name][0]])

    def status_dot(self, name):
        return f'<span style="color:{STATUS_COLORS[self.status[name][0]]}">●</span>'

    def status_text(self, name):
        active, detail = self.status[name]
        return f"{name}\n{ {True: 'Active', False: 'Inactive', None: 'Not checked'}[active] }: {detail}"

    def show_about(self):
        QMessageBox.about(self, f"About {APP_NAME}", about_html())

    def open_grid(self):
        grids = self.findChildren(MonitorGridWindow)
        if grids:  # one grid window is enough; bring it forward
            grids[0].raise_()
            grids[0].activateWindow()
            return
        grid = MonitorGridWindow(self)
        screen = self.screen().availableGeometry()
        grid.resize(int(screen.width() * 0.85), int(screen.height() * 0.85))
        grid.show()

    def update_status_dots(self):
        if self.status == self.shown_status:
            return
        previous, self.shown_status = self.shown_status, dict(self.status)
        for btn in self.buttons.buttons():
            name = btn.property("camera")
            if self.status[name] != previous.get(name) or btn.icon().isNull():
                btn.setIcon(self.status_icon(name))
                btn.setToolTip(self.status_text(name))
        self.filter_cameras()

    def set_camera_filter(self, key):
        self.cam_filter = key
        self.filter_cameras()

    # Cameras -------------------------------------------------------------

    def open_camera(self, name):
        self.current = name
        if name not in self.readers:
            self.readers[name] = StreamReader(self.cameras[name]["url"]).start()
        # Free streams nobody is watching or counting.
        for other in list(self.readers):
            session = self.sessions.get(other)
            if other != name and not (session and session.running):
                self.readers.pop(other).stop()
        self.setWindowTitle(f"{APP_NAME} - {name}")
        self.video.clear()
        self.video.setText(f"Connecting to {name}...")
        self.shown = None
        self.update_stats()

    def set_theme(self, dark):
        theme.apply(dark)
        for window in self.findChildren(SessionWindow):
            window.restyle()

    def filter_cameras(self, _text=None):
        words = self.search.text().lower().split()
        wanted = {"all": None, "active": True, "inactive": False}[self.cam_filter]
        source = self.source.currentData()
        if source != self.check_source:
            self.check_source = source
            self.source_chosen()
        shown = 0
        for btn in self.buttons.buttons():
            name = btn.property("camera")
            active = self.status[name][0]
            match = (all(w in btn.text().lower() for w in words) and (wanted is None or active is wanted)
                     and source in (ALL_SOURCES, source_of(self.cameras[name])))
            btn.setVisible(match)
            shown += match
        self.no_match.setVisible(shown == 0)
        states = [st[0] for n, st in self.status.items()
                  if source in (ALL_SOURCES, source_of(self.cameras[n]))]
        self.count_label.setText(f"{shown} shown · {states.count(True)} active · "
                                 f"{states.count(False)} inactive · {states.count(None)} not checked")

    def update_frame(self):
        if self.enh_job is not None:  # a frame is being enhanced on the worker thread
            if not self.enh_job.done():
                return  # skip new frames meanwhile, so a slow filter never builds a backlog
            job, self.enh_job = self.enh_job, None
            self.draw_frame(job.result(), job.gen == self.enh_gen)
            return
        session = self.sessions.get(self.current)
        if session and session.running and session.annotated is not None:
            source = session  # show detection boxes while counting
            frame_id, frame = session.latest()
        else:
            source = self.readers.get(self.current)
            if source is None:
                return
            frame_id, frame = source.read()
        if frame is None or self.shown == (id(source), frame_id):
            return
        self.shown = (id(source), frame_id)
        if any(enhance.enabled.values()):
            # Off the UI thread, so the window (and the loading bar) stay responsive.
            self.enh_job = self.enh_pool.submit(enhance.apply, frame)
            self.enh_job.gen = self.enh_gen
        else:
            self.draw_frame(frame)

    def draw_frame(self, frame, current=True):
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, _ = rgb.shape
        image = QImage(rgb.data, w, h, 3 * w, QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(image).scaled(
            self.video.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.video.setPixmap(pixmap)
        # Keep the badges on the picture itself, not on the black bars around it.
        self.badge.move((self.video.width() - pixmap.width()) // 2 + 12,
                        (self.video.height() - pixmap.height()) // 2 + 12)
        self.enh_badge.place((self.video.width() + pixmap.width()) // 2 - 8,
                             (self.video.height() + pixmap.height()) // 2 - 8)
        if current:  # this picture already has the latest filter choice
            self.enh_badge.done()

    # Counting ------------------------------------------------------------

    def set_enhancement(self, key, on):
        enhance.enabled[key] = on
        self.enh_gen += 1
        theme.settings().setValue(f"enhance/{key}", on)
        self.shown = None  # redraw now, even if the stream is between frames
        if self.current in self.readers or self.current in self.sessions:
            self.enh_badge.start_busy()
        else:
            self.enh_badge.refresh()
        for grid in self.findChildren(MonitorGridWindow):
            grid.enh_badge.start_busy()
            for tile in grid.tiles:
                tile.last_id = None

    def set_model(self, name):
        self.model = name
        theme.settings().setValue("model", name)
        if any(s.alive for s in self.sessions.values()):  # never swap a detector mid-count
            QMessageBox.information(self, "YOLO model", f"Counting that is already running keeps its model.\n"
                                    f"{name} will be used the next time you start counting.")

    def set_device(self, key):
        self.device = key
        theme.settings().setValue("device", key)
        if any(s.alive for s in self.sessions.values()):  # a running detector keeps its device
            QMessageBox.information(self, "Run Detection On", "Counting that is already running keeps its "
                                    f"device.\n{DEVICES[key]} is used the next time you start counting.")

    def next_device(self):
        """CPU or GPU for a new counting session. Both: whichever runs fewer sessions now, GPU first."""
        if self.device != "both":
            return self.device
        busy = [s.device for s in self.sessions.values() if s.alive]
        return "gpu" if busy.count("gpu") <= busy.count("cpu") else "cpu"

    def start_counting(self):
        name = self.current
        cam = self.cameras[name]
        self.sessions[name] = CountingSession(name, cam["url"], self.readers[name],
                                              incoming=cam.get("incoming", (0, 1)), model=self.model,
                                              device=self.next_device()).start()
        self.show_busy("start", self.sessions[name], f"Starting tracking...\nLoading the vehicle detector "
                       f"{self.model} (downloads {MODELS[self.model]} the first time).")
        self.update_stats()

    def stop_counting(self, session=None):
        session = session or self.sessions.get(self.current)
        if session:
            session.stop()
            self.show_busy("stop", session, "Stopping tracking...")
        self.update_stats()

    def show_busy(self, kind, session, text):
        """Non-modal popup with a busy bar, so Exit and the rest keep working."""
        self.hide_busy()
        dialog = QProgressDialog(text, "Cancel", 0, 0, self)
        dialog.setWindowTitle(APP_NAME)
        dialog.setWindowModality(Qt.NonModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        if kind == "start":  # Cancel gives up on starting
            dialog.canceled.connect(lambda: self.stop_counting(session))
        else:
            dialog.setCancelButton(None)
        dialog.show()
        self.busy = (dialog, kind, session)

    def hide_busy(self):
        if self.busy:
            dialog = self.busy[0]
            self.busy = None
            dialog.hide()  # hide, not close: close() would emit canceled
            dialog.deleteLater()

    def check_busy(self):
        if not self.busy:
            return
        dialog, kind, session = self.busy
        if kind == "stop":
            if not session.alive:
                self.hide_busy()
        elif session.error:
            self.hide_busy()
            QMessageBox.warning(self, "Tracking failed", session.error)
        elif session.status == "counting" or not session.alive:
            self.hide_busy()
        elif session.status == "waiting for video":
            dialog.setLabelText(f"Starting tracking...\nWaiting for video from {session.camera}.")

    def open_session(self):
        path, _ = QFileDialog.getOpenFileName(self, "View Tracking Session", "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                session = SavedSession(json.load(f))
        except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
            QMessageBox.warning(self, "Cannot open session", f"{path}\n\nNot a valid tracking session: {e}")
            return
        # One window per opened file, sized to most of the screen.
        window = SessionWindow(session, self)
        screen = self.screen().availableGeometry()
        window.resize(int(screen.width() * 0.85), int(screen.height() * 0.85))
        window.show()

    def save_session(self):
        session = self.sessions.get(self.current)
        if not session:
            return
        stamp = session.started_at.strftime("%Y%m%d-%H%M%S")
        default = f"{re.sub(r'[^A-Za-z0-9]+', '-', session.camera).strip('-')}-{stamp}.json"
        path, _ = QFileDialog.getSaveFileName(self, "Save Tracking Session", default, "JSON (*.json)")
        if not path:
            return
        data = session.to_dict()
        data["saved_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            QMessageBox.warning(self, "Save failed", str(e))

    def update_stats(self):
        self.check_busy()
        self.update_status_dots()
        session = self.sessions.get(self.current)
        running = bool(session and session.running)
        self.start_action.setEnabled(self.current is not None and not running)
        self.stop_action.setEnabled(running)
        self.save_action.setEnabled(session is not None)
        if running:
            # The dot blinks with the 0.5 s stats timer, like a recording light.
            self.blink = not getattr(self, "blink", False)
            elapsed = str(datetime.now() - session.started_at).split(".")[0]
            self.badge.setText(f"{'●' if self.blink else '○'}  TRACKING  {elapsed}")
            self.badge.adjustSize()
        self.badge.setVisible(running)
        others = [n for n, s in self.sessions.items() if s.running and n != self.current]
        self.stats.show_session(self.current, session, others)
        self.logs.show_session(session)

    def closeEvent(self, event):
        # Exit menu, Cmd/Ctrl+Q and the window's close button all end here.
        self.hide_busy()
        for grid in self.findChildren(MonitorGridWindow):
            grid.close()  # stops the grid's own streams
        for session in self.sessions.values():
            session.stop(timeout=2)
        StreamReader.stop_all(self.readers.values())
        self.enh_pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def set_macos_app_name(name):
    """Rename the macOS app menu, which shows the bundle name ("Python") when run from source.

    Must run before QApplication exists. Uses only ctypes, so no PyObjC needed.
    """
    import ctypes
    import ctypes.util
    objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
    ctypes.cdll.LoadLibrary(ctypes.util.find_library("Foundation"))
    vp = ctypes.c_void_p
    objc.objc_getClass.restype, objc.objc_getClass.argtypes = vp, [ctypes.c_char_p]
    objc.sel_registerName.restype, objc.sel_registerName.argtypes = vp, [ctypes.c_char_p]
    addr = ctypes.cast(objc.objc_msgSend, vp).value  # one typed prototype per call shape (arm64 needs it)
    send = ctypes.CFUNCTYPE(vp, vp, vp)(addr)
    send_str = ctypes.CFUNCTYPE(vp, vp, vp, ctypes.c_char_p)(addr)
    send_sel = ctypes.CFUNCTYPE(ctypes.c_bool, vp, vp, vp)(addr)
    send_2 = ctypes.CFUNCTYPE(None, vp, vp, vp, vp)(addr)
    sel = objc.sel_registerName
    nsstring = lambda text: send_str(objc.objc_getClass(b"NSString"), sel(b"stringWithUTF8String:"), text.encode())
    bundle = send(objc.objc_getClass(b"NSBundle"), sel(b"mainBundle"))
    for getter in (b"localizedInfoDictionary", b"infoDictionary"):
        info = send(bundle, sel(getter))
        # an immutable dictionary would raise an Objective-C exception, which kills the app
        if info and send_sel(info, sel(b"respondsToSelector:"), sel(b"setObject:forKey:")):
            send_2(info, sel(b"setObject:forKey:"), nsstring(name), nsstring("CFBundleName"))


def about_html():
    """About text with the versions actually installed (read from package metadata, no heavy imports)."""
    from importlib.metadata import PackageNotFoundError, version
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import qVersion

    def pkg(name):
        try:
            return version(name)
        except PackageNotFoundError:
            return "not installed"

    stack = [
        ("Python", sys.version.split()[0]),
        ("PySide6 (Qt)", f"{pyside_version} (Qt {qVersion()})"),
        ("OpenCV", cv2.__version__),
        ("Ultralytics YOLO", pkg("ultralytics")),
        ("PyTorch", pkg("torch")),
        ("ByteTrack (lap)", pkg("lap")),
    ]
    rows = "".join(f"<tr><td>{n}</td><td>&nbsp;&nbsp;{v}</td></tr>" for n, v in stack)
    return (f"<h2>{APP_NAME}</h2>"
            "<p>Watches live HLS CCTV streams from Bandung-area city cameras and counts the "
            "vehicles passing by: cars, motorcycles, bicycles, buses and trucks, split into "
            "incoming and leaving, with direction, a tracking log, a multi-camera monitor "
            "grid and saved sessions with charts.</p>"
            f"<p><b>Key stack</b></p><table>{rows}</table>"
            "<p>Detection: YOLO (COCO-pretrained), tracking: ByteTrack.</p>")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", action="append", default=[],
                        help="Extra stream URL or video file to list (can repeat)")
    args = parser.parse_args()
    cameras = dict(CAMERAS)
    cameras.update({url: {"url": url, "incoming": (0, 1)} for url in args.url})

    if sys.platform == "darwin":
        try:
            set_macos_app_name(APP_NAME)
        except Exception as exc:  # cosmetic only: never stop the app from starting
            print(f"Could not rename the macOS app menu: {exc}")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    theme.apply(theme.saved_is_dark(), remember=False)
    loading = QProgressDialog(f"Loading all CCTVs ({len(cameras)})...", None, 0, 0)
    loading.setWindowTitle(APP_NAME)
    loading.setMinimumDuration(0)
    loading.show()
    for _ in range(5):  # let the popup paint before the window is built
        app.processEvents()
    window = MainWindow(cameras)
    window.showMaximized()
    loading.close()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
