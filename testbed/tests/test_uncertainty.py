"""en_covariance: linear error propagation checked analytically and by Monte Carlo."""
import numpy as np
import pytest

from drongo import FrameGeometry, PoseSigma

from .conftest import H, W


def test_pixel_sigma_nadir_is_gsd(make_geom):
    g = make_geom(alt=85, pitch=-90)
    c = g.en_covariance([[W / 2, H / 2]], pixel_sigma_px=1.0)[0]
    gsd = g.gsd_m_per_px()[0]
    assert np.sqrt(np.diag(c)) == pytest.approx([gsd, gsd], rel=1e-6)


def test_position_sigma_adds_isotropically(make_geom):
    g = make_geom(alt=85, pitch=-40, yaw=30)
    c = g.en_covariance([[100, 1500], [3000, 900]], pose_sigma=PoseSigma(pos_m=2.0))
    assert np.allclose(c, np.broadcast_to(np.eye(2) * 4.0, c.shape))


def test_pitch_sigma_oblique_analytic(make_geom):
    pitch = -15.0
    g = make_geom(alt=85, pitch=pitch, yaw=0)
    c = g.en_covariance([[W / 2, H / 2]], pose_sigma=PoseSigma(pitch_deg=0.1))[0]
    dep = np.radians(-pitch)                                      # centre ray depression = -pitch
    expect = 85 / np.sin(dep) ** 2 * np.radians(0.1)              # d(range)/d(depression)
    assert np.sqrt(c[1, 1]) == pytest.approx(expect, rel=2e-3)    # yaw 0: range is north
    assert abs(c[0, 0]) < 1e-9


def test_monte_carlo_agrees(make_geom):
    rng = np.random.default_rng(1)
    g = make_geom(alt=85, pitch=-25, yaw=17.8, roll=0.5)
    uv = np.array([[900.0, 1700.0], [2900.0, 1300.0]])
    ps = PoseSigma(yaw_deg=0.2, pitch_deg=0.1, roll_deg=0.1, alt_m=0.5)
    pred = g.en_covariance(uv, h_m=20.0, pixel_sigma_px=0.7, pose_sigma=ps)
    pts = []
    for _ in range(4000):
        p = g.pose.with_(gimbal_yaw_deg=g.pose.gimbal_yaw_deg + rng.normal(0, 0.2),
                         gimbal_pitch_deg=g.pose.gimbal_pitch_deg + rng.normal(0, 0.1),
                         gimbal_roll_deg=g.pose.gimbal_roll_deg + rng.normal(0, 0.1))
        gi = FrameGeometry(p, g.intrinsics, g.frame, g.ground,
                           camera_enu_m=g.camera_enu_m + [0, 0, rng.normal(0, 0.5)])
        pts.append(gi.pixel_to_en(uv + rng.normal(0, 0.7, uv.shape), 20.0))
    emp = np.array([np.cov(np.array(pts)[:, k].T) for k in range(len(uv))])
    for k in range(len(uv)):
        assert np.trace(emp[k]) == pytest.approx(np.trace(pred[k]), rel=0.1)


def test_missed_rays_are_nan(make_geom):
    g = make_geom(alt=85, pitch=-5)                               # top rows see sky
    c = g.en_covariance([[W / 2, 0.0]], pixel_sigma_px=1.0)
    assert np.all(np.isnan(c))
