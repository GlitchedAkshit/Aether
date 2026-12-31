"""Hand sources. Both feed a HandPipeline and report a status the HUD displays."""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from dataclasses import asdict, dataclass

import numpy as np

from .hands import INDEX_TIP, THUMB_TIP, Detection, HandPipeline, palm_centre

log = logging.getLogger("aether.source")


@dataclass
class SourceStatus:
    kind: str  # "camera" or "simulated"
    state: str = "starting"  # starting | live | error
    detail: str = ""
    fps: float = 0.0
    infer_ms: float = 0.0


class HandSource:
    kind = "none"

    def __init__(self, pipeline: HandPipeline) -> None:
        self.pipeline = pipeline
        self._status = SourceStatus(kind=self.kind)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def status(self) -> dict:
        data = asdict(self._status)
        data["fps"] = round(data["fps"], 1)
        data["infer_ms"] = round(data["infer_ms"], 1)
        return data

    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=3.0)

    def _spawn(self, target, name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._threads.append(thread)
        thread.start()


class CameraSource(HandSource):
    """Webcam + MediaPipe Hands.

    Capture and inference run on separate threads and share only the newest
    frame. If inference falls behind, frames are skipped rather than queued, so
    the reticle never lags further and further behind your hand.
    """

    kind = "camera"
    RETRY_S = 3.0

    def __init__(self, pipeline: HandPipeline, index: int = 0) -> None:
        super().__init__(pipeline)
        self.index = index
        self._frame: np.ndarray | None = None
        self._frame_t = 0.0
        self._ready = threading.Condition()

    def start(self) -> None:
        self._spawn(self._capture_loop, "camera")
        self._spawn(self._infer_loop, "inference")

    def _open(self):
        # Without this, Media Foundation can take 10+ seconds to open a webcam.
        # OpenCV reads it once, at import.
        os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
        import cv2

        # Media Foundation first: it opens a webcam seconds faster than DirectShow.
        # The driver picks the closest mode it has to 60 fps.
        for backend in (cv2.CAP_MSMF, cv2.CAP_DSHOW):
            cap = cv2.VideoCapture(self.index, backend)
            if cap.isOpened():
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                cap.set(cv2.CAP_PROP_FPS, 60)
                return cap
            cap.release()
        return None

    def _capture_loop(self) -> None:
        while not self._stop.is_set():
            cap = self._open()
            if cap is None:
                self._fail(
                    f"Camera {self.index} would not open. Another app may be using it, or Windows "
                    "Settings > Privacy > Camera may be blocking desktop apps."
                )
                self._stop.wait(self.RETRY_S)
                continue
            try:
                self._read_frames(cap)
            finally:
                cap.release()

    def _read_frames(self, cap) -> None:
        previous = 0.0
        misses = 0
        last_sample: np.ndarray | None = None
        while not self._stop.is_set():
            ok, frame = cap.read()
            now = time.perf_counter()
            if not ok or frame is None:
                misses += 1
                if misses > 30:
                    self._fail("The camera stopped sending frames. Reconnecting.")
                    return
                time.sleep(0.01)
                continue
            misses = 0
            # Media Foundation pads a slow camera up to its nominal rate by
            # repeating frames. Repeats carry no news and look like the hand
            # stopping, so skip them. Sensor noise makes real frames differ even
            # in this sparse sample.
            sample = frame[::16, ::16].copy()
            if last_sample is not None and np.array_equal(sample, last_sample):
                continue
            last_sample = sample
            if previous:
                self._status.fps = _ema(self._status.fps, 1.0 / max(now - previous, 1e-4), 0.08)
            previous = now
            with self._ready:
                self._frame, self._frame_t = frame, now
                self._ready.notify()

    def _infer_loop(self) -> None:
        # Imported here because MediaPipe takes seconds to load; the server and
        # telemetry should be up long before that.
        os.environ.setdefault("OPENCV_VIDEOIO_MSMF_ENABLE_HW_TRANSFORMS", "0")
        import cv2
        import mediapipe as mp

        with mp.solutions.hands.Hands(
            max_num_hands=2,
            model_complexity=1,
            min_detection_confidence=0.6,
            min_tracking_confidence=0.5,
        ) as model:
            while not self._stop.is_set():
                with self._ready:
                    if self._frame is None:
                        self._ready.wait(timeout=0.25)
                    frame, t = self._frame, self._frame_t
                    self._frame = None
                if frame is None:
                    continue

                start = time.perf_counter()
                # Mirrored so the reticle moves the way your hand does. MediaPipe's
                # left/right labels also assume a mirrored image.
                rgb = cv2.cvtColor(cv2.flip(frame, 1), cv2.COLOR_BGR2RGB)
                rgb.flags.writeable = False
                result = model.process(rgb)
                self._status.infer_ms = _ema(
                    self._status.infer_ms, (time.perf_counter() - start) * 1000.0, 0.1
                )
                if self._status.state != "live":
                    height, width = frame.shape[:2]
                    self._status.state = "live"
                    self._status.detail = f"{width}x{height}"
                    log.info("Hand tracking live at %s", self._status.detail)
                self.pipeline.update(_detections(result), t)

    def _fail(self, detail: str) -> None:
        if self._status.detail != detail:
            log.warning(detail)
        self._status.state = "error"
        self._status.detail = detail
        self._status.fps = 0.0
        self.pipeline.clear()


def _detections(result) -> list[Detection]:
    if not result.multi_hand_landmarks:
        return []
    out = []
    for hand, world, side in zip(
        result.multi_hand_landmarks, result.multi_hand_world_landmarks, result.multi_handedness
    ):
        category = side.classification[0]
        out.append(
            Detection(
                label="L" if category.label == "Left" else "R",
                score=float(category.score),
                landmarks=np.array([(p.x, p.y, p.z) for p in hand.landmark]),
                world=np.array([(p.x, p.y, p.z) for p in world.landmark]),
            )
        )
    return out


def _ema(current: float, sample: float, alpha: float) -> float:
    return sample if current == 0.0 else current + alpha * (sample - current)


# --- Simulated hand ---------------------------------------------------------

# An open right hand in metres, wrist at the origin, y pointing down.
_OPEN_HAND = np.array(
    [
        (0.000, 0.000, 0.000),
        (-0.028, -0.018, -0.008), (-0.050, -0.042, -0.012), (-0.066, -0.064, -0.016), (-0.080, -0.084, -0.020),
        (-0.024, -0.088, 0.000), (-0.029, -0.122, -0.006), (-0.031, -0.144, -0.010), (-0.032, -0.164, -0.014),
        (0.000, -0.092, 0.000), (0.000, -0.130, -0.006), (0.000, -0.155, -0.012), (0.000, -0.176, -0.016),
        (0.021, -0.086, 0.002), (0.025, -0.120, -0.004), (0.027, -0.143, -0.010), (0.028, -0.162, -0.014),
        (0.040, -0.076, 0.004), (0.049, -0.100, 0.000), (0.055, -0.116, -0.004), (0.060, -0.131, -0.008),
    ]
)  # fmt: skip


def synthetic_hand(
    at: tuple[float, float], pinch: float, label: str = "R", scale: float = 1.6, index_bend: float = 0.0, spread: float = 0.0
) -> Detection:
    """A hand whose palm centre is at `at` (image space).

    pinch runs from 0 (open) to 1 (thumb and index touching). index_bend curls
    only the index finger, by up to its full length. spread runs from -1 (a fist)
    through 0 (relaxed) to 1 (fingers wide apart).
    """
    world = _OPEN_HAND.copy()
    for knuckle, turn in ((1, -22), (5, -12), (9, -4), (13, 5), (17, 16)):
        if spread > 0:  # Turn each finger outward about its knuckle.
            a = math.radians(turn * spread)
            finger = world[knuckle + 1 : knuckle + 4, :2] - world[knuckle, :2]
            world[knuckle + 1 : knuckle + 4, :2] = world[knuckle, :2] + finger @ np.array(((math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))))
        elif spread < 0 and knuckle != 1:  # Fold the tip back over the palm.
            for joint, along in ((1, 1.12), (2, 0.95), (3, 0.72)):
                folded = world[knuckle] * along + np.array((0.0, 0.0, -0.022))
                world[knuckle + joint] += (folded - world[knuckle + joint]) * -spread
    if spread < 0:
        for joint, to in ((2, (-0.038, -0.045, -0.02)), (3, (-0.030, -0.066, -0.034)), (4, (-0.012, -0.074, -0.040))):
            world[joint] += (np.array(to) - world[joint]) * -spread
    for joint, weight in ((6, 0.3), (7, 0.7), (INDEX_TIP, 1.0)):
        world[joint] += (np.array((-0.026, -0.080, -0.050)) - world[joint]) * weight * index_bend
    meet = np.array((-0.046, -0.118, -0.030))
    for joint, weight in ((3, 0.35), (THUMB_TIP, 1.0), (6, 0.25), (7, 0.6), (INDEX_TIP, 1.0)):
        gap = np.array((0.006 if joint == INDEX_TIP else -0.006, 0.0, 0.0)) if weight == 1.0 else 0.0
        world[joint] += (meet + gap - world[joint]) * weight * pinch
    if label == "L":
        world[:, 0] *= -1.0
    landmarks = world * scale
    # Image y is normalised by height, x by width: undo the 4:3 aspect ratio.
    landmarks[:, 1] *= 4.0 / 3.0
    landmarks[:, :2] += np.asarray(at) - palm_centre(landmarks)
    return Detection(label=label, score=0.98, landmarks=landmarks, world=world)


