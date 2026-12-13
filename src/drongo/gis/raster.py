"""Georeferenced rasters: rectify a frame onto a CRS grid and write GeoTIFF / COG.

A frame is rectified straight onto the pixel grid of the target CRS (UTM,
ITM, ...), not onto the local east/north frame and then relabelled: the two
grids differ by the meridian convergence (about 1 degree in Israel for UTM
zone 36) and a small scale factor, which over a 200 m frame would be metres.
Over the size of a frame the map from output pixel to local east/north is
affine to about a millimetre (300 m frame; the error grows with the square of
the size), so one homography per frame does the whole warp; the fit residual
is measured, stored in the file, and a warning is raised above a quarter pixel.

Needs ``pip install "drongo-geo[gis,cv]"`` (pyproj, rasterio, OpenCV).
"""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

import numpy as np

from ..geometry import FrameGeometry
from ..types import ArrayN2, as_n2
from ._deps import need
from .crs import Projector, resolve_crs

PathLike = Union[str, Path]


@dataclass(frozen=True)
class RasterGrid:
    """A north-up pixel grid in a CRS.

    (x0, y0) is the outer top-left corner of the top-left pixel; pixel (col, row)
    covers x0 + col*xres .. x0 + (col+1)*xres and y0 - row*yres .. y0 - (row+1)*yres.
    Resolutions are in CRS units: metres for UTM / ITM, degrees for WGS84.
    """
    crs: str
    x0: float
    y0: float
    xres: float
    yres: float
    width: int
    height: int

    @property
    def transform(self) -> tuple[float, float, float, float, float, float]:
        """GDAL geotransform (x0, xres, 0, y0, 0, -yres)."""
        return (self.x0, self.xres, 0.0, self.y0, 0.0, -self.yres)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """(xmin, ymin, xmax, ymax)."""
        return (self.x0, self.y0 - self.height * self.yres, self.x0 + self.width * self.xres, self.y0)

    @property
    def M_xy_from_pixel(self) -> np.ndarray:
        """3x3 matrix: pixel (col, row, 1), centre of pixel at integer values -> (x, y, 1)."""
        return np.array([[self.xres, 0.0, self.x0 + self.xres / 2],
                         [0.0, -self.yres, self.y0 - self.yres / 2],
                         [0.0, 0.0, 1.0]])

    def pixel_to_xy(self, cr: ArrayN2) -> ArrayN2:
        """Pixel centres (col, row) -> CRS (x, y)."""
        p = as_n2(cr)
        return np.column_stack([self.x0 + (p[:, 0] + 0.5) * self.xres, self.y0 - (p[:, 1] + 0.5) * self.yres])

    def xy_to_pixel(self, xy: ArrayN2) -> ArrayN2:
        """CRS (x, y) -> fractional pixel (col, row), integer values at pixel centres."""
        p = as_n2(xy)
        return np.column_stack([(p[:, 0] - self.x0) / self.xres - 0.5, (self.y0 - p[:, 1]) / self.yres - 0.5])

    @classmethod
    def covering(cls, xy: ArrayN2, crs: str, xres: float, yres: Optional[float] = None,
                 margin: float = 0.0) -> "RasterGrid":
        """Smallest grid aligned to multiples of the resolution that covers the points."""
        yres = xres if yres is None else yres
        p = as_n2(xy)
        p = p[np.all(np.isfinite(p), axis=1)]
        if not len(p):
            raise ValueError("no finite points to cover")
        xmin, ymin = p.min(axis=0) - margin
        xmax, ymax = p.max(axis=0) + margin
        x0 = math.floor(xmin / xres) * xres
        y0 = math.ceil(ymax / yres) * yres
        w = max(1, int(math.ceil((xmax - x0) / xres - 1e-9)))
        h = max(1, int(math.ceil((y0 - ymin) / yres - 1e-9)))
        return cls(crs, x0, y0, xres, yres, w, h)


def _with_range(geom: FrameGeometry, max_range_m: Optional[float]) -> FrameGeometry:
    if max_range_m is None or max_range_m == geom.max_range_m:
        return geom
    return FrameGeometry(geom.pose, geom.intrinsics, geom.frame, geom.ground,
                         R_world_from_cam=geom.R_world_from_cam, camera_enu_m=geom.camera_enu_m,
                         min_depression_deg=geom.min_depression_deg, max_range_m=max_range_m)


