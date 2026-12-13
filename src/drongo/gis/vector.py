"""GeoParquet tables: frame footprints, camera track, detections.

GeoParquet (https://geoparquet.org, version 1.1) is Parquet with a WKB
geometry column and a small "geo" metadata block naming the CRS. geopandas,
DuckDB spatial, QGIS (with GDAL 3.8+), BigQuery and Apache Sedona read
it directly. Needs ``pip install "drongo-geo[gis]"`` (pyarrow, shapely,
pyproj).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Optional, Sequence, Union

import numpy as np

from ..provider import PoseProvider
from ..types import ArrayN2, as_n2
from ._deps import need
from .crs import Projector, resolve_crs

PathLike = Union[str, Path]
GEOPARQUET_VERSION = "1.1.0"


def write_geoparquet(path: PathLike, geometries: Sequence, columns: Optional[dict] = None, *,
                     crs: str = "EPSG:4326", compression: str = "zstd") -> Path:
    """Write shapely geometries (None allowed) and attribute columns as GeoParquet.

    geometries: coordinates in ``crs``, x/y order (lon/lat for WGS84).
    columns: name -> sequence, one value per geometry."""
    pa = need("pyarrow")
    pq = need("pyarrow.parquet")
    shapely = need("shapely")
    columns = dict(columns or {})
    n = len(geometries)
    for k, v in columns.items():
        if len(v) != n:
            raise ValueError(f"column {k!r} has {len(v)} values, there are {n} geometries")
    if "geometry" in columns:
        raise ValueError("'geometry' is reserved for the geometry column")
    wkb = [None if g is None else shapely.to_wkb(g) for g in geometries]
    present = [g for g in geometries if g is not None]
    types = sorted({g.geom_type for g in present})
    if present:
        b = np.array([g.bounds for g in present], float)
        bbox = [float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max())]
    else:
        bbox = None
    geo_col = {"encoding": "WKB", "geometry_types": types}
    proj = Projector(crs)
    if not (proj.epsg == 4326):                       # omitted crs = OGC:CRS84 (lon/lat), per the spec
        geo_col["crs"] = proj.projjson()
    if bbox is not None:
        geo_col["bbox"] = bbox
    geo = {"version": GEOPARQUET_VERSION, "primary_column": "geometry", "columns": {"geometry": geo_col}}
    arrays = {k: pa.array(list(v)) for k, v in columns.items()}
    arrays["geometry"] = pa.array(wkb, type=pa.binary())
    table = pa.table(arrays)
    from .. import __version__
    table = table.replace_schema_metadata({b"geo": json.dumps(geo).encode(),
                                           b"drongo": json.dumps({"version": __version__}).encode()})
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, path, compression=compression)
    return path


def read_geoparquet(path: PathLike) -> tuple[list, dict, dict]:
    """Read a GeoParquet file written by drongo (or any 1.x WKB file):
    (geometries as shapely objects, columns as lists, the "geo" metadata)."""
    pq = need("pyarrow.parquet")
    shapely = need("shapely")
    t = pq.read_table(path)
    geo = json.loads(t.schema.metadata[b"geo"])
    gcol = geo["primary_column"]
    geoms = [None if b is None else shapely.from_wkb(b) for b in t.column(gcol).to_pylist()]
    cols = {name: t.column(name).to_pylist() for name in t.column_names if name != gcol}
    return geoms, cols, geo


def points_to_geoparquet(path: PathLike, lat_lon: ArrayN2, columns: Optional[dict] = None, *,
                         crs: Optional[str] = "utm") -> Path:
    """Points (e.g. detections from ``pixel_to_lat_lon``) as GeoParquet.

    Rows with NaN coordinates (rays that missed the ground) get a null geometry.
    crs: 'utm' (zone from the first finite point), 'itm', 'wgs84', any EPSG code."""
    shapely = need("shapely")
    ll = as_n2(lat_lon)
    ok = np.all(np.isfinite(ll), axis=1)
    if not ok.any():
        raise ValueError("no finite points")
    lat0, lon0 = ll[ok][0]
    crs = resolve_crs(crs, lat0, lon0)
    xy = np.full_like(ll, np.nan)
    xy[ok] = Projector(crs).from_lat_lon(ll[ok])
    geoms = [shapely.Point(x, y) if good else None for (x, y), good in zip(xy, ok)]
    cols = {"lat": ll[:, 0].tolist(), "lon": ll[:, 1].tolist(), **(columns or {})}
    return write_geoparquet(path, geoms, cols, crs=crs)


_FRAME_COLUMNS = ("t_ms", "lat", "lon", "alt_agl_m", "gimbal_yaw_deg", "gimbal_pitch_deg", "gimbal_roll_deg",
                  "camera_x", "camera_y", "gsd_centre_m", "footprint_area_m2", "clip_row_px",
                  "pos_sigma_m", "yaw_sigma_deg", "pitch_sigma_deg", "method")


def frames_table(provider: PoseProvider, times_ms: Iterable[float], img_w_px: int, img_h_px: int, *,
                 crs: Optional[str] = "utm", geometry: str = "footprint") -> tuple[list, dict, str]:
    """One row per frame time: pose, camera position in ``crs``, ground
    resolution, footprint area, uncertainties, and a geometry: the frame's
    ground footprint (polygon; null when the frame sees no ground) or, with
    geometry='camera', the camera position (point).

    Returns (geometries, columns, crs) for ``write_geoparquet``. Times with no
    telemetry are skipped."""
    shapely = need("shapely")
    if geometry not in ("footprint", "camera"):
        raise ValueError("geometry must be 'footprint' or 'camera'")
    proj = None
    geoms: list = []
    cols: dict[str, list] = {k: [] for k in _FRAME_COLUMNS}
    for t in times_ms:
        est = provider.estimate(t)
        if est is None:
            continue
        g = provider.geometry(t, img_w_px, img_h_px)
        p = est.pose
        if proj is None:
            crs = resolve_crs(crs, p.lat_deg, p.lon_deg)
            proj = Projector(crs)
        cam = proj.from_lat_lon([[p.lat_deg, p.lon_deg]])[0]
        fp = g.footprint()
        clip = g.clip_row_px()
        gsd = float(g.gsd_m_per_px()[0])
        row = dict(t_ms=float(t), lat=p.lat_deg, lon=p.lon_deg, alt_agl_m=p.alt_agl_m,
                   gimbal_yaw_deg=p.gimbal_yaw_deg, gimbal_pitch_deg=p.gimbal_pitch_deg,
                   gimbal_roll_deg=p.gimbal_roll_deg, camera_x=float(cam[0]), camera_y=float(cam[1]),
                   gsd_centre_m=gsd if np.isfinite(gsd) else None,
                   footprint_area_m2=None if fp is None else fp.area_m2,
                   clip_row_px=None if clip is None else float(clip),
                   pos_sigma_m=est.pos_sigma_m, yaw_sigma_deg=est.yaw_sigma_deg,
                   pitch_sigma_deg=est.pitch_sigma_deg, method=est.method)
        for k in _FRAME_COLUMNS:
            cols[k].append(row[k])
        if geometry == "camera":
            geoms.append(shapely.Point(*cam))
        elif fp is None:
            geoms.append(None)
        else:
            ring = proj.from_lat_lon(fp.corners_lat_lon)
            geoms.append(shapely.Polygon(ring))
    if proj is None:
        raise ValueError("no telemetry at any of the given times")
    return geoms, cols, crs


def frames_to_geoparquet(path: PathLike, provider: PoseProvider, times_ms: Iterable[float],
                         img_w_px: int, img_h_px: int, *, crs: Optional[str] = "utm",
                         geometry: str = "footprint") -> Path:
    """``frames_table`` written to a GeoParquet file."""
    geoms, cols, crs = frames_table(provider, times_ms, img_w_px, img_h_px, crs=crs, geometry=geometry)
    return write_geoparquet(path, geoms, cols, crs=crs)
