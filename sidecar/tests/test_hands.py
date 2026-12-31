import numpy as np
import pytest

from aether.hands import Detection, HandPipeline, TrackingConfig, palm_centre, pinch_ratio
from aether.sources import SimulatedSource, synthetic_hand

DT = 1.0 / 30.0
CFG = TrackingConfig()
X0, Y0, X1, Y1 = CFG.region
CENTRE = ((X0 + X1) / 2, (Y0 + Y1) / 2)
SCREEN = np.array([1536, 816])  # CSS pixels, to state limits in something you can picture.


def image(u, v):
    """Camera position that a hand must be at to point at screen position (u, v)."""
    return X0 + u * (X1 - X0), Y0 + v * (Y1 - Y0)


def pixels(pipeline, t):
    return np.array(only(pipeline, t)["cursor"]) * SCREEN


def feed(pipeline, frames, t=0.0):
    for detections in frames:
        t += DT
        pipeline.update(detections, t)
    return t


def only(pipeline, t):
    hands = pipeline.sample(t)
    assert len(hands) == 1
    return hands[0]


def test_synthetic_hand_ratios_straddle_the_thresholds():
    assert pinch_ratio(synthetic_hand(CENTRE, 0.0).world) > 2 * CFG.pinch_exit
    assert pinch_ratio(synthetic_hand(CENTRE, 1.0).world) < CFG.pinch_enter


@pytest.mark.parametrize("label", ["L", "R"])
def test_reticle_follows_the_palm(label):
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 0.0, label)]] * 10)
    hand = only(pipe, t)
    assert hand["id"] == label
    assert hand["cursor"] == pytest.approx([0.5, 0.5], abs=1e-3)
    assert hand["anchor"] == pytest.approx(CENTRE, abs=1e-3)


def test_moving_only_the_index_finger_does_not_move_the_reticle():
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 0.0)]] * 15)
    before = pixels(pipe, t)
    furthest = 0.0
    for bend in [*np.linspace(0, 1, 8), *np.linspace(1, 0, 8)]:
        t = feed(pipe, [[synthetic_hand(CENTRE, 0.0, index_bend=bend)]], t)
        furthest = max(furthest, np.abs(pixels(pipe, t) - before).max())
    assert furthest < 1.0


def test_pinching_does_not_pull_the_reticle_off_target():
    """Real knuckles shift a little in a pinch, so nudge the whole palm by 4 mm."""
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 0.0)]] * 15)
    before = pixels(pipe, t)
    for k in [*np.linspace(0, 1, 6), 1, 1, 1, 1]:
        at = (CENTRE[0] + 0.004 * 1.6 * k, CENTRE[1])
        t = feed(pipe, [[synthetic_hand(at, k)]], t)
    assert only(pipe, t)["pinch"] is True
    assert np.abs(pixels(pipe, t) - before).max() < 8


def sweep(seconds, distance, start=0.3):
    """Move steadily by `distance` screen widths; return how far the reticle went."""
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(image(start, 0.5), 0.0)]] * 15)
    before = only(pipe, t)["cursor"][0]
    for u in np.linspace(start, start + distance, round(seconds / DT)):
        t = feed(pipe, [[synthetic_hand(image(u, 0.5), 0.0)]], t)
    t = feed(pipe, [[synthetic_hand(image(start + distance, 0.5), 0.0)]] * 10, t)
    return only(pipe, t)["cursor"][0] - before


def test_slow_movement_is_geared_down_and_fast_movement_is_not():
    assert sweep(1.0, 0.05) < 0.5 * 0.05
    assert sweep(0.4, 0.5) > 0.85 * 0.5


def test_a_long_slow_move_keeps_up_with_the_hand():
    assert abs(sweep(8.0, 0.6) - 0.6) <= CFG.max_gap + 0.005