class SimulatedSource(HandSource):
    """Replays a scripted hand through the real pipeline, with camera-like noise.

    Lets you run the HUD with no webcam: the hand carries a panel out and back, opens,
    shuts and turns the 3D core, swipes to the next workspace and back, opens the
    menu, and hides and shows the HUD.
    """

    kind = "simulated"
    RATE_HZ = 30.0
    NOISE = 0.0015

    # (seconds, screen x, screen y, pinch, spread) keyframes. The right hand carries
    # the System panel out and back, then both hands pull the core open and shut, then
    # the right hand turns it and makes each gesture. It ends as it began.
    SCRIPT = (
        (0.0, 0.50, 0.50, 0.0),
        (1.4, 0.88, 0.09, 0.0),
        (1.9, 0.88, 0.09, 0.0),
        (2.2, 0.88, 0.09, 1.0),
        (3.6, 0.62, 0.30, 1.0),
        (4.2, 0.62, 0.30, 1.0),
        (4.5, 0.62, 0.30, 0.0),
        (5.2, 0.62, 0.30, 0.0),
        (5.5, 0.62, 0.30, 1.0),
        (6.7, 0.88, 0.09, 1.0),
        (7.2, 0.88, 0.09, 1.0),
        (7.5, 0.88, 0.09, 0.0),
        (9.0, 0.56, 0.50, 0.0),
        (9.7, 0.56, 0.50, 0.0),
        (10.0, 0.56, 0.50, 1.0),
        (11.6, 0.74, 0.50, 1.0),
        (11.9, 0.74, 0.50, 0.0),
        (14.5, 0.70, 0.52, 0.0),
        (14.8, 0.70, 0.52, 1.0),
        (16.2, 0.55, 0.50, 1.0),
        (16.5, 0.55, 0.50, 0.0),
        (17.4, 0.44, 0.52, 0.0),
        (17.7, 0.44, 0.52, 1.0),
        (18.9, 0.60, 0.46, 1.0),
        (19.2, 0.60, 0.46, 0.0),
        (20.6, 0.80, 0.55, 0.0),
        (20.9, 0.80, 0.55, 0.0, 1.0),
        (21.2, 0.80, 0.55, 0.0, 1.0),
        (21.6, 0.28, 0.55, 0.0, 1.0),  # Swipe left: the next workspace.
        (21.8, 0.28, 0.55, 0.0),
        (23.2, 0.28, 0.55, 0.0),
        (23.4, 0.28, 0.55, 0.0, 1.0),
        (23.6, 0.28, 0.55, 0.0, 1.0),
        (24.0, 0.80, 0.55, 0.0, 1.0),  # Swipe right: back again.
        (24.2, 0.80, 0.55, 0.0),
        (25.6, 0.78, 0.74, 0.0),
        (25.8, 0.78, 0.74, 0.0, 1.0),
        (27.2, 0.78, 0.74, 0.0, 1.0),  # Hold an open palm: the menu.
        (27.5, 0.78, 0.74, 0.0),
        (28.4, 0.78, 0.74, 0.0),
        (28.7, 0.78, 0.74, 0.0, -1.0),
        (29.6, 0.78, 0.74, 0.0, -1.0),  # A fist shuts the menu.
        (29.9, 0.78, 0.74, 0.0),
        (30.4, 0.78, 0.74, 0.0),
        (30.7, 0.78, 0.74, 0.0, -1.0),
        (31.8, 0.78, 0.74, 0.0, -1.0),  # Another hides the HUD.
        (32.1, 0.78, 0.74, 0.0),
        (33.4, 0.78, 0.74, 0.0),
        (33.7, 0.78, 0.74, 0.0, 1.0),
        (34.8, 0.78, 0.74, 0.0, 1.0),  # An open palm brings it back.
        (35.1, 0.78, 0.74, 0.0),
        (36.5, 0.50, 0.50, 0.0),
    )
    # The left hand is only in view between its first and last keyframe.
    LEFT_SCRIPT = (
        (8.6, 0.36, 0.55, 0.0),
        (9.7, 0.44, 0.50, 0.0),
        (10.0, 0.44, 0.50, 1.0),
        (11.6, 0.26, 0.50, 1.0),
        (11.9, 0.26, 0.50, 0.0),
        (14.5, 0.30, 0.52, 0.0),
        (14.8, 0.30, 0.52, 1.0),
        (16.2, 0.45, 0.50, 1.0),
        (16.5, 0.45, 0.50, 0.0),
        (17.0, 0.40, 0.60, 0.0),
    )

    def __init__(self, pipeline: HandPipeline, seed: int = 7) -> None:
        super().__init__(pipeline)
        self._rng = np.random.default_rng(seed)

    def start(self) -> None:
        self._status.state = "live"
        self._status.detail = "scripted hand"
        self._status.fps = self.RATE_HZ
        self._spawn(self._loop, "simulated-hand")

    def _loop(self) -> None:
        start = time.perf_counter()
        frame = 0
        while not self._stop.is_set():
            frame += 1
            due = start + frame / self.RATE_HZ
            time.sleep(max(0.0, due - time.perf_counter()))
            self.pipeline.update(self.detections_at(due - start), due)

    def detections_at(self, elapsed: float) -> list[Detection]:
        t = elapsed % self.SCRIPT[-1][0]
        hands = [("R", self.SCRIPT)]
        if self.LEFT_SCRIPT[0][0] <= t <= self.LEFT_SCRIPT[-1][0]:
            hands.append(("L", self.LEFT_SCRIPT))
        x0, y0, x1, y1 = self.pipeline.cfg.region
        out = []
        for label, script in hands:
            u, v, pinch, spread = self.script_at(t, script)
            det = synthetic_hand((x0 + u * (x1 - x0), y0 + v * (y1 - y0)), pinch, label, spread=spread)
            det.landmarks[:] += self._rng.normal(0.0, self.NOISE, det.landmarks.shape)
            out.append(det)
        return out

    @staticmethod
    def script_at(t: float, script: tuple = SCRIPT) -> tuple[float, float, float, float]:
        full = lambda key: (*key[1:], 0.0)[:4]  # noqa: E731  Spread is 0 where it is left out.
        for a, b in zip(script, script[1:]):
            if t <= b[0]:
                k = 0.5 - 0.5 * math.cos(math.pi * (t - a[0]) / (b[0] - a[0]))
                u, v, pinch, spread = (p + (q - p) * k for p, q in zip(full(a), full(b)))
                return u, v, pinch, spread
        return full(script[-1])
