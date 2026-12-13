"""Display enhancements for CCTV video: denoising, CLAHE and unsharp masking.

Always applied in this order, skipping the ones that are off:
denoise first (so CLAHE and sharpening don't amplify noise), then CLAHE, then unsharp masking.
Only the picture on screen changes; the detector keeps reading the original frames.
"""
import cv2

ORDER = ("denoise", "clahe", "unsharp")  # fixed order, whatever is switched on
LABELS = {"denoise": "Denoising", "clahe": "CLAHE", "unsharp": "Unsharp Masking"}
enabled = dict.fromkeys(ORDER, False)

def denoise(frame):
    # Edge-preserving and fast (~15 ms at 720p); fastNlMeans looks better but costs ~100 ms a frame.
    return cv2.bilateralFilter(frame, 5, 40, 40)


def clahe(frame):
    # Contrast on lightness only, so colors don't shift.
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    # A new CLAHE object per call: it's cheap, and the main window and grid filter on different threads.
    lab[..., 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lab[..., 0])
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def unsharp(frame):
    blurred = cv2.GaussianBlur(frame, (0, 0), 2)
    return cv2.addWeighted(frame, 1.6, blurred, -0.6, 0)


FILTERS = {"denoise": denoise, "clahe": clahe, "unsharp": unsharp}


def apply(frame, switches=None):
    """Return frame with the enabled filters applied in ORDER (frame itself when all are off)."""
    switches = enabled if switches is None else switches
    for name in ORDER:
        if switches[name]:
            frame = FILTERS[name](frame)
    return frame


if __name__ == "__main__":  # self-check: order is fixed and skipping keeps it
    import numpy as np

    calls = []
    for name in ORDER:
        FILTERS[name] = lambda f, n=name: calls.append(n) or f
    frame = np.zeros((4, 4, 3), np.uint8)
    assert apply(frame) is frame and calls == []
    for switches, expected in [
        ({"denoise": 1, "clahe": 1, "unsharp": 1}, ["denoise", "clahe", "unsharp"]),
        ({"denoise": 0, "clahe": 1, "unsharp": 1}, ["clahe", "unsharp"]),
        ({"denoise": 1, "clahe": 0, "unsharp": 1}, ["denoise", "unsharp"]),
        ({"denoise": 1, "clahe": 1, "unsharp": 0}, ["denoise", "clahe"]),
        ({"denoise": 0, "clahe": 0, "unsharp": 1}, ["unsharp"]),
    ]:
        calls.clear()
        apply(frame, switches)
        assert calls == expected, (switches, calls)
    FILTERS.update(denoise=denoise, clahe=clahe, unsharp=unsharp)
    real = np.random.default_rng(0).integers(0, 255, (72, 128, 3), dtype=np.uint8)
    out = apply(real, dict.fromkeys(ORDER, True))
    assert out.shape == real.shape and out.dtype == real.dtype
    assert (out == unsharp(clahe(denoise(real)))).all()
    print("enhance self-check OK")