def default_gsd_m(geom: FrameGeometry) -> float:
    """Ground sampling distance for an export: the frame's GSD in the middle of
    its visible ground, rounded down to 2 significant digits (the near part of
    an oblique frame is then slightly undersampled, the far part oversampled)."""
    w, h = geom.img_size
    clip = geom.clip_row_px()
    if clip is None:
        raise ValueError("the frame sees no ground")
    v = (clip + h) / 2
    g = float(geom.gsd_m_per_px([[w / 2, v]])[0])
    if not np.isfinite(g) or g <= 0:
        raise ValueError("cannot compute the ground resolution of this frame")
    e = math.floor(math.log10(g)) - 1
    return math.floor(g / 10 ** e) * 10 ** e


def grid_for_frame(geom: FrameGeometry, crs: Optional[str] = "utm", gsd_m: Optional[float] = None, *,
                   h_m: float = 0.0, max_range_m: Optional[float] = None,
                   max_pixels: float = 50e6) -> RasterGrid:
    """Grid covering the frame's visible ground (its footprint) in ``crs``.

    gsd_m: output pixel size in metres (default ``default_gsd_m``). For a
    geographic CRS it is converted to degrees at the frame's latitude.
    max_range_m: cut the footprint at this ground range (oblique frames reach
    the horizon otherwise). Raises ValueError if the frame sees no ground or the
    grid would exceed ``max_pixels``."""
    g = _with_range(geom, max_range_m)
    clip = g.clip_row_px()
    corners_ll = None
    if clip is not None:
        w, h = g.img_size
        en = g.pixel_to_en(np.array([[0, clip], [w, clip], [w, h], [0, h]], float), h_m)
        if np.all(np.isfinite(en)):
            corners_ll = g.frame.to_wgs84(en)
    if corners_ll is None:
        raise ValueError("the frame sees no ground" + ("" if max_range_m is None else f" within {max_range_m} m"))
    lat, lon = g.pose.lat_deg, g.pose.lon_deg
    crs = resolve_crs(crs, lat, lon)
    proj = Projector(crs)
    gsd = default_gsd_m(g) if gsd_m is None else float(gsd_m)
    if proj.is_geographic:
        m_lat, m_lon = g.frame.m_per_deg
        xres, yres = gsd / m_lon, gsd / m_lat
    else:
        xres = yres = gsd
    grid = RasterGrid.covering(proj.from_lat_lon(corners_ll), crs, xres, yres)
    if grid.width * grid.height > max_pixels:
        raise ValueError(f"the export would be {grid.width} x {grid.height} px; set max_range_m, "
                         f"a larger gsd_m, or max_pixels")
    return grid


def _enu_from_pixel(geom: FrameGeometry, grid: RasterGrid, n: int = 7) -> tuple[np.ndarray, float]:
    """Affine 3x3 map output pixel (col, row, 1) -> local (E, N, 1), least squares
    on an n x n lattice, and its largest residual in metres."""
    proj = Projector(grid.crs)
    cols = np.linspace(-0.5, grid.width - 0.5, n)
    rows = np.linspace(-0.5, grid.height - 0.5, n)
    cr = np.array([(c, r) for r in rows for c in cols])
    en = geom.frame.to_enu(proj.to_lat_lon(grid.pixel_to_xy(cr)))
    A = np.column_stack([cr, np.ones(len(cr))])
    coef, *_ = np.linalg.lstsq(A, en, rcond=None)              # (3, 2)
    resid = float(np.max(np.linalg.norm(A @ coef - en, axis=1)))
    M = np.vstack([coef.T, [0.0, 0.0, 1.0]])
    return M, resid


@dataclass(frozen=True)
class Rectified:
    image: np.ndarray            # H x W (x C), same dtype as the input
    mask: np.ndarray             # H x W bool, True where the pixel saw the ground
    grid: RasterGrid
    h_m: float
    affine_residual_m: float     # error of the one-homography warp (see module doc)


