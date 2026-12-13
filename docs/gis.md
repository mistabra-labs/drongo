# GIS outputs: UTM / ITM, GeoTIFF, GeoParquet

drongo works internally in WGS84 latitude / longitude and a local east/north/up frame. `drongo.gis`
puts its results into the coordinate systems and file formats GIS software uses:

| Output | Function | Opens in |
|---|---|---|
| Points and footprints in UTM, ITM or any EPSG system | `g.pixel_to_crs(uv, crs)`, `footprint.to_crs(crs)`, `gis.to_crs(lat_lon, crs)` | your code |
| A frame rectified onto the map grid, GeoTIFF or Cloud-Optimized GeoTIFF | `gis.export_frame_geotiff(...)` | QGIS, ArcGIS, GDAL, any web map server |
| Frame footprints, camera track, detections as GeoParquet | `gis.frames_to_geoparquet(...)`, `gis.points_to_geoparquet(...)` | QGIS with GDAL 3.8+, DuckDB spatial, geopandas, BigQuery, Sedona |
| All of it for a whole clip | `python -m drongo.gis` | |

```bash
pip install "drongo-geo[gis,cv]"     # pyproj, rasterio, pyarrow, shapely + OpenCV
```

`import drongo` and `import drongo.gis` need only numpy; each function loads its libraries on first
use and says what to install if one is missing. `drongo.utm_crs_for(lat, lon)` is pure Python.

![Eight rectified frames, their footprints and the camera track in QGIS over OpenStreetMap](assets/qgis-marine-park.png)

*`python -m drongo.gis --crs utm --every 3 --max-range 400` on a 25 s Google Earth Studio clip of Marine Park,
Brooklyn, with embedded DJI telemetry, opened in QGIS: GeoTIFF frames, footprints (`footprints.parquet`, red) and
camera track (`track.parquet`). Imagery in the frames: Google Earth; map: © OpenStreetMap contributors.*

![Rectified frames and footprints of a synthetic flight in ITM](assets/gis-export.png)

*Six frames of a synthetic slalom flight exported with `python -m drongo.gis --crs itm`: Cloud-Optimized
GeoTIFFs (grey), their footprints from `footprints.parquet` (red) and the camera track from
`track.parquet` (black), plotted in ITM metres. Roads continue across frames taken seconds apart
from different headings: the frames are placed consistently.*

## Coordinate systems

Every function takes `crs` as:

| Value | Means |
|---|---|
| `"utm"` (default) | The WGS84 UTM zone of the camera position (`utm_crs_for`, with the Norway and Svalbard exceptions); EPSG:32636 for Israel |
| `"itm"` | Israeli Transverse Mercator, EPSG:2039 (Israel 1993 / Israeli TM Grid) |
| `"wgs84"` | EPSG:4326, longitude / latitude in degrees |
| anything pyproj accepts | `"EPSG:3857"`, `"EPSG:25832"`, a WKT or PROJ string |

Coordinates in a CRS are always **(x, y)**: easting / northing, or longitude / latitude for WGS84,
whatever axis order the official CRS definition declares. drongo's own lat/lon arrays stay
(lat, lon).

```python
from drongo import gis

xy = g.pixel_to_crs([[960, 900]], "itm")          # (1, 2) ITM easting, northing in metres
uv = g.crs_to_pixel(xy, "itm")                    # and back
corners = g.footprint().to_crs("EPSG:32636")      # (4, 2), image order TL, TR, BR, BL

p = gis.Projector("itm")                          # reuse for many conversions
p.from_lat_lon(lat_lon), p.to_lat_lon(xy)
p.operation_at(31.77, 35.21)                      # which datum transformation pyproj uses, and its accuracy
```

### Datum transformations

UTM uses WGS84 itself: the conversion is pure map projection, exact to millimetres. ITM is defined
on the Israel 1993 datum, so pyproj first shifts WGS84 to it with the EPSG transformation "Israel 1993
to WGS 84 (2)", stated accuracy **0.5 m**. The Survey of Israel's official grid-based conversion is
more precise; for direct georeferencing, whose own error is metres (see [accuracy.md](accuracy.md)),
the difference does not matter, but do not use drongo's ITM output to check survey control points.
Every GeoTIFF records the transformation used in its metadata (`DRONGO_CRS_OPERATION`).

## GeoTIFF: a frame on the map

```python
r = gis.export_frame_geotiff("frame.tif", image, g, crs="itm", gsd_m=0.1, max_range_m=250, cog=True,
                             estimate=provider.estimate(t))
r.grid        # RasterGrid: crs, x0, y0 (outer top-left corner), xres, yres, width, height
r.mask        # True where the output pixel saw the ground
```

- **Rectified onto the target grid**, not onto the local frame and relabelled. Grid north and true
  north differ by the meridian convergence (1.2&deg; for UTM zone 36 in Jerusalem) and by a scale
  factor; relabelling would misplace a 200 m frame's edges by about 4 m. The warp is one homography
  per frame from output pixel to image pixel; the output-pixel-to-local-frame part is fitted on a
  7 &times; 7 lattice and its largest error (about 1 mm for a 300 m frame, growing with the square of
  the size) is stored as `DRONGO_WARP_RESIDUAL_M`. A warning is raised if it exceeds a quarter pixel.
- **Pixel size** `gsd_m`: by default the frame's ground resolution in the middle of its visible
  ground, rounded down to two significant digits. Oblique frames are then oversampled far away and
  slightly undersampled near the camera. For a geographic CRS the size is converted to degrees.
