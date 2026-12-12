# Treveco

Treveco is a Python desktop app that watches live HLS CCTV streams and counts
the vehicles passing by. Pick a camera, start counting, and it detects,
tracks and counts every moving vehicle, split by type and by direction.

Cameras: 522 public city CCTVs from five Bandung-area sites (Pelindung
Bandung, ATCS Dishub Kota Bandung, Dishub Kabupaten Bandung, ATCS Bandung
Barat and Smart City Cimahi), listed in `cameras.py`.

## Features

- Live HLS playback at real-time speed with automatic reconnect.
- Vehicle counting per camera: cars, motorcycles, bicycles, buses, and trucks
  (pickup, regular, large), each split into incoming and leaving, plus an
  8-direction compass. Parked vehicles are ignored.
- Several cameras can be counted at once; sessions keep running while you
  watch another camera.
- Tracking log with time stamps, filterable by track ID or vehicle type.
- Save a session as JSON and reopen it later with charts (vehicles by type,
  vehicles per minute).
- Monitor Grid: up to 12 live cameras at once, paged.
- Background camera status check (active / inactive dots), gentle on the
  camera servers.
- Choice of YOLO model (YOLO11n, YOLO26 n/s), light and dark themes.

## Key stack

| Part | Technology |
|---|---|
| Language | Python 3.9+ |
| Desktop UI | PySide6 (Qt 6), Qt Charts |
| Video decoding | OpenCV (`opencv-python-headless`, FFmpeg backend) |
| Detection | Ultralytics YOLO (YOLO11 / YOLO26, COCO-pretrained), on PyTorch |
| Tracking | ByteTrack (via Ultralytics, uses `lap`) |
| Streams | HLS (`.m3u8`) over HTTPS |

**Treveco > About Treveco** in the app shows the exact versions installed.

## Install and run

Needs Python 3.9 or newer.

```bash
cd traffic-counter  # the app's folder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# ultralytics pulls in opencv-python, which clashes with Qt; keep only the headless build:
pip uninstall -y opencv-python opencv-python-headless && pip install opencv-python-headless
python main.py
```

The first install downloads PyTorch (several hundred MB). The first time you
start counting, the YOLO model `yolo11n.pt` (about 5 MB) downloads into this
folder.

## Using it

The window opens maximized with three panels. Drag the dividers to resize them.

- **Left:** a search box and one button per camera. Type part of a name
  (e.g. `bojong`) to filter the list. The dot before each name shows the
  camera's status: green = active, red = inactive, gray = not checked yet.
  The Source dropdown (default pelindung.bandung.go.id) picks which site's
  cameras are listed. The app checks each camera's HLS playlist in the
  background, one camera every half second (2-3 small requests each),
  then waits an hour; View > Refresh CCTV Status starts a new round now (then
  rests 5 minutes). A camera is active only when its playlist (following a master playlist to the
  real stream) lists video, hasn't ended and is fresh: changed in the last 10
  minutes by the server's clock, or, when the server doesn't say, its newest
  segment downloads. A camera the app is receiving video from right now counts
  as active with no request. The camera on screen and the chosen source are
  checked first. Hover a camera for the reason and time of
  the last check.
- **Middle:** the video. While counting, moving vehicles get a box with their
  track ID (white until counted, then blue for incoming, orange for leaving).
  Parked vehicles get no box. A red blinking "TRACKING" badge with the session
  time sits in the top-left corner of the picture while the camera you are
  watching is being counted.
- **Right, top:** traffic stats for the selected camera: incoming and leaving
  counts per vehicle type, and a compass with counts per direction.
- **Right, bottom:** the tracking log, with a time stamp when each moving
  vehicle starts moving, is counted, and leaves the view. Type an ID (e.g. `12`)
  or a vehicle type (e.g. `bus`) in the filter box to follow one object or one
  type. Drag the divider above it to resize it.

Menus:

- **Treveco > About Treveco** (the app menu, top left on macOS) shows what
  the app does and the versions of its key libraries (Python, Qt, OpenCV,
  Ultralytics, PyTorch).
- **File > View Tracking Session...** opens a saved session JSON in its own
  large window: cards for started at, ended at and duration, then counts, direction compass and two graphs
  (vehicles by type as bars, vehicles per minute as lines) take the left 3/4, the tracking log
  the right 1/4 (drag the divider to resize). You can open several at once.
