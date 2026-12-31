"""Turns raw per-frame hand detections into stable, pointer-ready hand state.

Pure logic with no camera or MediaPipe dependency, so all of it is unit-tested.

Coordinates: image space is normalised 0..1 and mirrored (moving your right hand
right increases x). Screen space is normalised 0..1 across the HUD.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass

import numpy as np

from .filters import OneEuroFilter
from .gestures import SwipeDetector, reach, read_pose
from .pointer import PrecisionPointer

WRIST = 0
THUMB_TIP = 4
INDEX_TIP = 8
MIDDLE_MCP = 9
# The wrist and the four finger knuckles. Bending a finger or pinching barely moves
# these, and averaging five points also averages out much of the camera noise.
PALM = (0, 5, 9, 13, 17)


@dataclass(frozen=True)
class TrackingConfig:
    # Where the centre of your palm must travel, in the camera image, to cover the
    # whole screen. A larger area makes the pointer less sensitive. The margins
    # keep your fingers in view at the screen edges, and the 16:9 shape makes
    # sideways and vertical movement feel the same.
    region: tuple[float, float, float, float] = (0.10, 0.24, 0.90, 0.84)

    # Precision. Below slow_speed the pointer moves at slow_gain times your hand's
    # movement; above fast_speed it moves at full scale. Speeds are in screen
    # widths per second. Lower slow_gain for finer aiming.
    slow_gain: float = 0.35
    slow_speed: float = 0.10
    fast_speed: float = 0.80
    # The furthest the pointer may lag the hand while geared down, in screen widths.
    max_gap: float = 0.08

    # One-Euro smoothing: for the pointer (screen units) and the drawn wireframe.
    pointer_cutoff: float = 0.8
    pointer_beta: float = 25.0
    min_cutoff: float = 0.6
    beta: float = 30.0

    # Pinch = thumb-to-index distance / palm length. Two thresholds (hysteresis)
    # stop the pinch flickering when the fingers hover near the boundary.
    pinch_enter: float = 0.35
    pinch_exit: float = 0.50

    # Only a raised hand is in control, so one resting on the desk or a keyboard
    # leaves the pointer alone. A hand counts as raised when it is roughly upright
    # and close enough; it loses control after resting for rest_s. Angles are in
    # degrees from upright. Sizes are palm length over image height: 0.09 is about
    # 1.2 m from a typical webcam, so lower it to stand further back.
    raise_angle: float = 50.0
    raise_size: float = 0.09
    rest_angle: float = 70.0
    rest_size: float = 0.06
    rest_s: float = 0.6

    # Gestures. A fist has every fingertip within `curled` knuckle distances of the
    # wrist. An open palm has every finger beyond `straight`, and at least `spread`
    # degrees between the index and little fingers. A relaxed hand spreads about
    # 15 to 25, so raise `spread` if the menu opens when you did not ask for it.
    curled: float = 1.25
    straight: float = 1.45
    spread: float = 32.0
    # A swipe covers this share of the camera image's width, at this many image
    # widths per second or faster. Then it waits, so your hand can come back.
    swipe_distance: float = 0.26
    swipe_speed: float = 0.9
    swipe_wait_s: float = 0.8

    # How long a hand survives without a detection before it is dropped. Longer
    # while pinching, so one missed frame does not drop what you are holding.
    grace_s: float = 0.15
    grace_pinched_s: float = 0.30

    # Prediction between camera frames. Covers a 20 fps camera plus inference time.
    max_predict_s: float = 0.060
    predict_gain: float = 0.9

    # A detection this close to a known hand is that hand, whatever its label.
    match_radius: float = 0.18


@dataclass(frozen=True)
class Detection:
    label: str  # "L" or "R"
    score: float
    landmarks: np.ndarray  # (21, 3), mirrored image space
    world: np.ndarray  # (21, 3), metres


def pinch_ratio(world: np.ndarray) -> float:
    palm = float(np.linalg.norm(world[MIDDLE_MCP] - world[WRIST]))
    if palm < 1e-6:
        return 1.0
    return float(np.linalg.norm(world[THUMB_TIP] - world[INDEX_TIP])) / palm


def palm_pose(landmarks: np.ndarray) -> tuple[float, float]:
    """Degrees from upright, and palm length as a share of the image height."""
    dx, dy = landmarks[MIDDLE_MCP, :2] - landmarks[WRIST, :2]
    dx *= 4.0 / 3.0  # The camera image is 4:3, so x units are wider than y units.
    return abs(math.degrees(math.atan2(dx, -dy))), math.hypot(dx, dy)


def palm_centre(landmarks: np.ndarray) -> np.ndarray:
    return landmarks[PALM, :2].mean(axis=0)


class HandTrack:
    """Filtered state of one physical hand."""

    def __init__(self, label: str, cfg: TrackingConfig) -> None:
        self.label = label
        self.cfg = cfg
        self.raised = False
        self.pinched = False
        self.pose = ""  # fist, palm or nothing in particular.
        self._pose_seen = ""
        self.ratio = 1.0
        self.score = 0.0
        self.last_seen = 0.0
        self._upright_at = 0.0
        self.raw_wrist = np.zeros(2)
        self.raw_landmarks = np.zeros((21, 3))
        self.landmarks = np.zeros((21, 3))
        self.pointer = PrecisionPointer(
            cfg.slow_gain, cfg.slow_speed, cfg.fast_speed, cfg.max_gap, cfg.pointer_cutoff, cfg.pointer_beta
        )
        self._landmark_filter = OneEuroFilter(cfg.min_cutoff, cfg.beta)
        self._ratio_filter = OneEuroFilter(min_cutoff=4.0, beta=2.0)

    def update(self, det: Detection, t: float) -> None:
        cfg = self.cfg
        self.score = det.score
        self.raw_landmarks = det.landmarks
        self.raw_wrist = det.landmarks[WRIST, :2].copy()
        self.landmarks = self._landmark_filter(det.landmarks, t)
        self.ratio = float(self._ratio_filter(pinch_ratio(det.world), t))
        # Judged before the pinch, so a hand cannot let go by tilting mid-grab.
        self._judge_raised(det.landmarks, t)
        if self.pinched:
            self.pinched = self.raised and self.ratio < cfg.pinch_exit
        else:
            # In a fist the thumb rests against the index finger, which measures like
            # a pinch. A real pinch keeps the index finger partly extended.
            self.pinched = self.raised and self.ratio < cfg.pinch_enter and bool(reach(det.world)[0] > cfg.curled)
        seen = read_pose(det.world, cfg.curled, cfg.straight, cfg.spread) if self.raised and not self.pinched else ""
        self.pose = seen if seen == self._pose_seen else ""  # Two frames in a row, so one odd frame is ignored.
        self._pose_seen = seen

        x0, y0, x1, y1 = cfg.region
        x, y = palm_centre(det.landmarks)
        self.pointer.update(np.array([(x - x0) / (x1 - x0), (y - y0) / (y1 - y0)]), t)
        self.last_seen = t

    def _judge_raised(self, landmarks: np.ndarray, t: float) -> None:
        cfg = self.cfg
        angle, size = palm_pose(landmarks)
        if not self.raised:
            self.raised = angle < cfg.raise_angle and size > cfg.raise_size
            self._upright_at = t
        elif self.pinched or (angle < cfg.rest_angle and size > cfg.rest_size):
            self._upright_at = t
        elif t - self._upright_at > cfg.rest_s:
            self.raised = False

    def expired(self, t: float) -> bool:
        grace = self.cfg.grace_pinched_s if self.pinched else self.cfg.grace_s
        return t - self.last_seen > grace

    def cursor(self, t: float) -> tuple[float, float]:
        """Screen-space pointer, extrapolated from the last camera frame to t."""
        ahead = min(max(t - self.last_seen, 0.0), self.cfg.max_predict_s)
        return self.pointer.predict(ahead * self.cfg.predict_gain)


class HandPipeline:
    """Thread-safe: the vision thread calls update(), the 60 Hz clock calls sample()."""

    def __init__(self, cfg: TrackingConfig | None = None) -> None:
        self.cfg = cfg or TrackingConfig()
        self._tracks: dict[str, HandTrack] = {}
        self._swipes = SwipeDetector(self.cfg.swipe_distance, self.cfg.swipe_speed, self.cfg.swipe_wait_s)
        self._lock = threading.Lock()

    def update(self, detections: list[Detection], t: float) -> None:
        with self._lock:
            self._drop_expired(t)
            for label, det in self._assign(detections).items():
                track = self._tracks.get(label)
                if track is None:
                    track = self._tracks[label] = HandTrack(label, self.cfg)
                track.update(det, t)
            free = [h for h in self._tracks.values() if h.last_seen == t and h.raised and not h.pinched]
            centres = [(palm_centre(h.raw_landmarks), h.pose == "palm") for h in free]
            self._swipes.update(t, [(float(c[0]), float(c[1]) * 0.75, spread) for c, spread in centres])

    @property
    def swipe(self) -> dict:
        """The latest swipe. The number goes up with each one, so none is missed or repeated."""
        return {"n": self._swipes.count, "to": self._swipes.direction}

    def sample(self, t: float) -> list[dict]:
        with self._lock:
            self._drop_expired(t)
            out = []
            for label in sorted(self._tracks):
                track = self._tracks[label]
                u, v = track.cursor(t)
                out.append(
                    {
                        "id": label,
                        "cursor": [round(u, 5), round(v, 5)],
                        "anchor": np.round(palm_centre(track.landmarks), 4).tolist(),
                        "steady": round(track.pointer.steadiness, 3),
                        "raised": track.raised,
                        "pinch": track.pinched,
                        "pose": track.pose,
                        "ratio": round(track.ratio, 3),
                        "score": round(track.score, 3),
                        "pts": np.round(track.landmarks, 4).tolist(),
                    }
                )
            return out

    def clear(self) -> None:
        with self._lock:
            self._tracks.clear()

    def _drop_expired(self, t: float) -> None:
        for label in [k for k, track in self._tracks.items() if track.expired(t)]:
            del self._tracks[label]

    def _assign(self, detections: list[Detection]) -> dict[str, Detection]:
        """Match detections to hands by position first, then by reported label.

        MediaPipe sometimes flips left/right for a frame, or gives both hands the
        same label. Trusting the label alone would drop a panel mid-drag.
        """
        assigned: dict[str, Detection] = {}
        remaining = sorted(detections, key=lambda d: d.score, reverse=True)[:2]

        pairs = sorted(
            (
                (float(np.linalg.norm(d.landmarks[WRIST, :2] - track.raw_wrist)), i, label)
                for i, d in enumerate(remaining)
                for label, track in self._tracks.items()
            ),
        )
        used: set[int] = set()
        for distance, i, label in pairs:
            if distance <= self.cfg.match_radius and i not in used and label not in assigned:
                assigned[label] = remaining[i]
                used.add(i)

        for i, det in enumerate(remaining):
            if i in used:
                continue
            other = "L" if det.label == "R" else "R"
            label = det.label if det.label not in assigned else other
            if label not in assigned:
                # A far-away detection under a known label is a different hand (or
                # a teleport): start clean instead of smearing across the gap.
                self._tracks.pop(label, None)
                assigned[label] = det
        return assigned
