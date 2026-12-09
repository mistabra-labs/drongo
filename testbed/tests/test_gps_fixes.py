"""GPS-hold collapsing: receivers that write the same fix for several samples."""
import numpy as np
import pytest

from drongo import LocalFrame, PoseSample, TelemetryTrack

LAT, LON = 32.04, 34.84
FR = LocalFrame(LAT, LON)
DT = 1000 / 30                         # 30 Hz samples


def staircase(v_ms=14.0, fix_hz=10, seconds=4.0, stand_still_s=0.0):
    """Samples at 30 Hz; the position is a fix taken at fix_hz and repeated until the next one.
    Returns (samples, true north position per sample)."""
    out, truth = [], []
    n = int(seconds * 30)
    fix_every = round(30 / fix_hz)
    for i in range(n):
        t = i * DT
        moving_t = max(0.0, t / 1000 - stand_still_s)
        north_true = v_ms * moving_t
        k = (i // fix_every) * fix_every                      # sample at which the current fix appeared
        north_fix = v_ms * max(0.0, k * DT / 1000 - stand_still_s)
        lat, lon = FR.to_wgs84([[0.0, north_fix]])[0]
        out.append(PoseSample(int(round(t)), float(lat), float(lon), 85.0, 0.0, -30.0))
        truth.append(north_true)
    return out, np.array(truth)


def north(track, t):
    p = track.at(t)
    return FR.to_enu([[p.lat_deg, p.lon_deg]])[0, 1]


def test_staircase_removed():
    s, truth = staircase()
    fixes = TelemetryTrack(s)                                  # default positions="fixes"
    raw = TelemetryTrack(s, positions="samples")
    t = [x.t_ms for x in s]
    err_fixes = np.array([north(fixes, ti) for ti in t]) - truth
    err_raw = np.array([north(raw, ti) for ti in t]) - truth
    assert np.abs(err_raw).max() > 0.8                         # 14 m/s x 66 ms of stale fix
    assert np.abs(err_fixes).max() < 0.02                      # rounding of t_ms only


def test_standing_still_is_kept():
    s, truth = staircase(stand_still_s=2.0)
    tr = TelemetryTrack(s)
    still = [north(tr, x.t_ms) for x in s if x.t_ms < 1900]
    assert np.ptp(still) == 0.0                                # no creeping towards the first move
    moving = [(north(tr, x.t_ms), tr_truth) for x, tr_truth in zip(s, truth) if x.t_ms > 2200]
    assert max(abs(a - b) for a, b in moving) < 0.05


def test_live_append_matches_batch():
    s, _ = staircase()
    batch = TelemetryTrack(s)
    live = TelemetryTrack([s[0]])
    for x in s[1:]:
        live.append(x)
    for t in np.linspace(0, s[-1].t_ms, 97):
        a, b = batch.at(t), live.at(t)
        assert (a.lat_deg, a.lon_deg) == pytest.approx((b.lat_deg, b.lon_deg), abs=1e-12)


def test_after_newest_fix_motion_continues():
    s, truth = staircase()
    tr = TelemetryTrack(s[:-1])                               # newest fix repeated at the end
    assert abs(north(tr, s[-2].t_ms) - truth[-2]) < 0.02


def test_positions_mode_validated_and_carried():
    s, _ = staircase(seconds=1.0)
    with pytest.raises(ValueError):
        TelemetryTrack(s, positions="spline")
    tr = TelemetryTrack(s, positions="samples", max_hold_ms=200).with_time_offset(10)
    assert tr.positions == "samples" and tr.max_hold_ms == 200