- **File > Save Tracking Session...** saves the selected camera's session as
  JSON: counts, counts by direction, one event per vehicle (time, track ID,
  vehicle type, direction, incoming or leaving) and the full tracking log.
- **File > Exit** (Cmd+Q / Ctrl+Q) stops everything and quits.
- **Window > Monitor Grid** (Ctrl+G) opens a separate window with many
  cameras at once: camera list with search and status dots on the left (1/4),
  a grid of the online cameras on the right (3/4) with page buttons and a
  "Per page" dropdown (1, 2, 4, 6, 9 or 12). The grid adapts its rows and
  columns to the cameras on the page. Only cameras on the current page stream;
  changing page or closing the window stops the rest. Click a camera in the
  list to jump to its page.
- **Settings > Theme > Dark Mode / Light Mode** switches the whole app,
  including open session windows and their graphs. The choice is remembered.
- **Settings > Tracking > YOLO Models:** the detector used when counting starts: yolo11n.pt (default), yolo26n.pt or yolo26s.pt. Bigger models are more accurate but slower; each downloads once (5-20 MB) the first time it is used. Needs ultralytics 8.4 or newer (`pip install -U ultralytics`). The choice is remembered and never changes a count already running.
- **View > CCTV > All / Active only / Inactive only** filters the camera list,
  together with the search box.
- **View > CCTV List / Traffic Stats / Tracking Logs** show or hide the left
  sidebar, the right sidebar, and the log.
- **Tracking > Start Counting / Stop Counting** start or stop a session for the
  selected camera. A session keeps running until you stop it, even while you
  watch another camera, and it survives stream drops (the stream reconnects).
  Starting again on the same camera begins a new session, so save first.
  While tracking starts (loading the detector, waiting for video) and while it
  stops, a small popup shows progress. It closes by itself; Cancel on the
  start popup gives up. The popup never blocks the window, so Exit still works.

## How counting works

- **Detector:** YOLO11n, pretrained on COCO, with the ByteTrack tracker.
- **Vehicle types:** COCO has car, motorcycle, bicycle, bus and truck. COCO has
  one truck class, so trucks are split into pickup, regular and large by the
  biggest box size seen, as a share of the frame (`truck_thresholds` in
  `counter.py`, default 1.5% and 5%). This split is rough.
- **Moving or parked:** a vehicle is moving when its center travels at least
  1.5% of the frame diagonal in about half a second (`moving_speed` in
  `counter.py`). Parked vehicles are ignored: no box, no log entry, no count.
- **When a vehicle counts:** once, after it has moved at least 8% of the frame
  diagonal since it started moving.
- **Direction:** the movement from where the track started to where it is when
  counted, as one of 8 directions (right, diagonal up-right, up, ...).
- **Incoming or leaving:** each camera in `CAMERAS` (in `cameras.py`) has an
  `incoming` direction `(x, y)`. Movement in that direction counts as incoming
  and the opposite as leaving. Both cameras start with `(0, 1)`: moving down the
  picture (toward the camera) is incoming. Use `(1, 0)` if moving right should be
  incoming, or `(1, 1)` for diagonal down-right.

## Files

- `cameras.py`: the `CAMERAS` list (522 cameras: name, stream URL and
  incoming direction). Add, remove or rename cameras here.
- `main.py`: the window and menus; imports `CAMERAS` from `cameras.py`.
- `stats.py`: the right sidebar (stats panel and tracking log).
- `session_view.py`: the View Tracking Session window and its graphs.
- `theme.py`: dark and light themes.
- `grid_view.py`: the Monitor Grid window.
- `counter.py`: `CountingSession` (detection, tracking, counting). Run
  `python counter.py` for a self-check of the counting rules.
- `stream.py`: `StreamReader` reads a stream on a background thread, plays it
  at real-time speed, and reconnects if it drops.

## Troubleshooting

- Stuck on "Connecting...": check that the URL opens in a browser or VLC. The
  camera server may be offline or blocking your network.
- "Error reading HTTP response: End of file": the camera server dropped a
  connection. The app opens a fresh connection for each video chunk to avoid
  this, and reconnects on its own if the stream still breaks.
- About 40 seconds of delay behind live is normal for these HLS streams.
- Video gets choppy while counting: detection runs on the CPU, so the boxes
  update as fast as your computer can detect.
