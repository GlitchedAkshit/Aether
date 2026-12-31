import numpy as np

from aether.filters import OneEuroFilter
from aether.hands import TrackingConfig

DT = 1.0 / 30.0
CFG = TrackingConfig()


def run(samples):
    f = OneEuroFilter(CFG.min_cutoff, CFG.beta)
    return np.array([f(x, i * DT).copy() for i, x in enumerate(samples)])


def test_still_hand_jitter_is_cut_by_at_least_half():
    rng = np.random.default_rng(1)
    noisy = 0.5 + rng.normal(0.0, 0.0015, 600)
    out = run(noisy)[60:]
    assert np.std(out) < 0.5 * np.std(noisy[60:])


def test_fast_motion_lags_less_than_one_camera_frame():
    t = np.arange(90) * DT
    out = run(0.6 * t)  # A steady sweep: most of the frame in about a second.
    lag_s = np.mean(0.6 * t[45:] - out[45:]) / 0.6
    assert lag_s < DT


def test_duplicate_timestamp_is_ignored():
    f = OneEuroFilter(1.0, 0.0)
    f(1.0, 0.0)
    before = float(f(2.0, 0.1))
    assert float(f(99.0, 0.1)) == before
    assert np.isfinite(before)
