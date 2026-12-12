"""Window for viewing a saved tracking session: stats and graphs on the left
(3/4 of the width), tracking log on the right (1/4)."""
import math
from collections import Counter
from datetime import datetime, timedelta

from PySide6.QtCharts import (
    QBarCategoryAxis, QBarSet, QChart, QChartView, QDateTimeAxis,
    QHorizontalBarSeries, QLineSeries, QValueAxis,
)
from PySide6.QtCore import QDateTime, QMargins, QPointF, Qt
from PySide6.QtGui import QColor, QCursor, QFont, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMainWindow, QScrollArea, QSplitter, QToolTip,
    QVBoxLayout, QWidget,
)

from counter import CLASSES
import theme
from stats import IN_COLOR, OUT_COLOR, LogPanel, StatsPanel

CARD_STYLE = """
QFrame#timecard { background: palette(base); border: 1px solid palette(mid); border-radius: 8px; }
QLabel#icon { font-size: 20px; border-radius: 16px; min-width: 32px; max-width: 32px;
              min-height: 32px; max-height: 32px; qproperty-alignment: AlignCenter; }
QLabel#caption { color: gray; font-size: 10px; font-weight: 600; }
QLabel#value { font-size: 20px; font-weight: 700; }
QLabel#sub { color: gray; font-size: 11px; }
"""


def time_card(icon, color, caption, value, sub):
    """Small card: round colored icon, caption, big value, small line below."""
    card = QFrame(objectName="timecard")
    row = QHBoxLayout(card)
    row.setContentsMargins(12, 8, 12, 8)
    badge = QLabel(icon, objectName="icon")
    badge.setStyleSheet(f"background: {color}; color: white;")
    row.addWidget(badge)
    col = QVBoxLayout()
    col.setSpacing(0)
    for text, name in ((caption.upper(), "caption"), (value, "value"), (sub, "sub")):
        col.addWidget(QLabel(text, objectName=name))
    row.addLayout(col, 1)
    return card


def _chart(title, series, categories, horizontal=False):
    chart = QChart()
    chart.setTitle(title)
    chart.addSeries(series)
    chart.legend().setAlignment(Qt.AlignTop)
    chart.setAnimationOptions(QChart.NoAnimation)
    chart.setMargins(QMargins(4, 4, 4, 4))
    cat_axis, val_axis = QBarCategoryAxis(), QValueAxis()
    cat_axis.append(categories)
    small = QFont()
    small.setPointSize(9)
    cat_axis.setLabelsFont(small)
    top = max([s.at(i) for s in series.barSets() for i in range(s.count())] + [1])
    val_axis.setRange(0, top * 1.1)
    val_axis.setLabelFormat("%d")
    val_axis.applyNiceNumbers()
    val_axis.setLabelsFont(small)
    cat_axis.setGridLineVisible(False)
    if horizontal:
        chart.addAxis(val_axis, Qt.AlignBottom)
        chart.addAxis(cat_axis, Qt.AlignLeft)
    else:
        chart.addAxis(cat_axis, Qt.AlignBottom)
        chart.addAxis(val_axis, Qt.AlignLeft)
    series.attachAxis(cat_axis)
    series.attachAxis(val_axis)

    def hover(status, index, barset):
        if status:
            QToolTip.showText(QCursor.pos(), f"{categories[index]}\n{barset.label()}: {int(barset.at(index))}")
        else:
            QToolTip.hideText()
    series.hovered.connect(hover)
    view = QChartView(chart)
    view.setRenderHint(QPainter.Antialiasing)
    view.setMinimumSize(420, 240)  # below this Qt Charts shortens labels to "..."
    style_chart(chart)
    return view


def style_chart(chart):
    """Match the app theme; setTheme resets colors, so set ours again after it."""
    dark = theme.is_dark()
    chart.setTheme(QChart.ChartThemeDark if dark else QChart.ChartThemeLight)
    chart.setBackgroundRoundness(8)
    for axis in chart.axes(Qt.Horizontal) + chart.axes(Qt.Vertical):
        axis.setGridLineColor(QColor("#303030" if dark else "#e7e7e7"))  # recessive grid
    for series in chart.series():
        if isinstance(series, QLineSeries):
            pen = series.pen()
            pen.setWidth(2)
            pen.setColor(QColor(IN_COLOR if series.name() == "Incoming" else OUT_COLOR))
            series.setPen(pen)
            continue
        for bar_set, color in zip(series.barSets(), (IN_COLOR, OUT_COLOR)):
            bar_set.setColor(QColor(color))
            bar_set.setBorderColor(QColor("#191919" if dark else "#ffffff"))  # gap between bars


def _sets(incoming, leaving):
    sets = []
    for label, values in (("Incoming", incoming), ("Leaving", leaving)):
        s = QBarSet(label)
        s.append([float(v) for v in values])
        sets.append(s)
    return sets


