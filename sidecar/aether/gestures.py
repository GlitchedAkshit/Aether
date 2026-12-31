"""Hand poses and the air swipe. Pure logic, no camera needed.

Aiming uses a relaxed hand, so the gestures must not look like one. Both start from
something you only do on purpose: fingers spread wide, or a closed fist."""

from __future__ import annotations

import math
from collections import deque

import numpy as np

WRIST, THUMB_TIP, INDEX_TIP, MIDDLE_KNUCKLE = 0, 4, 8, 9
FINGERS = ((5, 8), (9, 12), (13, 16), (17, 20))  # Knuckle and tip, index to little finger.


def reach(world: np.ndarray) -> np.ndarray:
    """How far each fingertip is from the wrist, in knuckle distances. About 1.8 for
    a straight finger and 1 or less for a curled one."""
    wrist = world[WRIST]
    return np.array([np.linalg.norm(world[tip] - wrist) / max(np.linalg.norm(world[k] - wrist), 1e-6) for k, tip in FINGERS])


def splay(world: np.ndarray) -> float:
    """Degrees between the index and little fingers."""
    a, b = (world[tip] - world[knuckle] for knuckle, tip in (FINGERS[0], FINGERS[3]))
    cosine = float(a @ b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-9)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def read_pose(world: np.ndarray, curled: float, straight: float, spread: float) -> str:
    """'fist', 'palm' (fingers spread wide, thumb out) or ''."""
    fingers = reach(world)
    if (fingers < curled).all():
        return "fist"
    palm = float(np.linalg.norm(world[MIDDLE_KNUCKLE] - world[WRIST]))
    # Closing to pinch also swings the index finger away from the others, so the
    # thumb must be well clear of it.
    thumb_out = float(np.linalg.norm(world[THUMB_TIP] - world[INDEX_TIP])) > 0.95 * palm
    if (fingers > straight).all() and thumb_out and splay(world) > spread:
        return "palm"
    return ""


class SwipeDetector:
    """A fast sideways sweep that starts from a spread hand.

    Fast hands blur, so the tracker can lose one for a frame or two mid-sweep, or
    find it again under another label. This follows the nearest hand across gaps."""

    GAP_S = 0.22
    WINDOW_S = 0.5
    REST_S = 0.15

    def __init__(self, distance: float, speed: float, cooldown: float) -> None:
        self.distance, self.speed, self.cooldown = distance, speed, cooldown
        self.count = 0
        self.direction = ""
        self._path: deque[tuple[float, float, float]] = deque()
        self._palm_at = -math.inf  # When the hand was last seen spread.
        self._fired_at = -math.inf
        self._calm_since = -math.inf
        self._armed = True

    def update(self, t: float, hands: list[tuple[float, float, bool]]) -> None:
        """hands: x, y and whether it is spread, for each free hand. All in image widths."""
        if len(hands) != 1:  # Two hands at once are scaling something.
            if len(hands) > 1 or (self._path and t - self._path[-1][0] > self.GAP_S):
                self._path.clear()
            return
        x, y, spread = hands[0]
        if self._path:
            t0, x0, _ = self._path[-1]
            moving = abs(x - x0) / max(t - t0, 1e-3)
            if t - t0 > self.GAP_S or abs(x - x0) > 0.5:
                self._path.clear()
            if moving > 0.35:
                self._calm_since = math.inf
            elif self._calm_since == math.inf:
                self._calm_since = t
        self._path.append((t, x, y))
        while t - self._path[0][0] > self.WINDOW_S:
            self._path.popleft()
        if spread:
            self._palm_at = t
        if not self._armed:
            # The hand coming back after a swipe is not another swipe.
            self._armed = t - self._fired_at > self.cooldown and t - self._calm_since > self.REST_S
            return
        self._look(t, x, y)

    def _look(self, t: float, x: float, y: float) -> None:
        for t0, x0, y0 in self._path:
            took, dx = t - t0, x - x0
            if took < 0.08 or abs(dx) < self.distance:
                continue
            if abs(dx) / took < self.speed or abs(y - y0) > 0.45 * abs(dx) or self._palm_at < t0 - 0.12:
                continue
            steps = [b[1] - a[1] for a, b in zip(self._path, list(self._path)[1:]) if a[0] >= t0]
            if any(s * dx < -0.01 for s in steps):  # Changed direction on the way.
                continue
            self.count += 1
            self.direction = "right" if dx > 0 else "left"
            self._fired_at, self._armed, self._calm_since = t, False, math.inf
            self._path.clear()
            return
