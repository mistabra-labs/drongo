"""Google Earth Studio 3D tracking export -> DJI telemetry."""
import json
import math

import numpy as np
import pytest

from testbed.synth.from_ges import SPHERE_R_M, _enu_basis, _rot_xyz, camera_angles, read_ges


def ges_rotation(lat, lon, yaw, pitch, roll):
    """Inverse of camera_angles: GES rotation (intrinsic XYZ Euler, ECEF,
    OpenCV camera axes) for a camera pose in drongo's convention."""
    e, n, u = _enu_basis(lat, lon)
    y, p, r = np.radians([yaw, pitch, roll])
    fwd = math.cos(p) * (math.sin(y) * e + math.cos(y) * n) + math.sin(p) * u
    right0 = math.cos(y) * e - math.sin(y) * n                     # level right vector
    up0 = np.cross(right0, fwd)
    right = math.cos(r) * right0 - math.sin(r) * up0               # right side down for positive roll
    down = np.cross(fwd, right)
    M = np.column_stack([right, down, fwd])
    ay = math.asin(max(-1, min(1, M[0, 2])))
    ax = math.atan2(-M[1, 2], M[2, 2])
    az = math.atan2(-M[0, 1], M[0, 0])
    assert np.allclose(_rot_xyz(*np.degrees([ax, ay, az])), M, atol=1e-9)
    return dict(zip("xyz", np.degrees([ax, ay, az])))


@pytest.mark.parametrize("yaw,pitch,roll", [(54.3, -33.1, 0.0), (179.0, -24.0, 0.0), (300.0, -60.0, 5.0),
                                            (10.0, -89.0, 0.0), (90.0, -10.0, -8.0)])
def test_camera_angles_round_trip(yaw, pitch, roll):
    lat, lon = 40.5976, -73.9190
    y, p, r = camera_angles(ges_rotation(lat, lon, yaw, pitch, roll), lat, lon)
    assert abs(((y - yaw + 180) % 360) - 180) < 1e-6 and abs(p - pitch) < 1e-6 and abs(r - roll) < 1e-6


def test_a_real_ges_record():
    """First frame of a GES export over Marine Park, Brooklyn: a level camera
    looking north-east and 33 deg down."""
    rot = {"x": 270.98947210200697, "y": 26.799795556765904, "z": 37.64339220036878}
    y, p, r = camera_angles(rot, 40.59761876174102, -73.91902374056262)
    assert round(y, 1) == 54.3 and round(p, 1) == -33.1 and abs(r) < 1e-6


def test_read_ges(tmp_path):
    lat, lon = 40.6, -73.9
    frames = []
    for i in range(4):
        alt = 300.0 - 10 * i
        la = lat + i * 1e-4
        rr = SPHERE_R_M + alt
        pos = {"x": rr * math.cos(math.radians(la)) * math.cos(math.radians(lon)),
               "y": rr * math.cos(math.radians(la)) * math.sin(math.radians(lon)),
               "z": rr * math.sin(math.radians(la))}
        frames.append({"position": pos, "rotation": ges_rotation(la, lon, 45.0, -30.0, 0.0),
                       "coordinate": {"latitude": la, "longitude": lon, "altitude": alt}, "fovVertical": 20})
    p = tmp_path / "g.json"
    p.write_text(json.dumps({"width": 1920, "height": 1080, "frameRate": 30, "numFrames": 3, "cameraFrames": frames}))
    s, info = read_ges(p, ground_msl_m=5.0)
    assert len(s) == 3 and [x.t_ms for x in s] == [0, 33, 67]
    assert s[0].alt_agl_m == 295.0 and s[0].alt_msl_m == 300.0
    assert round(s[1].gimbal_yaw_deg, 6) == 45.0 and round(s[1].gimbal_pitch_deg, 6) == -30.0
    assert 330 < s[1].velocity_enu_ms[1] < 340                     # 11.1 m per frame north at 30 fps
    assert info["camera"]["focal_mm"] == pytest.approx(57.42, abs=0.01)
