"""Fixed points seen from a moving camera: is there one point, at some height,
that explains every observation?

A pixel defines a ray. Followed to the horizontal plane at height h, the ray
from observation i ends at

    W_i(h) = a_i + h * s_i,    s_i = d_xy / d_z,    a_i = C_xy - C_z * s_i

(C = camera centre, d = ray direction, both in the local ENU frame; z is
height above the takeoff point, like h). If all observations look at one
fixed point at height h, every W_i(h) is the same point. As the camera moves,
a point above or below the ground appears to move on the ground plane
(parallax); a moving object cannot be explained by any single h unless its
motion happens to mimic parallax.

The spread of the W_i(h) is a quadratic in h, so the best height has a closed
form, and this needs no ground model: ground relief is just a fixed point at
a non-zero height.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import NormalDist
from typing import Optional, Sequence

import numpy as np

from .geometry import FrameGeometry
from .types import ArrayN2, as_n2

__all__ = ["FixedPointFit", "chi2_red_quantile", "fit_fixed_point", "rays_from"]


@dataclass(frozen=True)
class FixedPointFit:
    en: np.ndarray            # (2,) horizontal position of the fitted point, metres
    h_m: float                # fitted height above the takeoff point
    rms_m: float              # weighted RMS distance of the W_i(h_m) from `en`
    chi2_red: Optional[float]  # sum of squared normalised residuals / dof (needs sigma_m)
    dof: int                  # 2 n - 3
    n: int                    # observations used
    h_bounded: bool           # h_m sits at a limit of the allowed range
    parallax_m_per_m: float   # RMS apparent motion per metre of height (0: height unobservable)
    a_en: np.ndarray          # (n, 2): W_i(h) = a_en + h * s_en
    s_en: np.ndarray          # (n, 2)

    def points_en(self, h_m: Optional[float] = None) -> np.ndarray:
        """Where each observation's ray crosses height h_m (default: the fitted height)."""
        h = self.h_m if h_m is None else h_m
        return self.a_en + h * self.s_en


def rays_from(geometries: Sequence[FrameGeometry], uv: ArrayN2) -> tuple[np.ndarray, np.ndarray]:
    """Camera centres (N, 3) and unit ray directions (N, 3), one pixel per geometry."""
    uv = as_n2(uv)
    if len(geometries) != len(uv):
        raise ValueError("one pixel per geometry")
    C = np.array([g.camera_enu_m for g in geometries])
    d = np.vstack([g.rays_world(p[None]) for g, p in zip(geometries, uv)])
    return C, d


def fit_fixed_point(origins: np.ndarray, directions: np.ndarray, sigma_m=None, *,
                    h_range: tuple[float, float] = (-np.inf, np.inf), clearance_m: float = 0.0,
                    min_slope_deg: float = 1.0) -> Optional[FixedPointFit]:
    """Best fixed point for a set of rays.

    origins, directions : (N, 3) camera centres and ray directions, ENU.
    sigma_m : expected random error of each W_i, metres (scalar or (N,)); with
        it the fit is weighted and chi2_red is returned. Compute it at the
        height of interest, e.g. from FrameGeometry.en_covariance.
    h_range : allowed heights. clearance_m keeps h this far from the camera
        height: at h = camera height every ray passes through the camera, a
        degenerate "fixed point" that explains anything.
    min_slope_deg : rays closer to horizontal than this are dropped (their
        crossing with a height plane is too far away to be useful).

    Decide with chi2_red, not rms_m: towards the camera height all rays
    converge, so rms_m of any track shrinks there, and with a camera that does
    not move a mover's best height is pushed to that limit. Pixel noise in
    metres shrinks the same way, so chi2_red, with sigma_m computed at the
    fitted height, is not fooled. Restrict h_range to the heights that can
    occur (terrain and structures) to keep this margin wide.

    Returns None if fewer than 3 rays remain, if rays point both up and down,
    or if no allowed height lies on the side of the camera the rays point to.
    """
    C = np.asarray(origins, float).reshape(-1, 3)
    d = np.asarray(directions, float).reshape(-1, 3)
    d = d / np.linalg.norm(d, axis=1, keepdims=True)
    sig = None if sigma_m is None else np.broadcast_to(np.asarray(sigma_m, float), (len(C),))
    keep = np.abs(d[:, 2]) >= np.sin(np.radians(min_slope_deg))
    if sig is not None:
        keep &= np.isfinite(sig) & (sig > 0)
    C, d = C[keep], d[keep]
    sig = None if sig is None else sig[keep]
    n = len(C)
    if n < 3:
        return None
    down = d[:, 2] < 0
    if down.any() and (~down).any():
        return None
    lo, hi = h_range
    if down.all():
        hi = min(hi, float(C[:, 2].min()) - clearance_m)
    else:
        lo = max(lo, float(C[:, 2].max()) + clearance_m)
    if lo > hi:
        return None

    s = d[:, :2] / d[:, 2:3]
    a = C[:, :2] - C[:, 2:3] * s
    w = np.ones(n) if sig is None else 1.0 / sig ** 2
    W = w.sum()
    a_c = a - (w[:, None] * a).sum(0) / W
    s_c = s - (w[:, None] * s).sum(0) / W
    A = float((w * (a_c ** 2).sum(1)).sum())
    B = float((w * (a_c * s_c).sum(1)).sum())
    Cq = float((w * (s_c ** 2).sum(1)).sum())
    if Cq > 1e-12 * max(A, 1.0):
        h_free = -B / Cq
    else:                                     # no parallax: height cannot be observed
        h_free = 0.0
    h = float(np.clip(h_free, lo, hi))
    S = max(A + 2 * B * h + Cq * h * h, 0.0)
    W_h = a + h * s
    en = (w[:, None] * W_h).sum(0) / W
    dof = 2 * n - 3
    return FixedPointFit(
        en=en, h_m=h, rms_m=float(np.sqrt(S / W)),
        chi2_red=None if sig is None else S / dof, dof=dof, n=n,
        h_bounded=bool(h != h_free), parallax_m_per_m=float(np.sqrt(Cq / W)),
        a_en=a, s_en=s)


def chi2_red_quantile(p: float, dof: int) -> float:
    """Quantile of the reduced chi-square distribution (chi2 / dof), e.g. the
    threshold that a fixed point with correct sigma_m exceeds with probability
    1 - p. Wilson-Hilferty approximation, within 1 % for dof >= 3."""
    if dof < 1:
        raise ValueError("dof must be >= 1")
    z = NormalDist().inv_cdf(p)
    k = 2.0 / (9.0 * dof)
    return max(0.0, (1 - k + z * np.sqrt(k)) ** 3)
