"""drongo.gis — GIS outputs: projected coordinates (UTM, ITM, any EPSG),
GeoTIFF / Cloud-Optimized GeoTIFF of rectified frames, GeoParquet tables.

Importing this package needs nothing beyond numpy; each function imports its
optional dependencies on first use and says how to install them if missing:
``pip install "drongo-geo[gis]"`` (pyproj, rasterio, pyarrow, shapely), plus
``[cv]`` (OpenCV) for rectification.
"""
from .crs import ITM, WGS84, Projector, from_crs, resolve_crs, to_crs, utm_crs_for, utm_zone
from .raster import (RasterGrid, Rectified, default_gsd_m, export_frame_geotiff, frame_tags, grid_for_frame,
                     rectify_to_grid, write_geotiff)
from .vector import (frames_table, frames_to_geoparquet, points_to_geoparquet, read_geoparquet,
                     write_geoparquet)

__all__ = [
    "ITM", "WGS84", "Projector", "from_crs", "resolve_crs", "to_crs", "utm_crs_for", "utm_zone",
    "RasterGrid", "Rectified", "default_gsd_m", "export_frame_geotiff", "frame_tags", "grid_for_frame",
    "rectify_to_grid", "write_geotiff",
    "frames_table", "frames_to_geoparquet", "points_to_geoparquet", "read_geoparquet", "write_geoparquet",
]