- **Visible area**: everything above `clip_row_px` (the sky and the last degree below the horizon),
  outside the frame or beyond `max_range_m` is transparent (alpha band). Without `max_range_m` an
  oblique frame reaches the horizon and the file gets huge; `max_pixels` (default 50 million)
  refuses such grids with a clear error.
- **Points above the ground**: `h_m` rectifies the plane at that height (a rooftop, a field on a
  plateau above the takeoff point).
- **Lens distortion** from the `CameraModel` is removed in the same pass.
- **Colour**: images are taken as OpenCV BGR and written as RGB (`bgr=False` for RGB input).
  Single-channel images are written as grey + alpha.
- **COG**: `cog=True` writes a Cloud-Optimized GeoTIFF (tiled, with overviews), ready for web
  serving or object storage.
- **Metadata** (`gdalinfo frame.tif`): `DRONGO_T_MS`, camera position and angles, surface height,
  pose uncertainties from the `PoseEstimate`, the datum transformation, the warp residual, plus your
  own `tags`.

Lower-level pieces: `grid_for_frame(geom, crs, gsd_m, ...)`, `rectify_to_grid(image, geom, grid,
h_m=0)`, `write_geotiff(path, image, grid, mask=None, ...)`, for example to rectify several frames
onto one shared grid.

**Accuracy**: a GeoTIFF shows the telemetry's error plainly &mdash; the frame shifts against the
basemap by the GPS error and rotates about the camera by the heading error. That is the honest
picture of direct georeferencing; [accuracy.md](accuracy.md) gives the numbers to expect.

## GeoParquet: tables of frames and detections

```python
gis.frames_to_geoparquet("footprints.parquet", provider, times_ms, W, H, crs="itm")
gis.frames_to_geoparquet("track.parquet", provider, times_ms, W, H, crs="itm", geometry="camera")
gis.points_to_geoparquet("detections.parquet", lat_lon, {"label": labels, "t_ms": times}, crs="itm")
geoms, columns, geo = gis.read_geoparquet("footprints.parquet")
```

Frame rows hold `t_ms`, `lat`, `lon`, `alt_agl_m`, the three gimbal angles, `camera_x`, `camera_y`
(in the CRS), `gsd_centre_m`, `footprint_area_m2`, `clip_row_px`, the pose uncertainties and the
pose `method`; the geometry is the footprint polygon (null when the frame sees no ground) or, with
`geometry="camera"`, the camera position. Detection rows keep `lat`, `lon` and your columns; points
whose ray missed the ground get a null geometry. `write_geoparquet(path, shapely_geometries,
columns, crs=...)` writes any other layer.

Files follow GeoParquet 1.1: WKB geometry, CRS as PROJJSON (omitted for WGS84, which the
specification then defines as longitude / latitude), geometry types and bounding box in the
metadata, zstd compression.

```sql
-- DuckDB
INSTALL spatial; LOAD spatial;
SELECT t_ms, gsd_centre_m, ST_Area(geometry) AS area_m2 FROM 'gis/footprints.parquet' ORDER BY t_ms;
```

```python
import geopandas as gpd
df = gpd.read_parquet("gis/footprints.parquet")      # CRS EPSG:2039 comes from the file
```

## A whole clip: `python -m drongo.gis`

```bash
python -m drongo.gis --video clip.mp4 --camera mavic3_wide --crs itm --every 2 --max-range 300 --cog --out gis/clip
```

| Option | |
|---|---|
| `--video`, `--srt` | Video; SRT sidecar (default: next to the video, else embedded telemetry) |
| `--camera` / `--sensor-w-mm --focal-mm` / `--camera-json` | Camera preset, custom camera, or a camera json |
| `--crs` | `utm` (default), `itm`, `wgs84`, `EPSG:xxxx` |
| `--every`, `--start`, `--end` | Export a frame every N seconds, within a time window |
| `--gsd` | Output pixel size in metres (default: per frame, its mid-ground resolution) |
| `--max-range` | Cut frames at this ground range, metres (default 300; 0 = none) |
| `--height` | Rectify the plane this many metres above the ground model |
| `--cog` | Cloud-Optimized GeoTIFFs |
| `--offset-ms` | Telemetry clock offset, e.g. from the diagnostics report |
| `--ground-msl` | Ground height above sea level, for SRTs with `abs_alt` but no `rel_alt` |
| `--track-every` | Camera track sampling in seconds (default: every video frame) |

Output in `--out`: `frames/frame_<t_ms>.tif`, `footprints.parquet`, `track.parquet`,
`summary.json` (CRS, datum transformation, camera, per-frame sizes and visible fraction, skipped
frames with the reason). The same is available as a function: `drongo.gis.cli.export_clip(...)`.

In QGIS: drag the `frames` folder and both `.parquet` files onto the map, add a basemap (XYZ Tiles),
and the frames sit where the telemetry says they were taken.

## What it does not do (yet)

- **Mosaics.** Each frame is its own GeoTIFF. Blending many frames into one orthomosaic (seams,
  overlap, colour balance) is photogrammetry software's job (OpenDroneMap, Pix4D, Metashape); they
  use drongo-style poses as initial values.
- **Terrain.** Flat ground at the level you set; see the DEM item in [accuracy.md](accuracy.md).
- **Vertical datums.** Heights are above the takeoff point (`alt_agl_m`), not orthometric heights.
