"""Vehicle counting: YOLO detection + ByteTrack tracking + direction rules.

Each counting session runs on its own thread, reads frames from a
StreamReader, and counts every moving vehicle once, as soon as it has moved
far enough to tell its direction. Parked vehicles are detected but ignored:
they are not drawn, logged or counted.
"""
import math
import threading
import time
from collections import Counter, deque
from datetime import datetime

import cv2

CLASSES = ["cars", "motorcycles", "bicycles", "pickup trucks",
           "buses", "regular trucks", "large trucks"]
# COCO class ids used by the pretrained YOLO model.
COCO = {1: "bicycles", 2: "cars", 3: "motorcycles", 5: "buses", 7: "trucks"}
LABELS = {"bicycles": "bicycle", "cars": "car", "motorcycles": "motorcycle",
          "buses": "bus", "trucks": "truck", "pickup trucks": "pickup truck",
          "regular trucks": "truck", "large trucks": "large truck"}
COLORS = {"incoming": (224, 125, 37), "leaving": (0, 108, 235), None: (230, 230, 230)}  # BGR, matches the sidebar
ARROWS = {"right": "→", "diagonal up-right": "↗", "up": "↑", "diagonal up-left": "↖",
          "left": "←", "diagonal down-left": "↙", "down": "↓", "diagonal down-right": "↘"}
DIRECTIONS = ["right", "diagonal up-right", "up", "diagonal up-left",
              "left", "diagonal down-left", "down", "diagonal down-right"]


