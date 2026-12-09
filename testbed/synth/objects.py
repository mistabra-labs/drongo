"""Tall static objects and moving objects for parallax / motion-detection tests.

place_objects() puts cranes, cars and birds where the flight's camera sees them:
it projects image points of a few frames to the ground and builds the objects
there, so they stay in view for a good part of the clip.

Truth for every object goes into the clip's truth file ("objects"): masts with
their foot position and height, movers with timed keyframes (t_s, E, N, z) in
the clip's local frame.
"""
from __future__ import annotations

import numpy as np

from drongo import CameraModel, FrameGeometry

from .scenario import Scenario
from .scene import Mast, Mover


def _ground_at(sc: Scenario, camera: CameraModel, w: int, h: int, t_frac: float, u: float, v: float):
    i = int(np.clip(t_frac, 0, 1) * (len(sc.poses) - 1))
    g = FrameGeometry.from_pose(sc.poses[i], camera, w, h, sc.frame)
    p = g.pixel_to_en([[u * w, v * h]])[0]
    return None if not np.all(np.isfinite(p)) else p


def place_objects(sc: Scenario, camera: CameraModel, w: int, h: int, rng: np.random.Generator,
                  scene=None, n_masts: int = 4, n_cars: int = 3, n_birds: int = 2) -> tuple[list, list]:
    """Masts are kept below 70 % of the lowest flight altitude. If `scene` has
    parked cars, moving cars are parked cars in view at 30 % of the clip that
    drive off along their heading (so along a road); they are removed from the
    parked set."""
    dur = sc.poses[-1].t_ms / 1000.0
    max_mast = 0.7 * min(p.alt_agl_m for p in sc.poses)
    masts, movers = [], []
    for k in range(n_masts):
        p = _ground_at(sc, camera, w, h, 0.25 + 0.5 * k / max(n_masts - 1, 1),
                       rng.uniform(0.2, 0.8), rng.uniform(0.55, 0.85))
        if p is None:
            continue
        a = rng.uniform(0, 2 * np.pi)
        masts.append(Mast(en=p, height_m=float(rng.uniform(0.4, 1.0) * max_mast),
                          jib_dir=np.array([np.cos(a), np.sin(a)]), jib_len_m=float(rng.uniform(30, 50)),
                          counter_len_m=12.0))
    starts = []                                              # (position, heading) of moving cars
    if scene is not None and len(getattr(scene, "car_en", [])):
        i = int(0.3 * (len(sc.poses) - 1))
        g = FrameGeometry.from_pose(sc.poses[i], camera, w, h, sc.frame)
        uv = g.en_to_pixel(scene.car_en)
        ok = np.where((uv[:, 0] > 0.15 * w) & (uv[:, 0] < 0.85 * w) & (uv[:, 1] > 0.5 * h) & (uv[:, 1] < 0.95 * h))[0]
        pick = rng.choice(ok, size=min(n_cars, len(ok)), replace=False) if len(ok) else []
        starts = [(scene.car_en[j].copy(), scene.car_dir[j] * rng.choice([-1.0, 1.0])) for j in pick]
        for k_ in ("car_en", "car_dir", "car_bgr", "car_len"):              # the parked cars start moving
            setattr(scene, k_, np.delete(getattr(scene, k_), list(pick), axis=0))
    while len(starts) < n_cars:
        p = _ground_at(sc, camera, w, h, rng.uniform(0.1, 0.5), rng.uniform(0.25, 0.75), rng.uniform(0.6, 0.9))
        if p is None:
            break
        a = rng.uniform(0, 2 * np.pi)
        starts.append((p, np.array([np.cos(a), np.sin(a)])))
    for p, d in starts:
        v = rng.uniform(3, 10)
        t_seen = 0.3 * dur                                   # where the car is at the reference frame
        keys = [[0.0, *(p - d * v * t_seen), 0.0], [dur, *(p + d * v * (dur - t_seen)), 0.0]]
        movers.append(Mover("car", np.array(keys), bgr=tuple(float(c) for c in rng.uniform(40, 220, 3)),
                            size_m=4.4))
    for k in range(n_birds):
        p = _ground_at(sc, camera, w, h, rng.uniform(0.1, 0.4), rng.uniform(0.3, 0.7), rng.uniform(0.5, 0.8))
        if p is None:
            continue
        z, t, pos, keys = float(rng.uniform(15, 40)), 0.0, p.copy(), []
        while t < dur:                                       # fly 2-3 s, hover 1.5-2.5 s, repeat
            keys.append([t, *pos, z])
            a, v, fly = rng.uniform(0, 2 * np.pi), rng.uniform(3, 6), rng.uniform(2, 3)
            pos = pos + v * fly * np.array([np.cos(a), np.sin(a)])
            t += fly
            keys.append([t, *pos, z])
            t += rng.uniform(1.5, 2.5)
        keys.append([t, *pos, z])
        movers.append(Mover("bird", np.array(keys), bgr=(35.0, 35.0, 40.0), size_m=0.6))
    return masts, movers


def objects_truth(masts: list, movers: list) -> dict:
    return {"masts": [{"en": np.asarray(m.en).round(3).tolist(), "height_m": round(m.height_m, 2),
                       "jib_len_m": m.jib_len_m} for m in masts],
            "movers": [m.truth() for m in movers]}
