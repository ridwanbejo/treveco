# Treveco

Treveco is a Python desktop app that watches live HLS CCTV streams and counts
the vehicles passing by. Pick a camera, start counting, and it detects,
tracks and counts every moving vehicle, split by type and by direction.

Cameras: 539 public city CCTVs from six sites, listed in `cameras.py`:

- Bandung area (522): Pelindung Bandung, ATCS Dishub Kota Bandung, Dishub
  Kabupaten Bandung, ATCS Bandung Barat and Smart City Cimahi.
- South Kalimantan (17): Kota Banjarmasin (`atcs.banjarmasinkota.go.id`).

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

## Install

You need **Python 3.9 or newer** and an internet connection. Run these in a
terminal (Terminal on macOS).

**1. Go to the app folder**

```bash
cd treveco
```

**2. Create a virtual environment and turn it on**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

On Windows, turn it on with `.venv\Scripts\activate` instead.

**3. Install the libraries**

```bash
pip install -r requirements.txt
```

This downloads PyTorch, which is several hundred MB, so it takes a while.

**4. Keep only the headless OpenCV**

```bash
pip uninstall -y opencv-python opencv-python-headless
pip install opencv-python-headless
```

Ultralytics installs the normal OpenCV, which clashes with Qt. This step swaps
it for the headless build.

**5. Start Treveco**

```bash
python main.py
```

Next time, only steps 1, 2 (the `source` line) and 5 are needed.

## How to use Treveco

### The window

| Area | What it shows |
|---|---|
| Left | Camera list with a search box and a Source dropdown |
| Middle | The live video |
| Right, top | Counts: incoming and leaving per vehicle type, plus a direction compass |
| Right, bottom | Tracking log: when each vehicle starts moving, is counted and leaves |

Drag the dividers between areas to resize them.

The dot before a camera name shows its status:

- 🟢 Green: active
- 🔴 Red: offline
- ⚪ Gray: not checked yet

Only the cameras of the source you pick are checked (in the main window or the
Monitor Grid). Each result is kept for 6 hours, so switching back to a source
doesn't check it again. Hover over a camera to see when it was last checked and why.

### Watch a camera

1. Pick a site in the **Source** dropdown.
2. Type part of a camera name in the search box, for example `bojong`.
3. Click the camera. The video starts in the middle.

To list only working cameras, choose **View > CCTV > Active only**.

### Count vehicles

1. Select a camera.
2. Choose **Tracking > Start Counting**.
3. Wait for the small popup to close. The first time, the YOLO model downloads (about 5 MB).
4. A red **TRACKING** badge appears on the video. Moving vehicles get a box:
   white until counted, then **blue** for incoming or **orange** for leaving.
5. Choose **Tracking > Stop Counting** when you're done.

Counting keeps going while you watch other cameras, so you can count several
at once. Starting again on the same camera begins a new session, so save first.

### Find one vehicle in the log

1. Look at the tracking log at the bottom right.
2. Type a track ID (for example `12`) or a type (for example `bus`) in its filter box.

### Save a session

1. Select the camera you counted.
2. Choose **File > Save Tracking Session...** (Cmd+S / Ctrl+S).
3. Pick where to save the JSON file.

### Open a saved session

1. Choose **File > View Tracking Session...** (Cmd+O / Ctrl+O).
2. Pick the JSON file.
3. A window opens with start/end time, counts, the compass, two charts and the log.

You can open several sessions at once.

### Watch many cameras at once

1. Choose **Window > Monitor Grid** (Ctrl+G).
2. Pick how many cameras per page (1 to 12) in **Per page**.
3. Use the page buttons, or click a camera in the list to jump to its page.

Only the cameras on the current page stream.

### Change settings

| To... | Choose |
|---|---|
| Switch light or dark mode | **Settings > Theme** |
| Use a more accurate detector | **Settings > Tracking > YOLO Models** (yolo11n is default; yolo26n, yolo26s are bigger and slower) |
| Run detection on the GPU | **Settings > Tracking > Run Detection On**: CPU (default), GPU (Apple Silicon or NVIDIA), or Both (counting sessions are split between CPU and GPU). Applies the next time you start counting |
| Make the video clearer | **Settings > Enhancements** (see below) |
| Hide or show a side panel or the log | **View > CCTV List / Traffic Stats / Tracking Logs** |
| Check the chosen source's cameras again now | **View > Refresh CCTV Status** (then waits 5 minutes) |
| See app info and library versions | **Treveco > About Treveco** |
| Quit | **File > Exit** (Cmd+Q / Ctrl+Q) |

Your theme and model choices are remembered. A new model is used from the
next counting session.

### Make the video clearer

1. Open **Settings > Enhancements**.
2. Tick any of **Denoising**, **CLAHE** or **Unsharp Masking**. Tick again to turn it off.
3. The change shows in the main window and the Monitor Grid.
4. A blue **Enhanced: ...** badge lists the filters that are on, in the order
   they run. It sits in the bottom-right corner of the video, and of the
   Monitor Grid window. No badge means no filter is on.
5. If a change takes a moment to show, a small loading bar appears in the
   badge until the new picture is on screen.

| Filter | What it does |
|---|---|
| Denoising | Smooths grainy noise but keeps edges |
| CLAHE | Brings out detail in dark and bright areas |
| Unsharp Masking | Makes edges crisper |

The filters always run in this order: Denoising, then CLAHE, then Unsharp
Masking. Turned-off filters are skipped and the order stays the same. Your
choices are remembered.

Enhancements only change what you see. Counting still uses the original
video, so turning them on or off never changes a count.

### Good to know

- The app checks camera status in the background, only for the chosen source,
  one camera every half second, so the camera servers aren't flooded.
- Video runs about 40 seconds behind real time. That's normal for these streams.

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
  and the opposite as leaving. Every camera starts with `(0, 1)`: moving down the
  picture (toward the camera) is incoming. Use `(1, 0)` if moving right should be
  incoming, or `(1, 1)` for diagonal down-right.

## Files

- `cameras.py`: the `CAMERAS` list (539 cameras: name, stream URL and
  incoming direction). Add, remove or rename cameras here.
- `main.py`: the window and menus; imports `CAMERAS` from `cameras.py`.
- `stats.py`: the right sidebar (stats panel and tracking log).
- `session_view.py`: the View Tracking Session window and its graphs.
- `theme.py`: dark and light themes.
- `grid_view.py`: the Monitor Grid window.
- `enhance.py`: the video enhancement filters. Run `python enhance.py` for a
  self-check of the filter order.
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
- Video gets choppy while counting: detection runs on the CPU by default, so
  the boxes update as fast as your computer can detect. Choose GPU in
  **Settings > Tracking > Run Detection On** (about 3x faster on an M3 Pro).
