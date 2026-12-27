# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/) (pre-1.0: minor versions may break the API).

## [Unreleased]

## [0.3.0] - 2026-12-27

### Added
- `drongo.gis` (optional extra `[gis]`: pyproj, rasterio, pyarrow, shapely):
  - Coordinates in UTM (zone chosen from the position), ITM (EPSG:2039) or any EPSG system:
    `FrameGeometry.pixel_to_crs` / `crs_to_pixel`, `Footprint.to_crs`, `Projector`, `to_crs` / `from_crs`;
    `drongo.utm_crs_for` (pure Python). `Projector.operation_at` reports the datum transformation and
    its accuracy (ITM: 0.5 m).
  - `export_frame_geotiff`: a frame rectified directly onto the target CRS grid (meridian convergence
    and scale handled), lens distortion removed, sky and out-of-range area transparent, GeoTIFF or
    Cloud-Optimized GeoTIFF, pose and uncertainty in the metadata. Building blocks `grid_for_frame`,
    `rectify_to_grid`, `write_geotiff`, `RasterGrid`.
  - GeoParquet 1.1 tables: `frames_to_geoparquet` (footprint polygons or camera points with pose, GSD,
    area, uncertainties), `points_to_geoparquet` (detections), `write_geoparquet`, `read_geoparquet`.
  - `python -m drongo.gis`: a whole clip to per-frame GeoTIFFs, `footprints.parquet`, `track.parquet`
    and `summary.json`.
- Extras `[gis]` and `[all]`; `[testbed]` now includes the GIS libraries. Docs: `docs/gis.md`.

## [0.2.1] - 2026-12-13

### Added
- `testbed.synth.from_ges`: DJI telemetry (SRT and embedded) and camera json for Google Earth Studio
  renders, from the GES 3D tracking export (camera position, rotation and field of view per frame).
  Procedure in `docs/google-earth-studio.md`. Composite: `--camera-json` reads the camera written by
  `from_ges` / `from_overlay`.

### Fixed
- SRT files with `abs_alt` but no `rel_alt` no longer get a height of 0 m (no footprint, no GSD):
  height is `abs_alt` minus `DjiSrtReader(ground_msl_m=...)` (composite: `--ground-msl`). Fields the
  reader had to assume (height, camera pitch, camera yaw) are listed in `TelemetryTrack.notes` and in
  `open_telemetry` diagnostics; the composite prints them and marks assumed gimbal angles.

## [0.2.0] - 2026-12-10

### Added
- Demo clip generator (`python -m testbed.synth.demo`): procedural nature and urban terrains,
  realistic survey / orbit / cruise / hover-pan flights, 3D buildings, trees and cars with sun
  shadows, colour rendering with sky and haze,
  H.264 output with an SRT sidecar or embedded DJI telemetry, and a ground-truth file per clip.
- `testbed.synth.from_overlay`: clean clips with DJI telemetry from footage with a burnt-in telemetry
  HUD (OCR with consistency and redundancy checks, HUD cropped away, camera of the crop).
  Overlays without camera angles (`dashware_bottom` layout): pitch and roll from the horizon,
  focal length calibrated from turns, physical rate gate against persistent misreads, `--start/--end`.
- `testbed.harness.composite`: one video with the input clip, a synchronised map (track, footprint,
  draped frames) and telemetry plots and readout, for any clip with telemetry.
- `testbed.run_all --demo-dir`: checks every demo clip and compares its telemetry with the ground
  truth; the built-in synthetic clip is now rendered over the 3D urban terrain.
- `testbed.synth.mp4meta.add_meta_track` / `embed_telemetry`: add a DJI metadata track to an
  existing video MP4.
- `fit_fixed_point` (`drongo.parallax`): is there one fixed point, at some height, that explains a
  pixel track seen from a moving camera? Closed-form height, weighted RMS spread and reduced
  chi-square; no ground model needed (terrain relief is a fixed point at a non-zero height).
  `rays_from(geometries, uv)` and `chi2_red_quantile(p, dof)` go with it.
- `FrameGeometry.en_covariance(uv, h_m, pixel_sigma_px=..., pose_sigma=PoseSigma(...))`: covariance
  of a ground point from random pixel and pose errors (linear propagation).
- `TelemetryTrack(positions="fixes", max_hold_ms=500)`: positions are interpolated between distinct
  GPS fixes. Receivers that write each fix for several samples (10 Hz fixes in 30 fps telemetry)
  no longer produce a staircase track; positions held longer than `max_hold_ms` are kept as standing
  still. This is the new default; `positions="samples"` restores the previous behaviour.
- Demo clips: `--objects` adds cranes, moving cars and birds in view of the flight, with their
  keyframes in the truth file (`testbed.synth.objects`); `--gps-fix-every N` repeats each recorded
  GPS fix for N samples.

### Fixed
- `testbed/synth/` was excluded by `.gitignore`, so the synthetic-data package the tests import was
  missing from the repository.

## [0.1.0] - 2026-11-24

### Added
- Camera model with intrinsics derived from the frame size, Brown-Conrady distortion and presets.
- `FrameGeometry`: pixel to ground and back at any height, homographies, horizon, footprints, GSD,
  ground range, view angle; one model for nadir, oblique and rolled views.
- `LocalFrame` (ENU / WGS84, under 1 mm vs the geodesic at 10 km) and `FlatGround`.
- Telemetry: `TelemetryTrack` with shortest-arc angle interpolation, clock offset and linear
  extrapolation; `open_telemetry` with per-reader diagnostics.
- Readers: DJI SRT (all known layouts); DJI metadata embedded in MP4/MOV, pure Python, with
  encoding detection and an impossible-value gate; `DjiPacketDecoder` for live streams;
  `iter_dji_packets` for replay.
- `TelemetryPoseProvider` and the `PoseProvider` / `GroundModel` / `TelemetryReader` interfaces.
- `rectify_roi` for north-up images of a ground area.
- Diagnostics report (HTML map, plots, Markdown, JSON, GeoJSON), a full-check runner, synthetic
  flight generator with rendered video and SRT or embedded telemetry.
- Examples and a README whose Quick start is executed by the test suite.