def per_minute(events, start, end):
    """Counted vehicles per time bucket (1 minute, wider for long sessions)."""
    minutes = max(1, math.ceil((end - start).total_seconds() / 60))
    step = max(1, math.ceil(minutes / 60))
    n = math.ceil(minutes / step)
    inc, out = [0] * n, [0] * n
    for e in events:
        try:
            t = datetime.fromisoformat(e["time"])
        except (KeyError, ValueError):
            continue
        i = min(n - 1, max(0, int((t - start).total_seconds() // 60 // step)))
        (inc if e.get("flow") == "incoming" else out)[i] += 1
    times = [start + timedelta(minutes=i * step) for i in range(n)]
    return times, inc, out, step


def timeline_chart(title, times, incoming, leaving):
    """Line chart over a time axis. A time axis places its own few labels,
    so they never get squeezed into "..." like one label per bar does."""
    chart = QChart()
    chart.setTitle(title)
    chart.legend().setAlignment(Qt.AlignTop)
    chart.setMargins(QMargins(4, 4, 4, 4))
    x_axis, y_axis = QDateTimeAxis(), QValueAxis()
    x_axis.setFormat("HH:mm")
    x_axis.setTickCount(min(7, max(2, len(times))))
    x_axis.setRange(QDateTime(times[0]), QDateTime(times[-1] if len(times) > 1 else times[0] + timedelta(minutes=1)))
    y_axis.setRange(0, max(incoming + leaving + [1]) * 1.1)
    y_axis.setLabelFormat("%d")
    y_axis.applyNiceNumbers()
    small = QFont()
    small.setPointSize(9)
    chart.addAxis(x_axis, Qt.AlignBottom)
    chart.addAxis(y_axis, Qt.AlignLeft)
    for label, values in (("Incoming", incoming), ("Leaving", leaving)):
        series = QLineSeries(name=label)
        for t, v in zip(times, values):
            series.append(QPointF(QDateTime(t).toMSecsSinceEpoch(), v))
        series.setPointsVisible(len(times) <= 30)
        chart.addSeries(series)
        series.attachAxis(x_axis)
        series.attachAxis(y_axis)
        series.hovered.connect(lambda point, state, name=label: QToolTip.showText(
            QCursor.pos(), f"{QDateTime.fromMSecsSinceEpoch(int(point.x())).toString('HH:mm')}\n"
                           f"{name}: {round(point.y())}") if state else QToolTip.hideText())
    for axis in (x_axis, y_axis):
        axis.setLabelsFont(small)
    view = QChartView(chart)
    view.setRenderHint(QPainter.Antialiasing)
    view.setMinimumSize(420, 240)
    style_chart(chart)
    return view


class SessionWindow(QMainWindow):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Tracking Session - {session.camera} - {session.started_at:%Y-%m-%d %H:%M}")
        data = session.to_dict()

        # Left 3/4: stats card column + graphs.
        stats = StatsPanel()
        stats.show_session(session.camera, session)
        stats.setFixedWidth(330)

        counts = data["counts"]
        order = CLASSES[::-1]  # horizontal bars draw bottom-up; match the stats table
        by_type = QHorizontalBarSeries()
        for bar_set in _sets([counts[c]["incoming"] for c in order], [counts[c]["leaving"] for c in order]):
            by_type.append(bar_set)
        type_chart = _chart("Vehicles by type", by_type, [c.capitalize() for c in order], horizontal=True)

        times, inc, out, step = per_minute(data.get("events", []), session.started_at, session.stopped_at)
        unit = "minute" if step == 1 else f"{step} minutes"
        time_chart = timeline_chart(f"Vehicles per {unit}", times, inc, out)

        graphs = QWidget()
        graphs_layout = QVBoxLayout(graphs)
        graphs_layout.setContentsMargins(0, 0, 0, 0)
        graphs_layout.addWidget(type_chart, 1)
        graphs_layout.addWidget(time_chart, 1)

        duration = str(session.stopped_at - session.started_at).split(".")[0]
        cards = QHBoxLayout()
        for args in (("▶", "#2e9d4f", "Started at", f"{session.started_at:%H:%M:%S}",
                      f"{session.started_at:%a, %d %b %Y}"),
                     ("■", "#c62828", "Ended at", f"{session.stopped_at:%H:%M:%S}",
                      f"{session.stopped_at:%a, %d %b %Y}"),
                     ("⏱", "#5470c6", "Duration", duration, "hours : minutes : seconds"),
                     ("◆", "#8e44ad", "YOLO model", session.model_name, "detector used for counting")):
            cards.addWidget(time_card(*args))

        left = QWidget()
        left.setStyleSheet(CARD_STYLE)
        outer = QVBoxLayout(left)
        outer.addLayout(cards)
        row = QHBoxLayout()
        outer.addLayout(row, 1)
        stats_scroll = QScrollArea(widgetResizable=True, frameShape=QScrollArea.NoFrame)
        stats_scroll.setWidget(stats)
        stats_scroll.setFixedWidth(stats.width() + 16)
        row.addWidget(stats_scroll)
        row.addWidget(graphs, 1)

        # Right 1/4: tracking log.
        logs = LogPanel()
        logs.show_session(session)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(logs)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        logs.setMinimumWidth(300)
        self.setCentralWidget(split)
        self.setMinimumSize(1100, 640)
        self.split = split
        self.charts = [type_chart.chart(), time_chart.chart()]

    def restyle(self):
        for chart in self.charts:
            style_chart(chart)

    def showEvent(self, event):
        super().showEvent(event)
        w = self.split.width()
        self.split.setSizes([w * 3 // 4, w - w * 3 // 4])
