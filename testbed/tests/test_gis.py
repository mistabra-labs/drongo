"""drongo.gis: projected coordinates, GeoTIFF export, GeoParquet tables.

The GeoTIFF tests rectify a "coordinate image" whose pixels hold their own
(u, v) position, read the written file back with rasterio, and compare the
value at each output pixel with an independent projection of that pixel's
CRS coordinates (rasterio's geotransform -> pyproj -> drongo's
lat_lon_to_pixel). That checks the warp, the grid convention (pixel corners
vs centres), the geotransform in the file and the CRS, end to end."""
import json
import subprocess
import sys

import numpy as np
import pytest

from drongo import CameraModel, FrameGeometry, LocalFrame, PoseSample, TelemetryPoseProvider, TelemetryTrack
from drongo.gis import crs as gcrs

pyproj = pytest.importorskip("pyproj")
rasterio = pytest.importorskip("rasterio")
pytest.importorskip("pyarrow")
shapely = pytest.importorskip("shapely")
cv2 = pytest.importorskip("cv2")

from drongo import gis  # noqa: E402

W, H = 960, 540
LAT, LON = 31.7700, 35.2100            # Jerusalem: UTM zone 36N, 2.2 deg east of its central meridian
CAM = CameraModel.preset("equiv_24mm")


def geom(yaw=30.0, pitch=-55.0, alt=120.0, roll=0.0, camera=CAM, lat=LAT, lon=LON, max_range_m=None):
    p = PoseSample(0, lat, lon, alt, yaw, pitch, roll)
    return FrameGeometry.from_pose(p, camera, W, H, LocalFrame(lat, lon), max_range_m=max_range_m)


def coord_image(w=W, h=H):
    u, v = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return np.dstack([u, v, np.ones_like(u)])


# ------------------------------------------------------------------ CRS

@pytest.mark.parametrize("lat, lon, epsg", [
    (31.77, 35.21, 32636), (32.08, 34.78, 32636), (51.5, -0.12, 32630), (60.39, 5.32, 32632),
    (78.2, 15.6, 32633), (-33.9, 18.4, 32734), (0.0, 179.99, 32660), (-10.0, -180.0, 32701),
])
def test_utm_zone_choice(lat, lon, epsg):
    assert gcrs.utm_crs_for(lat, lon) == f"EPSG:{epsg}"


def test_utm_choice_agrees_with_pyproj():
    from pyproj.aoi import AreaOfInterest
    from pyproj.database import query_utm_crs_info
    rng = np.random.default_rng(1)
    for lat, lon in zip(rng.uniform(-79, 55, 40), rng.uniform(-179, 179, 40)):
        info = query_utm_crs_info(datum_name="WGS 84", area_of_interest=AreaOfInterest(lon, lat, lon, lat))
        codes = {f"EPSG:{i.code}" for i in info}
        assert gcrs.utm_crs_for(lat, lon) in codes


def test_resolve_aliases():
    assert gcrs.resolve_crs("itm", LAT, LON) == "EPSG:2039"
    assert gcrs.resolve_crs("UTM", LAT, LON) == "EPSG:32636"
    assert gcrs.resolve_crs(None, LAT, LON) == "EPSG:32636"
    assert gcrs.resolve_crs("EPSG:3857", LAT, LON) == "EPSG:3857"


def test_itm_and_utm_round_trip_and_distances():
    ll = np.array([[LAT, LON], [LAT + 0.01, LON + 0.01], [31.25, 34.79]])
    for crs in ("itm", "utm", "EPSG:32636"):
        p = gis.Projector(gcrs.resolve_crs(crs, LAT, LON))
        assert np.allclose(p.to_lat_lon(p.from_lat_lon(ll)), ll, atol=1e-9)
    # ITM coordinates of Jerusalem are about (220 000, 630 000)
    x, y = gis.to_crs([[LAT, LON]], "itm")[0]
    assert 215_000 < x < 225_000 and 625_000 < y < 635_000
    # a 1.5 km distance agrees with the local frame to the projections' scale factors (< 0.1 %)
    d_local = LocalFrame(LAT, LON).distance_m(ll[:1], ll[1:2])[0]
    for crs in ("itm", "utm"):
        xy = gis.to_crs(ll[:2], gcrs.resolve_crs(crs, LAT, LON))
        assert abs(np.linalg.norm(xy[1] - xy[0]) / d_local - 1) < 1e-3


def test_itm_operation_is_reported():
    op = gis.Projector("itm").operation
    assert "Israel" in op