def rectify_to_grid(image: np.ndarray, geom: FrameGeometry, grid: RasterGrid, *, h_m: float = 0.0,
                    interpolation: Optional[int] = None) -> Rectified:
    """Warp a frame onto ``grid``: each output pixel shows the ground point
    (at height h_m above the ground model) at its centre. Pixels outside the
    frame, above the visible-ground row (``clip_row_px``) or behind the camera
    are masked out and set to 0."""
    cv2 = need("cv2", "cv")
    if image.shape[0] != geom.img_size[1] or image.shape[1] != geom.img_size[0]:
        raise ValueError(f"image is {image.shape[1]} x {image.shape[0]}, the geometry is for "
                         f"{geom.img_size[0]} x {geom.img_size[1]}")
    intr = geom.intrinsics
    interp = cv2.INTER_LINEAR if interpolation is None else interpolation
    valid_raw = np.full(image.shape[:2], 255, np.uint8)       # pixels that see the ground, raw image
    clip = geom.clip_row_px()
    if clip is None:
        valid_raw[:] = 0
    else:
        valid_raw[: int(math.ceil(clip))] = 0
    src, valid_src = image, valid_raw
    if intr.dist_coeffs and any(intr.dist_coeffs):             # homographies work on undistorted pixels
        m1, m2 = cv2.initUndistortRectifyMap(intr.K, np.array(intr.dist_coeffs, float), None, intr.K,
                                             (image.shape[1], image.shape[0]), cv2.CV_32FC1)
        src = cv2.remap(image, m1, m2, interp, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        valid_src = cv2.remap(valid_raw, m1, m2, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    A, resid = _enu_from_pixel(geom, grid)
    if Projector(grid.crs).is_geographic:
        m_lat, m_lon = geom.frame.m_per_deg
        res_m = min(grid.xres * m_lon, grid.yres * m_lat)
    else:
        res_m = min(grid.xres, grid.yres)
    if resid > 0.25 * res_m:
        warnings.warn(f"area too large for a single warp: up to {resid:.3f} m error; export a smaller area",
                      stacklevel=2)
    M = geom.H_img_from_ground(h_m) @ A                     # output pixel -> image pixel
    # H_img_from_ground is scaled to H[2,2] = 1, which can flip its sign; make the homogeneous
    # w positive for a ground point the camera certainly sees (bottom centre of the frame)
    w_img, h_img = geom.img_size
    en_ref = geom.pixel_to_en([[w_img / 2, h_img - 1]], h_m)
    if np.all(np.isfinite(en_ref)):
        p_ref = np.linalg.solve(A, np.array([en_ref[0, 0], en_ref[0, 1], 1.0]))
        if M[2] @ p_ref < 0:
            M = -M
    size = (grid.width, grid.height)
    out = cv2.warpPerspective(src, M, size, flags=interp | cv2.WARP_INVERSE_MAP,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    # erode by one source pixel so that no output pixel blends with the black outside
    valid_src = cv2.erode(valid_src, np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    mask = cv2.warpPerspective(valid_src, M, size, flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
                               borderMode=cv2.BORDER_CONSTANT, borderValue=0) > 0
    c = np.arange(grid.width, dtype=np.float64)[None, :]
    r = np.arange(grid.height, dtype=np.float64)[:, None]
    in_front = (M[2, 0] * c + M[2, 1] * r + M[2, 2]) > 0      # homogeneous w of the image point
    mask &= in_front
    out[~mask] = 0
    return Rectified(out, mask, grid, h_m, resid)


def write_geotiff(path: PathLike, image: np.ndarray, grid: RasterGrid, *, mask: Optional[np.ndarray] = None,
                  bgr: bool = True, cog: bool = False, compress: str = "deflate",
                  tags: Optional[dict] = None) -> Path:
    """Write an image as a GeoTIFF (or Cloud-Optimized GeoTIFF with cog=True).

    image: H x W (one band) or H x W x C. bgr=True (OpenCV order) reverses a
    3- or 4-channel image to RGB(A). mask (H x W bool) becomes an alpha band,
    so QGIS / GDAL show the unseen area as transparent. tags are stored as
    GDAL metadata (``gdalinfo`` shows them)."""
    rasterio = need("rasterio")
    from rasterio.enums import ColorInterp
    from rasterio.transform import Affine

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.asarray(image)
    if img.shape[:2] != (grid.height, grid.width):
        raise ValueError(f"image is {img.shape[1]} x {img.shape[0]}, the grid {grid.width} x {grid.height}")
    bands = img[None] if img.ndim == 2 else np.moveaxis(img, 2, 0)
    if bgr and bands.shape[0] in (3, 4):
        bands = np.concatenate([bands[2::-1], bands[3:]])
    interp = ([ColorInterp.gray] if bands.shape[0] == 1 else
              [ColorInterp.red, ColorInterp.green, ColorInterp.blue] + [ColorInterp.undefined] * (bands.shape[0] - 3)
              if bands.shape[0] >= 3 else [ColorInterp.undefined] * bands.shape[0])
    if mask is not None:
        if mask.shape != (grid.height, grid.width):
            raise ValueError("mask shape does not match the grid")
        full = np.iinfo(bands.dtype).max if np.issubdtype(bands.dtype, np.integer) else 1.0
        alpha = np.where(mask, full, 0).astype(bands.dtype)[None]
        bands = np.concatenate([bands, alpha])
        interp = interp + [ColorInterp.alpha]
    profile = dict(driver="GTiff", width=grid.width, height=grid.height, count=bands.shape[0],
                   dtype=bands.dtype, crs=grid.crs, transform=Affine.from_gdal(*grid.transform),
                   compress=compress, tiled=True, blockxsize=256, blockysize=256)
    if bands.shape[0] >= 3 and bands.dtype == np.uint8:
        profile["photometric"] = "RGB"
    if mask is not None:
        profile["alpha"] = "YES"                        # last band is alpha (TIFF ExtraSamples)
    meta = {"TIFFTAG_SOFTWARE": f"drongo {_version()}"}
    for k, v in (tags or {}).items():
        meta[f"DRONGO_{str(k).upper()}"] = str(v)
    target = path.with_suffix(path.suffix + ".tmp.tif") if cog else path
    with rasterio.open(target, "w", **profile) as dst:
        dst.write(bands)
        dst.colorinterp = interp
        dst.update_tags(**meta)
    if cog:
        from rasterio.shutil import copy as rio_copy
        rio_copy(target, path, driver="COG", compress=compress.upper(), overview_resampling="average")
        target.unlink()
    return path


def _version() -> str:
    from .. import __version__
    return __version__


def frame_tags(geom: FrameGeometry, *, h_m: float = 0.0, estimate=None, extra: Optional[dict] = None) -> dict:
    """Metadata describing how a frame export was made (stored by export_frame_geotiff)."""
    p = geom.pose
    t = {"t_ms": p.t_ms, "camera_lat": f"{p.lat_deg:.8f}", "camera_lon": f"{p.lon_deg:.8f}",
         "camera_alt_agl_m": f"{p.alt_agl_m:.2f}", "gimbal_yaw_deg": f"{p.gimbal_yaw_deg:.2f}",
         "gimbal_pitch_deg": f"{p.gimbal_pitch_deg:.2f}", "gimbal_roll_deg": f"{p.gimbal_roll_deg:.2f}",
         "surface_height_m": f"{h_m:g}", "method": "direct georeferencing (telemetry)"}
    if estimate is not None:
        for k in ("pos_sigma_m", "yaw_sigma_deg", "pitch_sigma_deg"):
            v = getattr(estimate, k, None)
            if v is not None:
                t[k] = f"{v:g}"
        t["method"] = f"direct georeferencing ({getattr(estimate, 'method', 'telemetry')})"
    t.update(extra or {})
    return t


def export_frame_geotiff(path: PathLike, image: np.ndarray, geom: FrameGeometry, *,
                         crs: Optional[str] = "utm", gsd_m: Optional[float] = None, h_m: float = 0.0,
                         max_range_m: Optional[float] = None, cog: bool = False, bgr: bool = True,
                         estimate=None, tags: Optional[dict] = None, max_pixels: float = 50e6) -> Rectified:
    """Rectify a frame onto ``crs`` and write it as a GeoTIFF, in one call.

    crs: 'utm' (zone from the camera position, default), 'itm', 'wgs84' or any
    EPSG code / pyproj string. gsd_m: output pixel size (default: the frame's
    GSD mid-ground, see ``default_gsd_m``). max_range_m: cut oblique frames at
    this ground range. estimate: a PoseEstimate whose uncertainties are stored
    in the file. Returns the Rectified result (image, mask, grid)."""
    grid = grid_for_frame(geom, crs, gsd_m, h_m=h_m, max_range_m=max_range_m, max_pixels=max_pixels)
    g = _with_range(geom, max_range_m)
    r = rectify_to_grid(image, g, grid, h_m=h_m)
    t = frame_tags(g, h_m=h_m, estimate=estimate,
                   extra={"crs_operation": Projector(grid.crs).operation_at(g.pose.lat_deg, g.pose.lon_deg),
                          "warp_residual_m": f"{r.affine_residual_m:.2e}", **(tags or {})})
    write_geotiff(path, r.image, grid, mask=r.mask, bgr=bgr, cog=cog, tags=t)
    return r
