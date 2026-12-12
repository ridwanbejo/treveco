"""Background reader for a live video stream (HLS, RTSP, file, webcam)."""
import os
import threading
import time

# Must be set before the first VideoCapture. The camera server closes idle
# keep-alive connections, and FFmpeg's HLS reader then fails with
# "Error reading HTTP response: End of file" when it reuses one. A fresh
# connection per segment avoids that.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "http_persistent;0")

import cv2  # noqa: E402
import ssl  # noqa: E402
import re  # noqa: E402
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from email.utils import parsedate_to_datetime  # noqa: E402

try:  # python.org builds on macOS ship without CA certificates; certifi has them
    import certifi
    _SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL = ssl.create_default_context()


HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}  # some servers refuse unknown clients
FRESH = 600  # seconds: a playlist older than this is a camera that stopped
_pages = {}  # page URL -> (time fetched, html), for resolve_url


def _get(url, timeout, headers=None):
    """GET url, returning (status, headers, body). Retries once without
    certificate checks if the server's certificate can't be verified (FFmpeg,
    which plays the video, doesn't verify either; nothing secret is sent)."""
    req = urllib.request.Request(url, headers={**HEADERS, **(headers or {})})
    for context in (_SSL, ssl._create_unverified_context()):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
                return resp.status, resp.headers, resp.read(300_000).decode("utf-8", "replace")
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ssl.SSLCertVerificationError):
                raise
    raise ssl.SSLError("certificate rejected")


def resolve_url(url, timeout=8):
    """Stream address for url. "page#id" means: find the .m3u8 address that
    contains /id/ on that public page (the address holds an access key the site
    may change, so it isn't stored). The page is fetched at most once an hour."""
    if "#" not in url or not url.startswith(("http://", "https://")):
        return url
    page, key = url.split("#", 1)
    fetched, html = _pages.get(page, (0, ""))
    if time.time() - fetched > 3600:
        html = _get(page, timeout)[2]
        _pages[page] = (time.time(), html)
    found = re.search(r"https?://[^\s\"']+/" + re.escape(key) + r"/[^\s\"']*\.m3u8", html)
    if not found:
        raise LookupError(f"{key} not on {page}")
    return found.group(0)


def _age(headers, text):
    """Seconds since the playlist last changed, by the server's own clock
    (Last-Modified, else the newest #EXT-X-PROGRAM-DATE-TIME, against its Date
    header); None if it doesn't say."""
    try:
        now = parsedate_to_datetime(headers["Date"]) if headers.get("Date") else datetime.now(timezone.utc)
        if headers.get("Last-Modified"):
            return (now - parsedate_to_datetime(headers["Last-Modified"])).total_seconds()
        stamps = re.findall(r"#EXT-X-PROGRAM-DATE-TIME:(\S+)", text)
        if stamps:
            stamp = datetime.fromisoformat(stamps[-1].replace("Z", "+00:00").replace("+0000", "+00:00"))
            return (now - stamp).total_seconds()
    except (TypeError, ValueError):
        pass
    return None


def check_stream(url, timeout=5):
    """Return (active, detail). Active means what a player would get: the
    playlist (following a master playlist to its first stream) lists video,
    hasn't ended, and is fresh, i.e. changed in the last FRESH seconds or, when
    the server doesn't say, its newest segment downloads. 2-3 small requests.
    A local file just has to exist."""
    if not url.startswith(("http://", "https://")):
        return os.path.exists(url), "file found" if os.path.exists(url) else "file not found"
    try:
        url = resolve_url(url, timeout)
        status, headers, text = _get(url, timeout)
        if text.startswith("#EXTM3U") and "#EXT-X-STREAM-INF" in text:
            variant = next(l for l in text.splitlines() if l.strip() and not l.startswith("#"))
            url = urllib.parse.urljoin(url, variant.strip())
            status, headers, text = _get(url, timeout)
        if not text.startswith("#EXTM3U"):
            return False, "not an HLS playlist"
        segments = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")]
        if "#EXTINF" not in text or not segments:
            return False, "playlist has no video"
        if "#EXT-X-ENDLIST" in text:
            return False, "stream has ended"
        age = _age(headers, text)
        if age is not None:
            return (True, "stream online") if age < FRESH else (False, f"no new video for {int(age // 60)} min")
        _get(urllib.parse.urljoin(url, segments[-1]), timeout, {"Range": "bytes=0-1023"})
        return True, "stream online"
    except Exception as e:  # noqa: BLE001 - any failure means the camera is down for us
        return False, str(getattr(e, "reason", None) or e)[:80]


class StreamReader:
    """Reads frames on a background thread and keeps only the newest one.

    HLS arrives in whole segments (14 s each on the Bandung cameras), and
    FFmpeg decodes a segment as fast as the CPU allows. Without pacing, a
    whole segment flashes past in a fraction of a second and the picture then
    sits frozen until the next segment arrives. So frames are released at the
    pace of their own timestamps, i.e. real time. Reconnects automatically if
    the stream drops.
    """

    def __init__(self, url, reconnect_delay=3.0):
        self.url = url
        self.reconnect_delay = reconnect_delay
        self._frame = None
        self._frame_id = 0
        self._last_frame = 0.0
        self._lock = threading.Lock()
        self._running = False
        self._thread = None

    def start(self):
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout=0):
        """Ask the reader to stop. By default returns at once, so the UI never
        waits on a slow network; pass a timeout to wait for the thread to
        release the stream (used on exit)."""
        self._running = False
        if timeout and self._thread:
            self._thread.join(timeout)

    def fresh(self, within=30):
        """True if a frame arrived in the last `within` seconds."""
        return time.monotonic() - self._last_frame < within

    @staticmethod
    def stop_all(readers, timeout=2):
        """Stop many readers together: ask all first, then wait at most
        `timeout` seconds in total, so quitting stays quick."""
        readers = list(readers)
        for reader in readers:
            reader.stop()
        deadline = time.monotonic() + timeout
        for reader in readers:
            if reader._thread:
                reader._thread.join(max(0, deadline - time.monotonic()))

    def read(self):
        """Return (frame_id, frame). frame is None until the first frame arrives."""
        with self._lock:
            return self._frame_id, self._frame

    def _run(self):
        while self._running:
            try:
                url = resolve_url(self.url)
            except Exception as e:  # noqa: BLE001 - page down: retry like a failed open
                print(f"Cannot find stream ({e}), retrying in {self.reconnect_delay}s")
                time.sleep(self.reconnect_delay)
                continue
            cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
            if not cap.isOpened():
                print(f"Cannot open stream, retrying in {self.reconnect_delay}s: {self.url}")
                time.sleep(self.reconnect_delay)
                continue
            print(f"Stream opened: {self.url}")
            base_wall = base_pts = None
            while self._running:
                ok, frame = cap.read()
                if not ok:
                    print(f"Stream lost, reconnecting in {self.reconnect_delay}s...")
                    break
                pts = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
                now = time.monotonic()
                delay = None if base_wall is None else base_wall + (pts - base_pts) - now
                # Re-anchor on the first frame, after a network stall (late)
                # or a timestamp jump (too early).
                if delay is None or not -1.0 < delay < 1.0:
                    base_wall, base_pts = now, pts
                elif delay > 0:
                    time.sleep(delay)
                with self._lock:
                    self._frame = frame
                    self._frame_id += 1
                    self._last_frame = time.monotonic()
            cap.release()
            if self._running:
                time.sleep(self.reconnect_delay)