def test_footprint_and_pixel_to_crs():
    g = geom()
    fp = g.footprint()
    assert np.allclose(fp.to_crs("EPSG:4326"), fp.corners_lat_lon[:, ::-1], atol=1e-12)
    uv = np.array([[100.0, 500.0], [480.0, 300.0], [900.0, 520.0]])
    xy = g.pixel_to_crs(uv, "itm")
    assert np.allclose(g.crs_to_pixel(xy, "itm"), uv, atol=1e-4)
    assert np.allclose(fp.to_crs("itm"), gis.to_crs(fp.corners_lat_lon, "itm"))
    assert np.all(np.isnan(geom(pitch=-15).pixel_to_crs([[480.0, 0.0]], "utm")))


def test_core_import_does_not_load_gis_dependencies():
    code = ("import sys, drongo, drongo.gis; "
            "print(sorted(m for m in ('pyproj','rasterio','pyarrow','shapely','cv2') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


# ------------------------------------------------------------------ GeoTIFF

def check_tif(path, g, h_m=0.0, tol_px=0.05):
    """Every visible output pixel holds the image position its CRS coordinates project to."""
    with rasterio.open(path) as src:
        data = src.read()
        crs = src.crs.to_string()
        tr = src.transform
        alpha = data[-1] > 0
        u_img, v_img = data[0], data[1]
        rows, cols = np.nonzero(alpha)
        xs, ys = rasterio.transform.xy(tr, rows, cols, offset="center")
        xy = np.column_stack([xs, ys])
    uv_true = g.crs_to_pixel(xy, crs, h_m)
    inner = ((uv_true[:, 0] > 1) & (uv_true[:, 0] < W - 2) & (uv_true[:, 1] > 1) & (uv_true[:, 1] < H - 2))
    got = np.column_stack([u_img[rows, cols], v_img[rows, cols]])
    err = np.linalg.norm(got[inner] - uv_true[inner], axis=1)
    assert inner.sum() > 1000
    assert err.max() < tol_px, f"max {err.max():.4f} px"
    return alpha, uv_true


@pytest.mark.parametrize("crs", ["utm", "itm", "wgs84", "EPSG:3857"])
def test_geotiff_pixels_land_where_projection_says(tmp_path, crs):
    g = geom()
    path = tmp_path / f"f_{crs.replace(':', '')}.tif"
    r = gis.export_frame_geotiff(path, coord_image(), g, crs=crs, gsd_m=0.5, max_range_m=400, bgr=False)
    assert r.affine_residual_m < 5e-3          # ~1 mm over this 300 m frame
    alpha, uv_true = check_tif(path, g, tol_px=0.08 if crs == "EPSG:3857" else 0.05)
    # the mask covers exactly what the camera sees below its clip row (edges aside)
    g400 = geom(max_range_m=400)
    clip = g400.clip_row_px()
    seen = (np.all(np.isfinite(uv_true), axis=1) & (uv_true[:, 0] >= 0) & (uv_true[:, 0] <= W - 1)
            & (uv_true[:, 1] >= clip + 1) & (uv_true[:, 1] <= H - 1))
    assert seen.mean() > 0.97


def test_geotiff_when_local_origin_is_behind_the_camera(tmp_path):
    # the provider's local frame is anchored at the first fix; later in a flight that point can be
    # behind the camera, which flips the sign of the normalised ground homography
    p = PoseSample(0, LAT, LON, 60.0, 0.0, -20.0)
    frame = LocalFrame(LAT - 0.002, LON)                 # origin 220 m south, camera looks north
    g = FrameGeometry.from_pose(p, CAM, W, H, frame)
    assert g.H_img_from_ground()[2, 2] == 1.0
    r = gis.export_frame_geotiff(tmp_path / "b.tif", coord_image(), g, crs="itm", gsd_m=0.3,
                                 max_range_m=250, bgr=False)
    assert r.mask.mean() > 0.3
    check_tif(tmp_path / "b.tif", g)


def test_geotiff_with_height_and_distortion(tmp_path):
    cam = CameraModel(sensor_w_mm=6.3, focal_mm=4.5, dist_coeffs=(-0.12, 0.03, 0.0, 0.0, 0.0), name="dist")
    g = geom(camera=cam, pitch=-70, yaw=200)
    path = tmp_path / "h.tif"
    gis.export_frame_geotiff(path, coord_image(), g, crs="itm", gsd_m=0.4, h_m=12.0, bgr=False)
    check_tif(path, g, h_m=12.0, tol_px=0.05)


def test_nadir_grid_is_north_up_and_aligned(tmp_path):
    g = geom(pitch=-90.0, yaw=0.0)
    r = gis.export_frame_geotiff(tmp_path / "n.tif", coord_image(), g, crs="utm", gsd_m=0.25, bgr=False)
    x0, xres, _, y0, _, myres = r.grid.transform
    assert xres == 0.25 and myres == -0.25
    assert abs(x0 / 0.25 - round(x0 / 0.25)) < 1e-9 and abs(y0 / 0.25 - round(y0 / 0.25)) < 1e-9
    # UTM grid north is rotated from true north here (meridian convergence ~1.2 deg):
    # the frame's top edge must appear tilted by that much in the grid
    fp_xy = g.footprint().to_crs("utm")
    top = fp_xy[1] - fp_xy[0]
    tilt = np.degrees(np.arctan2(top[1], top[0]))
    conv = pyproj.Proj("EPSG:32636").get_factors(LON, LAT).meridian_convergence
    assert abs(abs(tilt) - abs(conv)) < 0.02 and abs(conv) > 1.0


def test_geotiff_metadata_colour_and_alpha(tmp_path):
    g = geom()
    img = np.zeros((H, W, 3), np.uint8)
    img[..., 0] = 200                                    # OpenCV BGR: blue
    from drongo.provider import PoseEstimate
    est = PoseEstimate(g.pose, pos_sigma_m=2.5, yaw_sigma_deg=1.5, pitch_sigma_deg=1.0)
    path = tmp_path / "c.tif"
    gis.export_frame_geotiff(path, img, g, crs="itm", gsd_m=0.5, max_range_m=300, estimate=est,
                             tags={"video": "x.mp4"})
    with rasterio.open(path) as src:
        assert src.count == 4 and src.crs.to_epsg() == 2039
        assert [c.name for c in src.colorinterp] == ["red", "green", "blue", "alpha"]
        b = src.read()
        a = b[3] > 0
        assert (b[2][a] == 200).all() and (b[0][a] == 0).all()   # written as RGB
        t = src.tags()
        assert t["DRONGO_POS_SIGMA_M"] == "2.5" and t["DRONGO_VIDEO"] == "x.mp4"
        assert t["TIFFTAG_SOFTWARE"].startswith("drongo")
        assert "Israel" in t["DRONGO_CRS_OPERATION"]
        assert float(t["DRONGO_CAMERA_LAT"]) == pytest.approx(LAT)


def test_cog_output(tmp_path):
    g = geom(pitch=-80)
    img = (np.random.default_rng(0).random((H, W)) * 255).astype(np.uint8)
    path = tmp_path / "cog.tif"
    gis.export_frame_geotiff(path, img, g, crs="utm", gsd_m=0.05, cog=True)
    with rasterio.open(path) as src:
        assert src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
        assert src.overviews(1)
        assert src.count == 2                         # gray + alpha
    assert not list(tmp_path.glob("*.tmp.tif"))


def test_grid_errors():
    with pytest.raises(ValueError, match="no ground"):
        gis.grid_for_frame(geom(pitch=30.0))
    with pytest.raises(ValueError, match="px"):
        gis.grid_for_frame(geom(pitch=-20.0), gsd_m=0.01, max_pixels=1e6)


def test_default_gsd_is_mid_ground_rounded():
    g = geom()
    gsd = gis.default_gsd_m(g)
    clip = g.clip_row_px()
    raw = float(g.gsd_m_per_px([[W / 2, (clip + H) / 2]])[0])
    assert 0.9 * raw <= gsd <= raw


def test_raster_grid_conventions():
    grid = gis.RasterGrid.covering([[100.2, 200.7], [110.9, 190.1]], "EPSG:32636", 0.5)
    assert (grid.x0, grid.y0) == (100.0, 201.0)
    assert grid.bounds[0] <= 100.2 and grid.bounds[2] >= 110.9 and grid.bounds[1] <= 190.1
    assert np.allclose(grid.pixel_to_xy([[0, 0]]), [[100.25, 200.75]])
    assert np.allclose(grid.xy_to_pixel(grid.pixel_to_xy([[3, 7]])), [[3, 7]])


def test_image_size_mismatch():
    with pytest.raises(ValueError, match="geometry is for"):
        g = geom()
        gis.rectify_to_grid(np.zeros((100, 100), np.uint8), g, gis.grid_for_frame(g, gsd_m=1.0))


# ------------------------------------------------------------------ GeoParquet

def track(n=31, dt=100):
    s = [PoseSample(i * dt, LAT + i * 2e-5, LON + i * 1e-5, 100 + i * 0.5, 20 + i, -60 + i * 0.3) for i in range(n)]
    return TelemetryTrack(s)


@pytest.mark.parametrize("crs", ["utm", "itm", "wgs84"])
def test_frames_geoparquet(tmp_path, crs):
    prov = TelemetryPoseProvider(track(), CAM, pos_sigma_m=3.0, max_range_m=500)
    times = list(range(0, 3001, 250)) + [9999]          # the last one is outside the telemetry
    path = gis.frames_to_geoparquet(tmp_path / "fp.parquet", prov, times, W, H, crs=crs)
    geoms, cols, geo = gis.read_geoparquet(path)
    assert len(geoms) == 13 and cols["t_ms"][0] == 0.0
    meta = geo["columns"]["geometry"]
    assert geo["version"] == "1.1.0" and meta["encoding"] == "WKB" and meta["geometry_types"] == ["Polygon"]
    epsg = {"utm": 32636, "itm": 2039}.get(crs)
    if epsg:
        assert meta["crs"]["id"]["code"] == epsg
    else:
        assert "crs" not in meta                       # CRS84 by default (lon, lat)
    assert cols["pos_sigma_m"][0] == 3.0
    for poly, area, t in zip(geoms, cols["footprint_area_m2"], cols["t_ms"]):
        g = prov.geometry(t, W, H)
        if crs == "wgs84":
            assert np.allclose(np.array(poly.exterior.coords)[:4], g.footprint().corners_lat_lon[:, ::-1])
        else:
            assert poly.area == pytest.approx(area, rel=2e-3)
    b = meta["bbox"]
    allb = np.array([p.bounds for p in geoms])
    assert b == pytest.approx([allb[:, 0].min(), allb[:, 1].min(), allb[:, 2].max(), allb[:, 3].max()])


def test_camera_track_and_points(tmp_path):
    prov = TelemetryPoseProvider(track(), CAM)
    path = gis.frames_to_geoparquet(tmp_path / "trk.parquet", prov, range(0, 3001, 100), W, H,
                                    crs="itm", geometry="camera")
    geoms, cols, geo = gis.read_geoparquet(path)
    assert geo["columns"]["geometry"]["geometry_types"] == ["Point"]
    xy = gis.to_crs([[cols["lat"][5], cols["lon"][5]]], "itm")[0]
    assert (geoms[5].x, geoms[5].y) == pytest.approx(tuple(xy))
    assert (cols["camera_x"][5], cols["camera_y"][5]) == pytest.approx(tuple(xy))

    g = geom(pitch=-15)
    ll = g.pixel_to_lat_lon([[480, 500], [480, 0], [100, 400]])     # the middle one is sky -> NaN
    assert np.isnan(ll[1]).all()
    p = gis.points_to_geoparquet(tmp_path / "det.parquet", ll, {"label": ["car", "bird", "person"]}, crs="utm")
    geoms, cols, geo = gis.read_geoparquet(p)
    assert geoms[1] is None and geoms[0] is not None and cols["label"] == ["car", "bird", "person"]
    assert geo["columns"]["geometry"]["crs"]["id"]["code"] == 32636


def test_geoparquet_readable_by_geopandas(tmp_path):
    gpd = pytest.importorskip("geopandas")
    prov = TelemetryPoseProvider(track(), CAM, max_range_m=500)
    path = gis.frames_to_geoparquet(tmp_path / "fp.parquet", prov, [0, 1000, 2000], W, H, crs="itm")
    df = gpd.read_parquet(path)
    assert df.crs.to_epsg() == 2039 and len(df) == 3
    assert df.geometry.area.iloc[0] == pytest.approx(df["footprint_area_m2"].iloc[0], rel=2e-3)


def test_write_geoparquet_validation(tmp_path):
    with pytest.raises(ValueError, match="column"):
        gis.write_geoparquet(tmp_path / "x.parquet", [shapely.Point(0, 0)], {"a": [1, 2]})
    with pytest.raises(ValueError, match="reserved"):
        gis.write_geoparquet(tmp_path / "x.parquet", [shapely.Point(0, 0)], {"geometry": [1]})


# ------------------------------------------------------------------ CLI

@pytest.mark.slow
def test_cli_exports_a_clip(tmp_path):
    from testbed.synth.render import make_texture, write_video
    from testbed.synth.scenario import TelemetryNoise, oblique_turn
    sc = oblique_turn(duration_s=2.0)
    vid, srt = write_video(sc, make_texture(seed=4), CAM, tmp_path, 960, 540, TelemetryNoise())
    from drongo.gis.cli import main
    out = tmp_path / "gis"
    assert main(["--video", str(vid), "--srt", str(srt), "--crs", "itm", "--every", "0.5",
                 "--out", str(out), "--cog", "--track-every", "0.2"]) == 0
    summary = json.loads((out / "summary.json").read_text())
    assert summary["crs"] == "EPSG:2039" and len(summary["frames"]) >= 4 and not summary["skipped"]
    tifs = sorted((out / "frames").glob("*.tif"))
    assert len(tifs) == len(summary["frames"])
    with rasterio.open(tifs[0]) as src:
        assert src.crs.to_epsg() == 2039 and src.tags(ns="IMAGE_STRUCTURE").get("LAYOUT") == "COG"
    g, c, _ = gis.read_geoparquet(out / "footprints.parquet")
    assert len(g) == len(tifs)
    g, c, _ = gis.read_geoparquet(out / "track.parquet")
    assert len(g) >= 10
