"""Export a drone clip to GIS layers.

    python -m drongo.gis --video clip.mp4 --camera mavic3_wide --crs itm --every 2 --out gis/clip

Writes to --out:
    frames/frame_<t_ms>.tif   rectified frames as GeoTIFF (Cloud-Optimized with --cog), one every --every s
    footprints.parquet        GeoParquet: one row per exported frame, footprint polygon + pose + GSD
    track.parquet             GeoParquet: camera position for every video frame (or --track-every s)
    summary.json              what was written, CRS, datum transformation, per-frame sizes

Open the .tif files and the .parquet files in QGIS (with GDAL 3.8 or newer),
or query the tables with DuckDB / geopandas.

Needs: pip install "drongo-geo[gis,cv]"
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from ..camera import CameraModel
from ..provider import TelemetryPoseProvider
from ..telemetry import DjiSrtReader, open_telemetry
from ._deps import need
from .crs import Projector, resolve_crs
from .raster import export_frame_geotiff
from .vector import frames_to_geoparquet


def _camera(a) -> CameraModel:
    if a.camera_json:
        cj = json.loads(Path(a.camera_json).read_text(encoding="utf-8"))
        return CameraModel(sensor_w_mm=float(cj["sensor_w_mm"]), focal_mm=float(cj["focal_mm"]),
                           name=cj.get("name", "camera.json"))
    if a.sensor_w_mm or a.focal_mm:
        if not (a.sensor_w_mm and a.focal_mm):
            raise SystemExit("--sensor-w-mm and --focal-mm go together")
        return CameraModel(sensor_w_mm=a.sensor_w_mm, focal_mm=a.focal_mm, name="custom")
    return CameraModel.preset(a.camera)


def export_clip(video: Path, out: Path, camera: CameraModel, *, srt: Optional[Path] = None,
                crs: Optional[str] = "utm", every_s: float = 1.0, start_s: float = 0.0, end_s: Optional[float] = None,
                gsd_m: Optional[float] = None, max_range_m: Optional[float] = 300.0, h_m: float = 0.0,
                cog: bool = False, offset_ms: float = 0.0, ground_msl_m: float = 0.0,
                track_every_s: Optional[float] = None, log=print) -> dict:
    """The CLI as a function. Returns the summary dict (also written to summary.json)."""
    cv2 = need("cv2", "cv")
    from ..dji_embedded import DjiEmbeddedReader
    diag: list[str] = []
    track = open_telemetry(video, srt, diagnostics=diag,
                           readers=[DjiSrtReader(ground_msl_m=ground_msl_m), DjiEmbeddedReader()])
    if track is None:
        raise SystemExit("no telemetry found:\n  " + "\n  ".join(diag))
    if offset_ms:
        track = track.with_time_offset(int(round(offset_ms)))
    for n in getattr(track, "notes", []):
        log(f"telemetry: assumed {n}")
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    provider = TelemetryPoseProvider(track, camera, max_range_m=max_range_m)
    first = track[0]
    crs = resolve_crs(crs, first.lat_deg, first.lon_deg)
    proj = Projector(crs)
    log(f"{video.name}: {W}x{H} @ {fps:.2f} fps, {n_frames} frames; CRS {crs} ({proj.name})")
    op = proj.operation_at(first.lat_deg, first.lon_deg)
    log(f"datum transformation: {op}")

    out.mkdir(parents=True, exist_ok=True)
    (out / "frames").mkdir(exist_ok=True)
    last = n_frames - 1 if end_s is None else min(n_frames - 1, int(end_s * fps))
    first_i = max(0, int(round(start_s * fps)))
    step = max(1, int(round(every_s * fps)))
    wanted = set(range(first_i, last + 1, step))
    frames_out, skipped = [], []
    cap.set(cv2.CAP_PROP_POS_FRAMES, first_i)
    i = first_i
    while i <= last and wanted:
        ok, img = cap.read()
        if not ok:
            break
        if i in wanted:
            wanted.discard(i)
            t = i * 1000.0 / fps
            g = provider.geometry(t, W, H)
            name = f"frame_{int(round(t)):07d}.tif"
            if g is None:
                skipped.append({"t_ms": t, "reason": "no telemetry"})
            else:
                try:
                    r = export_frame_geotiff(out / "frames" / name, img, g, crs=crs, gsd_m=gsd_m, h_m=h_m,
                                             max_range_m=max_range_m, cog=cog,
                                             estimate=provider.estimate(t), tags={"video": video.name, "frame": i})
                    frames_out.append({"t_ms": t, "frame": i, "file": f"frames/{name}", "width": r.grid.width,
                                       "height": r.grid.height, "gsd_m": r.grid.xres if not proj.is_geographic else None,
                                       "visible_fraction": float(r.mask.mean())})
                    log(f"  {name}: {r.grid.width}x{r.grid.height} px")
                except ValueError as e:
                    skipped.append({"t_ms": t, "reason": str(e)})
                    log(f"  t={t / 1000:.2f} s skipped: {e}")
        i += 1
    cap.release()

    times = [f["t_ms"] for f in frames_out]
    if times:
        frames_to_geoparquet(out / "footprints.parquet", provider, times, W, H, crs=crs)
    tstep = 1.0 / fps if track_every_s is None else track_every_s
    t_end = (last / fps) if n_frames > 0 else track.span_ms / 1000.0
    track_times = [k * tstep * 1000.0 for k in range(int(start_s / tstep), int(t_end / tstep) + 1)]
    frames_to_geoparquet(out / "track.parquet", provider, track_times, W, H, crs=crs, geometry="camera")
    summary = {"video": str(video), "crs": crs, "crs_name": proj.name, "datum_transformation": op,
               "camera": {"name": camera.name, "sensor_w_mm": camera.sensor_w_mm, "focal_mm": camera.focal_mm},
               "max_range_m": max_range_m, "surface_height_m": h_m, "frames": frames_out, "skipped": skipped,
               "layers": ["footprints.parquet"] * bool(times) + ["track.parquet"]}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    log(f"wrote {len(frames_out)} GeoTIFFs, {len(skipped)} skipped, to {out}")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m drongo.gis", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--srt", type=Path, help="SRT sidecar (default: next to the video, else embedded telemetry)")
    ap.add_argument("--camera", default="equiv_24mm", help=f"preset: {', '.join(CameraModel.presets())}")
    ap.add_argument("--sensor-w-mm", type=float, help="custom camera: sensor width (with --focal-mm)")
    ap.add_argument("--focal-mm", type=float, help="custom camera: focal length")
    ap.add_argument("--camera-json", type=Path, help="json with sensor_w_mm and focal_mm")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--crs", default="utm", help="utm (default, zone from the flight), itm, wgs84, or EPSG:xxxx")
    ap.add_argument("--every", type=float, default=1.0, help="export a frame every N seconds (default 1)")
    ap.add_argument("--start", type=float, default=0.0, help="seconds")
    ap.add_argument("--end", type=float, help="seconds")
    ap.add_argument("--gsd", type=float, help="output pixel size in metres (default: per frame, its mid-ground GSD)")
    ap.add_argument("--max-range", type=float, default=300.0,
                    help="cut frames at this ground range in metres (default 300; 0 = no limit)")
    ap.add_argument("--height", type=float, default=0.0, help="surface height above the ground model (m)")
    ap.add_argument("--cog", action="store_true", help="write Cloud-Optimized GeoTIFFs")
    ap.add_argument("--offset-ms", type=float, default=0.0, help="telemetry time offset (positive = telemetry late)")
    ap.add_argument("--ground-msl", type=float, default=0.0,
                    help="ground height above sea level (m); used only for SRTs with abs_alt but no rel_alt")
    ap.add_argument("--track-every", type=float, help="camera track sampling in seconds (default: every frame)")
    a = ap.parse_args(argv)
    export_clip(a.video, a.out, _camera(a), srt=a.srt, crs=a.crs, every_s=a.every, start_s=a.start, end_s=a.end,
                gsd_m=a.gsd, max_range_m=a.max_range or None, h_m=a.height, cog=a.cog, offset_ms=a.offset_ms,
                ground_msl_m=a.ground_msl, track_every_s=a.track_every)
    return 0


if __name__ == "__main__":
    sys.exit(main())
