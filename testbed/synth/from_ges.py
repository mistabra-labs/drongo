"""DJI telemetry for a Google Earth Studio render, from its 3D tracking export.

Google Earth Studio (File > Export > 3D tracking data, JSON) writes one camera
record per frame: ECEF position (on a sphere of radius 6 371 010 m), the same
position as latitude / longitude / altitude, the camera rotation and the
vertical field of view. This module turns that into what drongo reads:

* a DJI SRT sidecar (position, height above ground, camera yaw / pitch / roll),
* optionally a copy of the rendered MP4 with the telemetry embedded,
* a camera json (35 mm-equivalent focal length from the field of view).

Camera rotation: the "rotation" x, y, z are intrinsic X-Y-Z Euler angles in
degrees, in the ECEF frame; the camera axes are OpenCV's: +X right and +Y
down in the picture, +Z forward. (Checked on a GES export: roll comes out exactly 0, as GES
cameras are level, and the ground point the camera looks at stays fixed while
the camera flies around it, as a GES camera target does.)

Altitude: GES altitude is above sea level on its sphere; height above the
ground below is altitude minus the ground height (--ground-msl, default 0 m).

    python -m testbed.synth.from_ges --json Marine_park.json --video Marine_park.mp4 --out demo_clips/ges
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
from pathlib import Path
from typing import Optional

import numpy as np

from drongo import PoseSample, TelemetrySourceKind, write_dji_srt

SPHERE_R_M = 6_371_010.0          # Google Earth Studio's earth radius


def _rot_xyz(ax: float, ay: float, az: float) -> np.ndarray:
    """Intrinsic X-Y-Z rotation (R = Rx @ Ry @ Rz), angles in degrees."""
    x, y, z = np.radians([ax, ay, az])
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rx @ Ry @ Rz


def _enu_basis(lat_deg: float, lon_deg: float):
    la, lo = math.radians(lat_deg), math.radians(lon_deg)
    e = np.array([-math.sin(lo), math.cos(lo), 0.0])
    n = np.array([-math.sin(la) * math.cos(lo), -math.sin(la) * math.sin(lo), math.cos(la)])
    u = np.array([math.cos(la) * math.cos(lo), math.cos(la) * math.sin(lo), math.sin(la)])
    return e, n, u


def camera_angles(rotation: dict, lat_deg: float, lon_deg: float) -> tuple[float, float, float]:
    """(yaw, pitch, roll) in degrees, drongo convention: yaw clockwise from
    north, pitch negative below the horizon, positive roll = horizon rises to
    the right."""
    M = _rot_xyz(rotation["x"], rotation["y"], rotation["z"])
    right, down, fwd = M[:, 0], M[:, 1], M[:, 2]      # camera axes as in OpenCV: x right, y down, z forward
    up = -down
    e, n, u = _enu_basis(lat_deg, lon_deg)
    pitch = math.degrees(math.asin(max(-1.0, min(1.0, float(fwd @ u)))))
    yaw = math.degrees(math.atan2(float(fwd @ e), float(fwd @ n))) % 360.0
    roll = math.degrees(math.atan2(-float(right @ u), float(up @ u)))   # right side down -> positive
    return yaw, pitch, roll


def read_ges(path: Path, ground_msl_m: float = 0.0) -> tuple[list[PoseSample], dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    W, H, fps = int(d["width"]), int(d["height"]), float(d["frameRate"])
    frames = d["cameraFrames"][: int(d.get("numFrames", len(d["cameraFrames"])))]
    if not frames or "coordinate" not in frames[0] or "rotation" not in frames[0]:
        raise SystemExit(f"{path}: no per-frame camera coordinates; export the 3D tracking data as JSON "
                         "with the Global coordinate system")
    samples = []
    for i, f in enumerate(frames):
        c = f["coordinate"]
        yaw, pitch, roll = camera_angles(f["rotation"], c["latitude"], c["longitude"])
        samples.append(PoseSample(int(round(i * 1000.0 / fps)), c["latitude"], c["longitude"],
                                  c["altitude"] - ground_msl_m, yaw, pitch, roll, alt_msl_m=c["altitude"],
                                  body_yaw_deg=yaw, source=TelemetrySourceKind.MANUAL))
    # velocity from positions, for the plots and the speed readout
    lat0 = math.radians(samples[0].lat_deg)
    E = np.array([math.radians(s.lon_deg) * math.cos(lat0) * SPHERE_R_M for s in samples])
    N = np.array([math.radians(s.lat_deg) * SPHERE_R_M for s in samples])
    U = np.array([s.alt_msl_m for s in samples])
    if len(samples) > 1:
        v = np.column_stack([np.gradient(E), np.gradient(N), np.gradient(U)]) * fps
        samples = [s.with_(velocity_enu_ms=tuple(float(x) for x in v[i])) for i, s in enumerate(samples)]
    fovs = {round(float(f.get("fovVertical", 0)), 6) for f in frames}
    fov_v = float(frames[0]["fovVertical"])
    f_px = (H / 2.0) / math.tan(math.radians(fov_v) / 2.0)
    camera = {"sensor_w_mm": 36.0, "focal_mm": round(f_px / W * 36.0, 3),
              "note": f"Google Earth Studio camera: vertical FOV {fov_v:g} deg on {W}x{H}"
                      + ("" if len(fovs) == 1 else " (FOV changes during the clip; first frame used)")
                      + f"; height above ground = GES altitude - {ground_msl_m:g} m"}
    return samples, {"fps": fps, "size": (W, H), "camera": camera, "fov_changes": len(fovs) > 1}


def convert(json_path: Path, out: Path, video: Optional[Path] = None, name: Optional[str] = None,
            ground_msl_m: float = 0.0) -> dict:
    samples, info = read_ges(json_path, ground_msl_m)
    name = name or (video.stem if video else Path(json_path).stem)
    out.mkdir(parents=True, exist_ok=True)
    frame_ms = int(round(1000.0 / info["fps"]))
    files = {}
    srt_dir = out / "srt"
    srt_dir.mkdir(exist_ok=True)
    srt = srt_dir / f"{name}.SRT"
    srt.write_text(write_dji_srt(samples, frame_ms), encoding="utf-8")
    files["srt"] = srt
    if video:
        v = srt_dir / f"{name}.mp4"
        if Path(video).resolve() != v.resolve():
            shutil.copyfile(video, v)
        from testbed.synth.mp4meta import embed_telemetry
        (out / "embedded").mkdir(exist_ok=True)
        files["embedded"] = embed_telemetry(Path(video), samples, out / "embedded" / f"{name}.mp4")
    cam = out / f"{name}.camera.json"
    cam.write_text(json.dumps(info["camera"], indent=1), encoding="utf-8")
    files["camera"] = cam
    return {"files": files, "samples": len(samples), **info}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", type=Path, required=True, help="Google Earth Studio 3D tracking export (.json)")
    ap.add_argument("--video", type=Path, help="the rendered video; adds a copy with embedded telemetry")
    ap.add_argument("--out", type=Path, default=Path("demo_clips/ges"))
    ap.add_argument("--name", help="output base name (default: video or json file name)")
    ap.add_argument("--ground-msl", type=float, default=0.0,
                    help="ground height above sea level in m (height above ground = GES altitude - this)")
    a = ap.parse_args(argv)
    r = convert(a.json, a.out, a.video, a.name, a.ground_msl)
    s = r["camera"]
    print(f"{r['samples']} frames at {r['fps']:g} fps; camera {s['focal_mm']} mm-equivalent "
          f"(sensor {s['sensor_w_mm']} mm)")
    for k, p in r["files"].items():
        print(f"  {k}: {p}")


if __name__ == "__main__":
    main()
