"""Turns the movement of a whole hand into a steady, precise screen pointer.

The scaling follows PRISM (Frees, Kessler, Kay 2007): slow movement is geared down
so you can aim finely, fast movement passes through at full scale. Gearing down
leaves the pointer behind the hand; that gap is paid back during fast movement,
where the correction cannot be seen.
"""

from __future__ import annotations

import numpy as np

from .filters import OneEuroFilter


def smoothstep(x: float, lo: float, hi: float) -> float:
    u = min(1.0, max(0.0, (x - lo) / (hi - lo)))
    return u * u * (3.0 - 2.0 * u)


class PrecisionPointer:
    """Positions are in screen space, 0..1 on both axes. The input may go past
    the edges; the output never does."""

    def __init__(
        self,
        slow_gain: float,
        slow_speed: float,
        fast_speed: float,
        max_gap: float,
        min_cutoff: float,
        beta: float,
        aspect: float = 16 / 9,
    ) -> None:
        self.slow_gain = slow_gain
        self.slow_speed = slow_speed
        self.fast_speed = fast_speed
        self.max_gap = max_gap
        # Screen heights to widths, so speed means the same in every direction.
        self._to_widths = np.array([1.0, 1.0 / aspect])
        self._filter = OneEuroFilter(min_cutoff, beta)
        self._hand: np.ndarray | None = None
        self._t = 0.0
        self._speed = 0.0
        self.position = np.zeros(2)
        self.velocity = np.zeros(2)
        self.steadiness = 0.0  # 0 at full speed, 1 when fully geared down.

    def update(self, hand: np.ndarray, t: float) -> None:
        hand = self._filter(hand, t).copy()
        if self._hand is None:
            self._hand, self._t = hand, t
            self.position = np.clip(hand, 0.0, 1.0)
            return
        dt = t - self._t
        if dt <= 0.0:
            return

        delta = hand - self._hand
        self._speed += 0.5 * (float(np.linalg.norm(delta * self._to_widths)) / dt - self._speed)
        pace = smoothstep(self._speed, self.slow_speed, self.fast_speed)
        gain = self.slow_gain + (1.0 - self.slow_gain) * pace

        # Ease back to full gear as the gap nears its limit, so a long slow move
        # keeps up with the hand and there is never a sudden change of speed.
        gap = hand - self.position
        ahead = float(np.dot(gap * self._to_widths, delta * self._to_widths))
        if ahead > 0.0:
            used = float(np.linalg.norm(gap * self._to_widths)) / self.max_gap
            gain += (1.0 - gain) * smoothstep(used, 0.4, 1.0)

        moved = self.position + delta * gain
        moved += (hand - moved) * (1.0 - np.exp(-8.0 * pace * dt))
        moved = np.clip(moved, 0.0, 1.0)

        self.velocity = 0.5 * self.velocity + 0.5 * (moved - self.position) / dt
        self.position = moved
        self.steadiness = 1.0 - pace
        self._hand, self._t = hand, t

    def predict(self, seconds: float) -> tuple[float, float]:
        u, v = np.clip(self.position + self.velocity * seconds, 0.0, 1.0)
        return float(u), float(v)
