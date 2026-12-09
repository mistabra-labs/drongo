"""Synthetic masts, moving cars and birds: drawn where the truth says, truth complete."""
import numpy as np
import pytest

from drongo import CameraModel, FrameGeometry

from testbed.synth.demo import recorded_telemetry
from testbed.synth.flights import cruise
from testbed.synth.objects import objects_truth, place_objects
from testbed.synth.render import Look, MipTexture, render_rgb
from testbed.synth.scenario import TelemetryNoise
from testbed.synth.terrain import make_urban

CAM = CameraModel.preset("mavic3_wide")
W, H = 640, 360


@pytest.fixture(scope="module")
def setup():
    sc = cruise(fps=10.0, duration_s=6.0, seed=2, wind=0.0)
    tex = make_urban(150.0, 0.3, seed=2)
    masts, movers = place_objects(sc, CAM, W, H, np.random.default_rng(2), tex.scene)
    tex.scene.masts, tex.scene.movers = masts, movers
    return sc, MipTexture(tex), masts, movers


def _diff_at(sc, mip, i, X, r=6):
    """Pixel change at the projection of 3D point X when objects are drawn."""
    g = FrameGeometry.from_pose(sc.poses[i], CAM, W, H, sc.frame)
    uv = g.en_to_pixel([X[:2]], h_m=X[2])[0]
    if not np.all(np.isfinite(uv)) or not (r <= uv[0] < W - r and r <= uv[1] < H - r):
        return None
    look = Look(noise_sigma=0, vignette=0)
    a = render_rgb(mip, g, look, objects=True).astype(float)
    sc_ = mip.tex.scene
    saved = sc_.masts, sc_.movers
    sc_.masts, sc_.movers = [], []
    try:
        b = render_rgb(mip, g, look, objects=True).astype(float)
    finally:
        sc_.masts, sc_.movers = saved
    u, v = int(uv[0]), int(uv[1])
    return float(np.abs(a - b)[v - r:v + r, u - r:u + r].max())


def test_objects_are_placed(setup):
    _, _, masts, movers = setup
    assert len(masts) >= 3
    assert {m.kind for m in movers} == {"car", "bird"}
    t = objects_truth(masts, movers)
    assert len(t["masts"]) == len(masts) and len(t["movers"]) == len(movers)


def test_mast_top_drawn_at_truth(setup):
    sc, mip, masts, _ = setup
    hits = [d for m in masts for i in (20, 40)
            if (d := _diff_at(sc, mip, i, np.array([*m.en, m.height_m - 1.0]))) is not None]
    assert hits and max(hits) > 40


def test_bird_drawn_where_its_keyframes_say(setup):
    sc, mip, _, movers = setup
    hits = []
    for mv in (m for m in movers if m.kind == "bird"):
        for i in (10, 25, 40):
            pos, _ = mv.at(sc.poses[i].t_ms / 1000)
            d = _diff_at(sc, mip, i, pos, r=3)
            if d is not None:
                hits.append(d)
    assert hits and max(hits) > 40


def test_gps_fix_every_repeats_positions():
    sc = cruise(fps=30.0, duration_s=2.0, seed=1, wind=0.0)
    rec = recorded_telemetry(sc, TelemetryNoise(gps_fix_every=3))
    ll = [(p.lat_deg, p.lon_deg) for p in rec]
    assert all(ll[i] == ll[i - i % 3] for i in range(len(ll)))
    assert len(set(ll)) == pytest.approx(len(ll) / 3, abs=1)
