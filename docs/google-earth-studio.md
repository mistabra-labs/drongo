# Composite videos from Google Earth Studio

Google Earth Studio (GES) renders photorealistic flights over almost any place, and it can export
the exact camera pose of every frame. That makes a GES render a test clip with perfect telemetry:
whatever drongo draws on the map is where the camera really looked. This page goes from a GES
project to a composite video (video, map with track and camera footprint, telemetry plots).

```
GES project ──render──► JPEG frames ──ffmpeg──► clip.mp4 ─┐
     └──3D tracking data──► clip.json ──from_ges──► SRT / embedded mp4 + camera json ──composite──► composite.mp4
```

You need: Google Earth Studio (Chrome, Google account with Earth Studio access), Python with drongo
installed from the repository (`pip install -e .` in the repo), and `ffmpeg` on the PATH.

## 1. Make the animation in GES

- Project settings: **1920×1080**, **30 fps** (any size and rate work; keep them in mind for step 3).
- Keep the camera well above the ground and buildings. drongo assumes flat ground at one height,
  so flights over flat areas (coasts, parks, plains, low-rise towns) give the cleanest footprints;
  over hills or a city of towers the footprint is right on average, not building by building.
- A camera target (the camera keeps looking at one point while it flies) gives a steady footprint
  that is easy to check.
- Leave **roll at 0** unless you want to test roll.
- Note the ground height above sea level at the place, roughly (any map with elevation shows it).

## 2. Render with the tracking data

1. Click **Render**.
2. In the render settings, under **Advanced**, turn on **Include 3D Tracking Data** and choose
   **JSON** with the **Global** coordinate system. (drongo needs latitude, longitude and altitude
   per frame; the Local option does not give them.)
3. Leave the **attribution** on. Google requires the "Google Earth" and imagery-provider credits to
   be visible whenever the content is shown; GES burns them into the bottom-right of each frame.
4. Render. GES writes the frames as numbered JPEG images, plus `<name>.json`, to the folder you
   choose.

If you already rendered without it: **File > Export > 3D Tracking Data**, JSON, Global. The camera
path must not have changed since the render.

## 3. Turn the frames into an MP4

In the render folder (check the first frame's name and the number of digits, and use the project
frame rate):

```bash
ffmpeg -framerate 30 -i "Marine_park_%03d.jpeg" -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p Marine_park.mp4
```

The JSON has one record more than the clip has frames (it includes the end position); that is
expected.

## 4. Convert the tracking data to drongo telemetry

From the drongo repository:

```bash
python -m testbed.synth.from_ges --json path/to/Marine_park.json --video path/to/Marine_park.mp4 --out demo_clips/ges --ground-msl 3
```

`--ground-msl` is the ground height above sea level from step 1 (GES altitude is above sea level;
drongo needs height above the ground). It writes:

| file | what |
|---|---|
| `demo_clips/ges/srt/Marine_park.mp4` + `.SRT` | the clip with a DJI SRT sidecar |
| `demo_clips/ges/embedded/Marine_park.mp4` | the clip with the telemetry embedded (DJI style) |
| `demo_clips/ges/Marine_park.camera.json` | the camera: 35 mm-equivalent focal length from the GES field of view |

The SRT carries, per frame: latitude, longitude, height above ground, altitude, and camera yaw,
pitch and roll.

## 5. Make the composite

```bash
python -m testbed.harness.composite --video demo_clips/ges/embedded/Marine_park.mp4 --camera-json demo_clips/ges/Marine_park.camera.json --grid --out demo_clips/promo/Marine_park_composite.mp4
```

- `--basemap osm` (default) draws the OpenStreetMap background; it needs internet access for the
  tiles. `--basemap esri` (satellite) is for your own checks only, not for publication.
- `--grid` draws a ground grid in the video (10 m; coarser and shorter on shallow views).
- `--start/--end` (seconds) render part of the clip, which is quicker while checking.
- No `--offset-ms`: GES telemetry is frame-exact.

## 6. Check the result

- **Footprint:** with a camera target, the footprint's centre stays on the target point.
- **Grid:** on flat ground, the grid lines run straight along the ground and stay put on it as the
  camera moves; they should not swim or slide.
- **Track:** the drone track on the map follows the GES flight path (roads and shorelines match).
- **Readout:** altitude AGL is the GES altitude minus `--ground-msl`; gimbal is not marked
  "(assumed)".

## Troubleshooting

| symptom | cause and fix |
|---|---|
| `no per-frame camera coordinates` | the JSON was exported with Local coordinates; export it again with Global |
| no footprint, no GSD, "altitude 0 m" | the SRT came from another tool without height above ground: use `from_ges` on the GES JSON |
| footprint straight below the drone, "gimbal (assumed)" | the SRT has no camera angles: use `from_ges` on the GES JSON |
| footprint far too large, grid too coarse | the wrong lens: pass `--camera-json` |
| footprint consistently too near or too far | ground height: set `--ground-msl` |
| telemetry runs ahead of or behind the picture | the MP4 frame rate differs from the GES frame rate: redo step 3 with `-framerate` equal to the project rate |
| composite without map background | no internet access for tiles; use `--basemap none`, or run where the tile server is reachable |

## Publishing

The video carries Google Earth imagery. Google allows showing it online and in video **with the
attribution visible for the whole time it is shown**: keep GES's burnt-in credits (do not crop the
picture), and keep the OpenStreetMap credit on the map panel. Google offers no licence to use the
imagery without attribution. Before commercial use, read the Google Earth Additional Terms of
Service and the Earth Studio FAQ. Label the clip as a Google Earth Studio render, not drone footage.