def test_gearing_changes_are_smooth():
    """Speeding up steadily must never make the reticle jump between frames."""
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(image(0.1, 0.5), 0.0)]] * 15)
    steps, last = [], only(pipe, t)["cursor"][0]
    for u in 0.1 + 0.8 * np.linspace(0, 1, 60) ** 2:
        t = feed(pipe, [[synthetic_hand(image(u, 0.5), 0.0)]], t)
        now = pipe._tracks["R"].pointer.position[0]
        steps.append(now - last)
        last = now
    assert min(steps) > -1e-3
    assert np.abs(np.diff(steps)).max() < 0.012


@pytest.mark.parametrize("corner", [(0, 0), (1, 0), (0, 1), (1, 1)])
def test_every_corner_is_reachable_with_the_palm_in_view(corner):
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 0.0)]] * 10)
    # A slow approach is the worst case: the gap works against you.
    beyond = [c + (0.09 if c else -0.09) for c in corner]
    for k in np.linspace(0, 1, 90):
        at = image(0.5 + (beyond[0] - 0.5) * k, 0.5 + (beyond[1] - 0.5) * k * 1.0)
        t = feed(pipe, [[synthetic_hand(at, 0.0)]], t)
    assert only(pipe, t)["cursor"] == pytest.approx(corner, abs=0.02)
    x, y = image(*beyond)
    assert 0.0 < x < 1.0 and 0.0 < y < 1.0


def test_a_still_hand_holds_the_reticle_within_a_pixel():
    rng = np.random.default_rng(1)
    pipe = HandPipeline()
    seen, t = [], 0.0
    for i in range(300):
        det = synthetic_hand(CENTRE, 0.0)
        det.landmarks[:] += rng.normal(0.0, 0.0015, (21, 3))
        t = feed(pipe, [[det]], t)
        if i > 60:
            seen.append(pixels(pipe, t))
    assert np.std(seen, axis=0).max() < 1.0


def test_pinch_has_hysteresis():
    pipe = HandPipeline()
    # Find a hand shape whose ratio falls between the two thresholds.
    between = next(
        k for k in np.linspace(0, 1, 200)
        if CFG.pinch_enter + 0.04 < pinch_ratio(synthetic_hand(CENTRE, k).world) < CFG.pinch_exit - 0.04
    )
    t = feed(pipe, [[synthetic_hand(CENTRE, between)]] * 20)
    assert only(pipe, t)["pinch"] is False
    t = feed(pipe, [[synthetic_hand(CENTRE, 1.0)]] * 20, t)
    assert only(pipe, t)["pinch"] is True
    t = feed(pipe, [[synthetic_hand(CENTRE, between)]] * 20, t)
    assert only(pipe, t)["pinch"] is True


def test_held_pinch_survives_a_short_dropout_but_not_a_long_one():
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 1.0)]] * 10)
    t = feed(pipe, [[]] * 5, t)
    assert only(pipe, t)["pinch"] is True
    t = feed(pipe, [[]] * 10, t)
    assert pipe.sample(t) == []


def test_a_flipped_label_does_not_swap_hands():
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand(CENTRE, 1.0)]] * 10)
    real = synthetic_hand(CENTRE, 1.0)
    flipped = Detection("L", real.score, real.landmarks, real.world)
    t = feed(pipe, [[flipped]] * 3, t)
    hand = only(pipe, t)
    assert hand["id"] == "R"
    assert hand["pinch"] is True


def test_two_hands_reported_with_the_same_label_stay_separate():
    pipe = HandPipeline()
    a = synthetic_hand((0.3, 0.4), 0.0)
    b = synthetic_hand((0.8, 0.4), 1.0)
    t = feed(pipe, [[a, b]] * 10)
    hands = pipe.sample(t)
    assert [h["id"] for h in hands] == ["L", "R"]
    assert abs(hands[0]["cursor"][0] - hands[1]["cursor"][0]) > 0.4


def test_cursor_is_clamped_to_the_screen():
    pipe = HandPipeline()
    t = feed(pipe, [[synthetic_hand((0.99, 0.02), 0.0)]] * 5)
    assert only(pipe, t)["cursor"] == [1.0, 0.0]


