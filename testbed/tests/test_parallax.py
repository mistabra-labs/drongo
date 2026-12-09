"""fit_fixed_point: tall static objects vs movers, seen from a moving camera."""
import numpy as np
import pytest

from drongo import (CameraModel, FrameGeometry, LocalFrame, PoseSample, PoseSigma,
                    chi2_red_quantile, fit_fixed_point, rays_from)

FR = LocalFrame(32.04, 34.84)
CAM = CameraModel.preset("mavic3_wide")
W, H = 1920, 1080
FPS = 30.0


def flight(n, v_ms=14.0, alt=85.0, pitch=-20.0, yaw=17.8):
    """Straight flight along the camera heading; one geometry per frame."""
    yr = np.radians(yaw)
    out = []
    for i in range(n):
        dist = v_ms * i / FPS
        lat, lon = FR.to_wgs84([[dist * np.sin(yr), dist * np.cos(yr)]])[0]
        p = PoseSample(int(i * 1000 / FPS), float(lat), float(lon), alt, yaw, pitch)
        out.append(FrameGeometry.from_pose(p, CAM, W, H, FR))
    return out


def ahead(g0, dist_m, side_m=0.0):
    """A point dist_m ahead of the first camera position, side_m to its right."""
    yr = np.radians(g0.pose.gimbal_yaw_deg)
    fwd, right = np.array([np.sin(yr), np.cos(yr)]), np.array([np.cos(yr), -np.sin(yr)])
    return g0.camera_enu_m[:2] + dist_m * fwd + side_m * right


def observe(geoms, track_en, h_m, px_noise=0.0, rng=None):
    """Pixels of a point that is at track_en(i) (E, N) and height h_m in frame i."""
    uv = np.vstack([g.en_to_pixel([track_en(i)], h_m=h_m) for i, g in enumerate(geoms)])
    assert np.all(np.isfinite(uv)) and np.all((uv >= 0) & (uv <= [W, H])), "point left the frame"
    if px_noise:
        uv = uv + rng.normal(0, px_noise, uv.shape)
    return uv


def fit(geoms, uv, **kw):
    C, d = rays_from(geoms, uv)
    return fit_fixed_point(C, d, **kw)


@pytest.mark.parametrize("h", [0.0, 10.0, 30.0, 60.0])
def test_static_point_height_recovered(h):
    g = flight(60)
    P = ahead(g[0], 250.0, 20.0)
    f = fit(g, observe(g, lambda i: P, h), clearance_m=10.0)
    assert f.h_m == pytest.approx(h, abs=1e-6)
    assert f.rms_m < 1e-6 and np.allclose(f.en, P, atol=1e-6)


def test_point_above_the_drone_uses_upward_rays():
    g = flight(60, pitch=-3.0)
    P = ahead(g[0], 300.0)
    f = fit(g, observe(g, lambda i: P, 120.0), clearance_m=10.0)
    assert f is not None and f.h_m == pytest.approx(120.0, abs=1e-6)


@pytest.mark.parametrize("v,h", [(3.0, 30.0), (2.0, 0.0)])          # bird, car
def test_mover_is_not_a_fixed_point(v, h):
    g = flight(60)
    P = ahead(g[0], 200.0, -30.0)
    f = fit(g, observe(g, lambda i: P + [v * i / FPS, 0.0], h), clearance_m=10.0)
    T = 59 / FPS
    assert f.rms_m > 0.5 * v * T / np.sqrt(12)                         # most of the motion stays unexplained


def test_hovering_camera_no_phantom_height():
    """A camera that does not move gives no parallax. A static point then stays
    put at any height; a mover fans its rays out from the camera, and the
    spread shrinks towards the camera height (the phantom solution). The spread
    in metres therefore cannot decide alone: the noise in metres shrinks the
    same way, so the chi-square test, with sigma at the fitted height, can."""
    rng = np.random.default_rng(3)
    g = flight(60, v_ms=0.0)
    P = ahead(g[0], 200.0)
    static = fit(g, observe(g, lambda i: P, 40.0), clearance_m=10.0)
    assert static.rms_m < 1e-6 and static.parallax_m_per_m < 1e-9
    q = chi2_red_quantile(0.99, 2 * 60 - 3)
    uv = observe(g, lambda i: P + [0.0, 2.0 * i / FPS], 0.0, 0.7, rng)
    mover = _noisy_fit(g, uv, 0.7, PoseSigma())
    assert mover.h_bounded and mover.h_m == pytest.approx(85.0 - 10.0)   # pushed to the clearance limit
    assert mover.chi2_red > 10 * q                                      # yet clearly not a fixed point
    uv = observe(g, lambda i: P, 40.0, 0.7, rng)
    assert _noisy_fit(g, uv, 0.7, PoseSigma()).chi2_red < q


def test_degenerate_inputs():
    g = flight(10)
    C, d = rays_from(g, observe(g, lambda i: ahead(g[0], 200.0), 0.0))
    assert fit_fixed_point(C[:2], d[:2]) is None                        # too few rays
    d_mixed = d.copy(); d_mixed[0, 2] = -d_mixed[0, 2]
    assert fit_fixed_point(C, d_mixed) is None                          # up and down
    assert fit_fixed_point(C, d, h_range=(100.0, 200.0), clearance_m=0) is None   # above the camera


def _sigma(geoms, uv, h, px, ps):
    cov = np.vstack([g.en_covariance(p[None], h_m=h, pixel_sigma_px=px, pose_sigma=ps) for g, p in zip(geoms, uv)])
    return np.sqrt(np.trace(cov, axis1=1, axis2=2) / 2)


def _noisy_fit(geoms, uv, px, ps):
    first = fit(geoms, uv, clearance_m=10.0)                             # unweighted: find h
    sig = _sigma(geoms, uv, first.h_m, px, ps)
    return fit(geoms, uv, sigma_m=sig, clearance_m=10.0)


def test_chi2_calibrated_and_movers_detected():
    """With noise of the size the sigma model states, fixed points pass the
    chi-square test at about the nominal rate and slow movers fail it."""
    rng = np.random.default_rng(7)
    px, ps = 0.7, PoseSigma()
    g = flight(60)
    P = ahead(g[0], 180.0, 10.0)
    chi_static, chi_bird = [], []
    for _ in range(200):
        uv = observe(g, lambda i: P, 35.0, px, rng)
        chi_static.append(_noisy_fit(g, uv, px, ps).chi2_red)
        uv = observe(g, lambda i: P + [0.0, 3.0 * i / FPS], 35.0, px, rng)
        chi_bird.append(_noisy_fit(g, uv, px, ps).chi2_red)
    q = chi2_red_quantile(0.99, 2 * 60 - 3)
    assert np.mean(chi_static) == pytest.approx(1.0, abs=0.15)
    assert np.mean(np.array(chi_static) > q) < 0.04
    assert np.mean(np.array(chi_bird) > q) > 0.95


def test_chi2_quantile_reference_values():
    assert chi2_red_quantile(0.99, 10) == pytest.approx(23.209 / 10, rel=0.01)
    assert chi2_red_quantile(0.95, 100) == pytest.approx(124.342 / 100, rel=0.01)