def direction_name(dx, dy):
    """8-way direction of a movement in image coordinates (y grows downward)."""
    angle = math.degrees(math.atan2(-dy, dx)) % 360
    return DIRECTIONS[int((angle + 22.5) // 45) % 8]


def truck_kind(area, thresholds):
    """COCO has a single 'truck' class, so split it by the largest box size
    seen, as a fraction of the frame area.
    shortcut: size depends on distance to the camera; train a model with real
    truck classes when accuracy matters."""
    pickup_max, regular_max = thresholds
    if area < pickup_max:
        return "pickup trucks"
    if area < regular_max:
        return "regular trucks"
    return "large trucks"


def gpu_device():
    """Torch name of this machine's GPU: Apple Silicon (MPS), NVIDIA (CUDA), or None."""
    import torch  # already loaded by ultralytics; imported here to keep startup fast
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda:0" if torch.cuda.is_available() else None


class Track:
    def __init__(self, x, y):
        self.first = (x, y)
        self.recent = deque(maxlen=12)  # last centers, about half a second
        self.frames = 0
        self.votes = Counter()  # class flickers between frames; majority wins
        self.max_area = 0.0
        self.last_seen = 0
        self.moving = False     # currently moving
        self.was_moving = False # ever moved: only these are drawn and logged
        self.counted = None     # "incoming"/"leaving" once counted
        self.gone = False
        self.box = None

    def vehicle(self):
        return COCO[self.votes.most_common(1)[0][0]]


class CountingSession:
    def __init__(self, camera, url, reader, incoming=(0, 1),
                 truck_thresholds=(0.015, 0.05), model="yolo11n.pt", device="cpu",
                 min_move=0.08, min_frames=3, moving_speed=0.015):
        self.camera = camera
        self.url = url
        self.reader = reader
        self.incoming = incoming
        self.truck_thresholds = truck_thresholds
        self.model_name = model
        self.device = device  # "cpu" or "gpu"; becomes "cpu" if no GPU is found
        self.min_move = min_move  # fraction of the frame diagonal
        self.min_frames = min_frames
        self.moving_speed = moving_speed  # fraction of diagonal per ~0.5 s
        self.started_at = datetime.now()
        self.stopped_at = None
        self.error = None
        self.status = "loading model"
        self.counts = {c: {"incoming": 0, "leaving": 0} for c in CLASSES}
        self.by_direction = {d: Counter() for d in DIRECTIONS}
        self.events = []
        self.log = []  # (time, track id, vehicle, message), read by the UI
        self.annotated = None
        self.annotated_id = 0
        self._tracks = {}
        self._lock = threading.Lock()
        self._running = False
        self._thread = None

    @property
    def running(self):
        return self._running

    @property
    def alive(self):
        """True until the worker thread has really finished."""
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=0):
        self._running = False
        self.stopped_at = self.stopped_at or datetime.now()
        if timeout and self._thread:
            self._thread.join(timeout)

    def latest(self):
        with self._lock:
            return self.annotated_id, self.annotated

    def to_dict(self):
        with self._lock:
            return {
                "camera": self.camera,
                "model": self.model_name,
                "device": self.device,
                "url": self.url,
                "started_at": self.started_at.isoformat(timespec="seconds"),
                "stopped_at": self.stopped_at.isoformat(timespec="seconds") if self.stopped_at else None,
                "running": self._running,
                "incoming_direction": list(self.incoming),
                "counts": {c: dict(v) for c, v in self.counts.items()},
                "by_direction": {d: dict(v) for d, v in self.by_direction.items() if v},
                "events": list(self.events),
                "log": [list(entry) for entry in self.log],
            }

    def _run(self):
        try:
            from ultralytics import YOLO  # slow import; keep it off the UI thread
            model = YOLO(self.model_name)
            torch_device = gpu_device() if self.device == "gpu" else "cpu"
            if torch_device is None:
                self.device, torch_device = "cpu", "cpu"
        except Exception as e:  # noqa: BLE001 - shown in the sidebar
            self.error = f"Could not load detector: {e}"
            self._running = False
            return
        self.status = "waiting for video"
        last_id = 0
        frame_no = 0
        while self._running:
            frame_id, frame = self.reader.read()
            if frame is None or frame_id == last_id:
                time.sleep(0.005)
                continue
            last_id = frame_id
            frame_no += 1
            try:
                result = model.track(frame, persist=True, classes=list(COCO), device=torch_device,
                                     tracker="bytetrack.yaml", verbose=False)[0]
            except Exception as e:  # noqa: BLE001
                self.error = f"Detection failed: {e}"
                continue
            self.status = "counting"
            self.update(result.boxes, frame.shape, frame_no)
            annotated = self.draw(frame.copy())
            with self._lock:
                self.annotated = annotated
                self.annotated_id += 1

    def update(self, boxes, shape, frame_no):
        """Feed one frame's tracked boxes (ultralytics Boxes) into the counts."""
        if boxes is None or boxes.id is None:
            return
        h, w = shape[:2]
        diag = math.hypot(w, h)
        for (x1, y1, x2, y2), tid, cls in zip(boxes.xyxy.tolist(), boxes.id.int().tolist(),
                                              boxes.cls.int().tolist()):
            self.add(tid, cls, (x1 + x2) / 2, (y1 + y2) / 2,
                     (x2 - x1) * (y2 - y1) / (w * h), diag, frame_no, (x1, y1, x2, y2))
        self.expire(frame_no)

    def expire(self, frame_no):
        for tid, tr in list(self._tracks.items()):
            missing = frame_no - tr.last_seen
            if missing > 25 and tr.was_moving and not tr.gone:
                tr.gone = True
                self._log(tid, tr, "left the view")
            if missing > 300:  # forget old tracks so memory stays flat
                del self._tracks[tid]

    def _log(self, tid, track, message):
        name = self._name(track)
        with self._lock:
            self.log.append((datetime.now().strftime("%H:%M:%S"), tid, LABELS[name], message))

    def _name(self, track):
        name = track.vehicle()
        return truck_kind(track.max_area, self.truck_thresholds) if name == "trucks" else name

    def draw(self, frame):
        """Boxes for moving vehicles only, colored by flow once counted."""
        for tid, tr in self._tracks.items():
            if not tr.moving or tr.last_seen != self._frame_no:
                continue
            x1, y1, x2, y2 = map(int, tr.box)
            color = COLORS[tr.counted]
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            label = f"#{tid} {LABELS[self._name(tr)]}"
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
            cv2.rectangle(frame, (x1, y1 - th - 6), (x1 + tw + 4, y1), color, -1)
            cv2.putText(frame, label, (x1 + 2, y1 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1)
        return frame

    _frame_no = 0

    def add(self, tid, cls, x, y, area, diag, frame_no, box=None):
        self._frame_no = frame_no
        track = self._tracks.get(tid)
        if track is None:
            track = self._tracks[tid] = Track(x, y)
        track.frames += 1
        track.votes[cls] += 1
        track.max_area = max(track.max_area, area)
        track.last_seen = frame_no
        track.box = box
        track.recent.append((x, y))
        ox, oy = track.recent[0]
        track.moving = (len(track.recent) >= self.min_frames
                        and math.hypot(x - ox, y - oy) >= self.moving_speed * diag)
        if not track.moving:
            if not track.was_moving:
                # Still parked: keep re-anchoring so the time it stood still
                # never adds up to a "movement".
                track.first = (x, y)
            return
        if not track.was_moving:
            track.was_moving = True
            self._log(tid, track, "started moving")
        dx, dy = x - track.first[0], y - track.first[1]
        if track.counted or math.hypot(dx, dy) < self.min_move * diag:
            return
        name = self._name(track)
        direction = direction_name(dx, dy)
        flow = "incoming" if dx * self.incoming[0] + dy * self.incoming[1] > 0 else "leaving"
        track.counted = flow
        self._log(tid, track, f"{flow} {ARROWS[direction]}")
        with self._lock:
            self.counts[name][flow] += 1
            self.by_direction[direction][name] += 1
            self.events.append({"time": datetime.now().isoformat(timespec="seconds"),
                                "track_id": tid, "vehicle": name,
                                "direction": direction, "flow": flow})


if __name__ == "__main__":
    # Self-check of the counting rules, no model needed.
    assert direction_name(1, 0) == "right" and direction_name(0, 1) == "down"
    assert direction_name(1, -1) == "diagonal up-right" and direction_name(-1, 1) == "diagonal down-left"
    s = CountingSession("test", "", reader=None)
    for i in range(5):  # car (COCO 2) moving down 40 px/frame in a 1000x1000 frame
        s.add(1, 2, 500, 100 + 40 * i, 0.01, math.hypot(1000, 1000), i)
    for i in range(5):  # big truck moving up-left
        s.add(2, 7, 800 - 40 * i, 800 - 40 * i, 0.08, math.hypot(1000, 1000), i)
    for i in range(200):  # parked motorcycle with jittery box never counts
        s.add(3, 3, 300 + (i % 3) * 4, 300 + (i % 2) * 4, 0.005, math.hypot(1000, 1000), i)
    assert s.counts["cars"] == {"incoming": 1, "leaving": 0}, s.counts
    assert s.counts["large trucks"] == {"incoming": 0, "leaving": 1}, s.counts
    assert s.counts["motorcycles"] == {"incoming": 0, "leaving": 0}
    assert s.by_direction["diagonal up-left"]["large trucks"] == 1
    assert not any(t == 3 for _, t, _, _ in s.log), "parked vehicle was logged"
    assert [m for _, t, _, m in s.log if t == 1] == ["started moving", "incoming ↓"]
    s.expire(300)
    assert s.log[-1][3] == "left the view"
    print("counter self-check ok")
