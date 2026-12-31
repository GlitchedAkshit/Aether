"""One-Euro filter (Casiez, Roussel, Vogel 2012), vectorised over numpy arrays.

The filter is a low-pass whose cutoff rises with speed: a still hand gets heavy
smoothing (no jitter), a moving hand gets almost none (no lag).
"""

from __future__ import annotations

import math

import numpy as np


def _alpha(cutoff: np.ndarray | float, dt: float) -> np.ndarray | float:
    tau = 1.0 / (2.0 * math.pi * cutoff)
    return 1.0 / (1.0 + tau / dt)


class OneEuroFilter:
    """Filters an array of any fixed shape. Call with a timestamp in seconds."""

    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.value: np.ndarray | None = None
        self.velocity: np.ndarray | None = None
        self._t = 0.0

    def reset(self) -> None:
        self.value = None
        self.velocity = None

    def __call__(self, x: np.ndarray | float, t: float) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        if self.value is None or self.velocity is None:
            self.value = x.copy()
            self.velocity = np.zeros_like(x)
            self._t = t
            return self.value

        dt = t - self._t
        if dt <= 0.0:
            # Duplicate or out-of-order timestamp: nothing new to learn.
            return self.value

        raw_velocity = (x - self.value) / dt
        a_d = _alpha(self.d_cutoff, dt)
        self.velocity = a_d * raw_velocity + (1.0 - a_d) * self.velocity

        cutoff = self.min_cutoff + self.beta * np.abs(self.velocity)
        a = _alpha(cutoff, dt)
        self.value = a * x + (1.0 - a) * self.value
        self._t = t
        return self.value