def test_prediction_beats_holding_the_last_frame():
    """Between 30 Hz camera frames, 60 Hz output should sit nearer the true path."""

    def error(gain):
        pipe = HandPipeline(TrackingConfig(predict_gain=gain))
        errors = []
        for i in range(300):
            s = i * DT
            path = lambda s: (0.5 + 0.35 * np.sin(4.0 * s), 0.5 + 0.35 * np.sin(3.1 * s))  # noqa: E731
            pipe.update([synthetic_hand(image(*path(s)), 0.0)], s)
            for ahead in (0.0, DT / 2):
                if i > 30:
                    errors.append(np.hypot(*np.subtract(only(pipe, s + ahead)["cursor"], path(s + ahead))))
        return float(np.mean(errors))

    assert error(CFG.predict_gain) < 0.85 * error(0.0)


def test_simulated_script_grabs_and_releases():
    source = SimulatedSource(HandPipeline())
    states = []
    for i in range(int(9 * 30)):
        t = i * DT
        source.pipeline.update(source.detections_at(t), t)
        states.append(source.pipeline.sample(t)[0]["pinch"])
    edges = sum(a != b for a, b in zip(states, states[1:]))
    assert edges == 4  # Two grabs, two releases, no flicker.


def tilted(degrees, pinch=0.0, scale=1.6):
    """A hand turned about its palm centre, as when it lies on a desk."""
    det = synthetic_hand((0.5, 0.5), pinch, scale=scale)
    centre = palm_centre(det.landmarks)
    a = np.radians(degrees)
    flat = (det.landmarks[:, :2] - centre) * (4 / 3, 1)
    det.landmarks[:, :2] = flat @ np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]]) * (3 / 4, 1) + centre
    return det


def hold(pipeline, det, start, seconds):
    for i in range(round(seconds / DT)):
        pipeline.update([det], start + i * DT)
    return pipeline.sample(start + seconds)[0], start + seconds


def test_resting_or_distant_hand_never_takes_control():
    # Angle and size measured from a real resting hand: 75 degrees, 0.077.
    for det in (tilted(75), tilted(-75), tilted(75, pinch=1.0), tilted(0, scale=0.4)):
        hand, _ = hold(HandPipeline(), det, 0.0, 2.0)
        assert not hand["raised"] and not hand["pinch"]


def test_raised_hand_takes_control_and_gives_it_up_when_rested():
    pipeline = HandPipeline()
    hand, t = hold(pipeline, tilted(35), 0.0, 0.2)
    assert hand["raised"]
    hand, t = hold(pipeline, tilted(80), t, 0.4)
    assert hand["raised"], "a brief dip must not drop control"
    hand, t = hold(pipeline, tilted(80), t, 0.6)
    assert not hand["raised"]
    hand, t = hold(pipeline, tilted(60), t, 1.0)
    assert not hand["raised"], "between the two angles nothing changes"


def test_tilting_while_pinched_keeps_hold():
    pipeline = HandPipeline()
    _, t = hold(pipeline, tilted(0, pinch=1.0), 0.0, 0.5)
    hand, _ = hold(pipeline, tilted(85, pinch=1.0), t, 2.0)
    assert hand["raised"] and hand["pinch"]


def test_simulated_hands_pull_the_core_open_and_shut():
    source = SimulatedSource(HandPipeline())
    gaps = {}
    for i in range(int(17 * 30)):
        t = i * DT
        source.pipeline.update(source.detections_at(t), t)
        hands = source.pipeline.sample(t)
        if len(hands) == 2 and all(h["pinch"] for h in hands):
            gaps[t] = hands[1]["anchor"][0] - hands[0]["anchor"][0]
    first = [g for t, g in gaps.items() if t < 13]
    second = [g for t, g in gaps.items() if t > 13]
    assert max(first) - first[0] > 0.25
    assert second[0] - second[-1] > 0.2


def test_simulated_hand_goes_where_the_script_says():
    source = SimulatedSource(HandPipeline())
    for i in range(int(9 * 30)):
        t = i * DT
        source.pipeline.update(source.detections_at(t), t)
        u, v, *_ = source.script_at(t)
        right = next(h for h in source.pipeline.sample(t) if h["id"] == "R")
        assert np.hypot(*np.subtract(right["cursor"], (u, v))) < 0.13
