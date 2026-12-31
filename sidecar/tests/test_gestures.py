import json

import numpy as np
import pytest

from aether.gestures import SwipeDetector, reach, read_pose, splay
from aether.hands import HandPipeline, TrackingConfig
from aether.sources import SimulatedSource, synthetic_hand

CFG = TrackingConfig()
FPS = 20.0  # What the real webcam delivers.
MIDDLE = (0.5, 0.55)


def pose_of(det):
    return read_pose(det.world, CFG.curled, CFG.straight, CFG.spread)


@pytest.mark.parametrize("label", ["L", "R"])
@pytest.mark.parametrize(("spread", "pose"), [(1.0, "palm"), (0.0, ""), (-1.0, "fist"), (0.15, ""), (-0.4, "")])
def test_reads_poses_and_leaves_a_relaxed_hand_alone(label, spread, pose):
    assert pose_of(synthetic_hand(MIDDLE, 0.0, label, spread=spread)) == pose


def test_poses_survive_noise_and_tilt():
    rng = np.random.default_rng(3)
    for spread, pose in ((1.0, "palm"), (0.0, ""), (-1.0, "fist")):
        hits = 0
        for _ in range(200):
            det = synthetic_hand(MIDDLE, 0.0, spread=spread)
            tilt = np.radians(rng.uniform(-30, 30))
            turn = np.array(((np.cos(tilt), 0, np.sin(tilt)), (0, 1, 0), (-np.sin(tilt), 0, np.cos(tilt))))
            det.world[:] = det.world @ turn.T + rng.normal(0, 0.002, det.world.shape)
            hits += pose_of(det) == pose
        assert hits / 200 > 0.9, (spread, hits)


def test_a_pinch_is_never_a_pose():
    for k in np.linspace(0, 1, 11):
        assert pose_of(synthetic_hand(MIDDLE, k)) == ""


def run(frames, fps=FPS, pipe=None, t=0.0):
    """Feed (u, spread) or (u, spread, pinch) frames; None is a frame with no hand found."""
    pipe = pipe or HandPipeline()
    seen = []
    for frame in frames:
        t += 1 / fps
        if frame is None:
            pipe.update([], t)
        else:
            u, spread, *pinch = frame
            pipe.update([synthetic_hand((u, 0.55), *(pinch or [0.0]), spread=spread)], t)
        seen += pipe.sample(t)
    return pipe, seen, t


def test_closing_a_fist_does_not_pinch():
    _, seen, _ = run([(0.5, 0.0)] * 6 + [(0.5, -k) for k in np.linspace(0, 1, 7)] + [(0.5, -1.0)] * 10)
    assert not any(h["pinch"] for h in seen)
    assert seen[-1]["pose"] == "fist"


def test_a_real_pinch_still_works_and_reports_no_pose():
    _, seen, _ = run([(0.5, 0.0, 0.0)] * 6 + [(0.5, 0.0, 1.0)] * 10)
    assert seen[-1]["pinch"] and seen[-1]["pose"] == ""


def glide(start, end, seconds, spread, fps=FPS):
    """A sweep that speeds up and slows down as an arm does."""
    k = np.linspace(0, 1, max(2, round(seconds * fps)))
    return [(start + (end - start) * (10 * p**3 - 15 * p**4 + 6 * p**5), spread) for p in k]


HOLD = [(0.75, 1.0)] * 6


@pytest.mark.parametrize("fps", [12.0, 20.0, 30.0])
@pytest.mark.parametrize("seconds", [0.25, 0.4])
def test_swipes_both_ways(fps, seconds):
    pipe, _, _ = run(HOLD + glide(0.75, 0.25, seconds, 1.0, fps), fps)
    assert pipe.swipe == {"n": 1, "to": "left"}
    pipe, _, _ = run([(0.25, 1.0)] * 6 + glide(0.25, 0.75, seconds, 1.0, fps), fps)
    assert pipe.swipe == {"n": 1, "to": "right"}


def test_a_swipe_survives_blurred_frames():
    sweep = glide(0.75, 0.25, 0.4, 1.0)
    sweep[3] = sweep[4] = None
    assert run(HOLD + sweep + [(0.25, 0.0)] * 3)[0].swipe["n"] == 1


def test_the_hand_coming_back_is_not_a_second_swipe():
    frames = HOLD + glide(0.75, 0.25, 0.35, 1.0) + [(0.25, 1.0)] * 3 + glide(0.25, 0.75, 0.35, 1.0) + [(0.75, 1.0)] * 6
    pipe, _, t = run(frames)
    assert pipe.swipe == {"n": 1, "to": "left"}
    # Once it has rested, the next one counts.
    pipe, _, _ = run([(0.75, 1.0)] * 20 + glide(0.75, 0.25, 0.35, 1.0), pipe=pipe, t=t)
    assert pipe.swipe["n"] == 2


@pytest.mark.parametrize(
    ("what", "frames"),
    [
        ("fast aiming with a relaxed hand", [(0.8, 0.0)] * 6 + glide(0.8, 0.15, 0.35, 0.0)),
        ("a slow spread hand", HOLD + glide(0.75, 0.25, 1.6, 1.0)),
        ("a short flick", HOLD + glide(0.75, 0.58, 0.2, 1.0)),
        ("a wobble", HOLD + glide(0.75, 0.6, 0.15, 1.0) + glide(0.6, 0.75, 0.15, 1.0) + glide(0.75, 0.6, 0.15, 1.0)),
    ],
)
def test_ordinary_movement_is_not_a_swipe(what, frames):
    assert run(frames)[0].swipe["n"] == 0, what


def test_vertical_and_two_handed_movement_is_not_a_swipe():
    detector = SwipeDetector(CFG.swipe_distance, CFG.swipe_speed, CFG.swipe_wait_s)
    for i in range(10):
        detector.update(i / 20, [(0.5 + i * 0.04, 0.1 + i * 0.05, True)])
    assert detector.count == 0
    for i in range(10):
        detector.update(2 + i / 20, [(0.4 - i * 0.05, 0.5, True), (0.6 + i * 0.05, 0.5, True)])
    assert detector.count == 0


def test_the_scripted_demo_makes_every_gesture():
    pipe = HandPipeline()
    source = SimulatedSource(pipe)
    poses, swipes = [], []
    length = SimulatedSource.SCRIPT[-1][0]
    for i in range(round(length * 30)):
        t = i / 30
        pipe.update(source.detections_at(t), t)
        for hand in pipe.sample(t):
            json.dumps(hand)  # The HUD gets nothing at all if any value will not encode.
            if hand["pose"] and (not poses or poses[-1] != hand["pose"]):
                poses.append(hand["pose"])
        if pipe.swipe["n"] > len(swipes):
            swipes.append(pipe.swipe["to"])
    assert swipes == ["left", "right"]
    assert poses == ["palm", "fist", "palm"]


def test_measures_mean_what_they_say():
    straight, fist = synthetic_hand(MIDDLE, 0.0).world, synthetic_hand(MIDDLE, 0.0, spread=-1.0).world
    assert reach(straight).min() > CFG.straight and reach(fist).max() < CFG.curled
    assert splay(synthetic_hand(MIDDLE, 0.0, spread=1.0).world) > CFG.spread + 10
