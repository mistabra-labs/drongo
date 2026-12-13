"""Coordinate reference systems: UTM, ITM and any EPSG code, via pyproj.

drongo's core works in WGS84 latitude / longitude and a local east/north/up
frame. GIS work is done in projected, metric systems; this module converts
between them. ``utm_crs_for`` is pure Python; everything else needs pyproj
(``pip install "drongo-geo[gis]"``).

Coordinates in a CRS are always (x, y): easting / northing for projected
systems, longitude / latitude for geographic ones, whatever axis order the
CRS definition declares (pyproj ``always_xy``).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional

import numpy as np

from ..types import ArrayN2, as_n2
from ._deps import need

WGS84 = "EPSG:4326"
ITM = "EPSG:2039"            # Israeli Transverse Mercator (Israel 1993 / Israeli TM Grid)

_ALIASES = {"wgs84": WGS84, "itm": ITM, "israel": ITM}


def utm_zone(lat_deg: float, lon_deg: float) -> tuple[int, bool]:
    """(zone number 1..60, northern hemisphere?) including the Norway and
    Svalbard exceptions."""
    if not -80.0 <= lat_deg <= 84.0:
        raise ValueError(f"UTM is defined for latitudes -80..84, got {lat_deg}")
    lon = (lon_deg + 180.0) % 360.0 - 180.0
    zone = int((lon + 180.0) // 6.0) + 1
    zone = min(zone, 60)
    if 56.0 <= lat_deg < 64.0 and 3.0 <= lon < 12.0:
        zone = 32
    if 72.0 <= lat_deg <= 84.0 and lon >= 0.0:
        if lon < 9.0:
            zone = 31
        elif lon < 21.0:
            zone = 33
        elif lon < 33.0:
            zone = 35
        elif lon < 42.0:
            zone = 37
    return zone, lat_deg >= 0.0


def utm_crs_for(lat_deg: float, lon_deg: float) -> str:
    """EPSG code of the WGS84 UTM zone containing the point, e.g. 'EPSG:32636'."""
    zone, north = utm_zone(lat_deg, lon_deg)
    return f"EPSG:{(32600 if north else 32700) + zone}"


def resolve_crs(crs: Optional[str], lat_deg: float, lon_deg: float) -> str:
    """Accepts 'utm' (zone chosen from the point), 'itm', 'wgs84', any string
    pyproj understands ('EPSG:2039', a WKT, ...). None means 'utm'."""
    if crs is None or str(crs).strip().lower() == "utm":
        return utm_crs_for(lat_deg, lon_deg)
    return _ALIASES.get(str(crs).strip().lower(), str(crs))


@lru_cache(maxsize=32)
def _transformers(crs: str):
    pyproj = need("pyproj")
    c = pyproj.CRS.from_user_input(crs)
    fwd = pyproj.Transformer.from_crs("EPSG:4326", c, always_xy=True)
    inv = pyproj.Transformer.from_crs(c, "EPSG:4326", always_xy=True)
    return c, fwd, inv


class Projector:
    """Converts WGS84 latitude / longitude to and from one CRS."""

    def __init__(self, crs: str) -> None:
        self.crs = _ALIASES.get(str(crs).strip().lower(), str(crs))
        self._crs, self._fwd, self._inv = _transformers(self.crs)

    @property
    def is_geographic(self) -> bool:
        return bool(self._crs.is_geographic)

    @property
    def name(self) -> str:
        return self._crs.name

    @property
    def epsg(self) -> Optional[int]:
        return self._crs.to_epsg()

    def operation_at(self, lat_deg: Optional[float] = None, lon_deg: Optional[float] = None) -> str:
        """The datum transformation pyproj uses (near the point, if given), with
        its stated accuracy, e.g. 'Inverse of Israel 1993 to WGS 84 (2) + Israeli TM
        (accuracy 0.5 m)'."""
        pyproj = need("pyproj")
        from pyproj.transformer import TransformerGroup
        aoi = None
        if lat_deg is not None and lon_deg is not None:
            from pyproj.aoi import AreaOfInterest
            aoi = AreaOfInterest(lon_deg, lat_deg, lon_deg, lat_deg)
        try:
            ops = TransformerGroup("EPSG:4326", self._crs, always_xy=True, area_of_interest=aoi).transformers
        except pyproj.exceptions.ProjError:                     # pragma: no cover
            ops = []
        if not ops:
            return "unknown"
        t = ops[0]
        desc = t.description.replace(" (with axis order normalized for visualization)", "")
        for prefix in ("axis order change (2D) + ", "Axis order change (2D) + "):   # newer PROJ versions
            desc = desc.replace(prefix, "")
        acc = t.accuracy
        return desc + (f" (accuracy {acc:g} m)" if acc is not None and acc > 0 else "")

    @property
    def operation(self) -> str:
        return self.operation_at()

    def projjson(self) -> dict:
        return self._crs.to_json_dict()

    def wkt(self) -> str:
        return self._crs.to_wkt()

    def from_lat_lon(self, lat_lon: ArrayN2) -> ArrayN2:
        """(N, 2) latitude, longitude -> (N, 2) x, y in this CRS. NaN stays NaN."""
        ll = as_n2(lat_lon)
        x, y = self._fwd.transform(ll[:, 1], ll[:, 0])
        return np.column_stack([np.asarray(x, float), np.asarray(y, float)])

    def to_lat_lon(self, xy: ArrayN2) -> ArrayN2:
        """(N, 2) x, y in this CRS -> (N, 2) latitude, longitude."""
        p = as_n2(xy)
        lon, lat = self._inv.transform(p[:, 0], p[:, 1])
        return np.column_stack([np.asarray(lat, float), np.asarray(lon, float)])


def to_crs(lat_lon: ArrayN2, crs: str) -> ArrayN2:
    """Shortcut: WGS84 latitude / longitude -> x, y in ``crs``."""
    return Projector(crs).from_lat_lon(lat_lon)


def from_crs(xy: ArrayN2, crs: str) -> ArrayN2:
    """Shortcut: x, y in ``crs`` -> WGS84 latitude / longitude."""
    return Projector(crs).to_lat_lon(xy)
