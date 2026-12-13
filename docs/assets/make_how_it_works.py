"""Generate docs/assets/how-it-works-{light,dark}.svg (the README diagram).

    python docs/assets/make_how_it_works.py
"""
from pathlib import Path

THEMES = {
    "light": dict(ink="#14161A", muted="#5B6270", line="#9AA1AD", fill="#F4F5F7", core="#FBEDE9",
                  core_stroke="#D9452B", accent="#D9452B", ground="#C9CDD4", ray="#D9452B"),
    "dark": dict(ink="#E8EAED", muted="#A3AAB5", line="#6B7280", fill="#1C2026", core="#3A1E18",
                 core_stroke="#F06A4F", accent="#F06A4F", ground="#4B5260", ray="#F06A4F"),
}

FONT = "font-family=\"-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif\""


def box(x, y, w, h, title, lines, c, core=False):
    fill, stroke = (c["core"], c["core_stroke"]) if core else (c["fill"], c["line"])
    out = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{fill}" stroke="{stroke}" stroke-width="1"/>']
    n = len(lines)
    top = y + h / 2 - (n * 17) / 2 - 2 if n else y + h / 2 + 5
    out.append(f'<text x="{x + w / 2}" y="{top + (0 if n else 0)}" text-anchor="middle" font-size="14" '
               f'font-weight="600" fill="{c["ink"]}">{title}</text>')
    for i, s in enumerate(lines):
        out.append(f'<text x="{x + w / 2}" y="{top + 19 + i * 17}" text-anchor="middle" font-size="12" '
                   f'fill="{c["muted"]}">{s}</text>')
    return "\n".join(out)


def arrow(x1, y1, x2, y2, c):
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c["line"]}" stroke-width="1.5" '
            f'marker-end="url(#a)"/>')


def svg(c) -> str:
    p = []
    p.append(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 345" width="960" height="345" {FONT}>')
    p.append(f'<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
             f'orient="auto-start-reverse"><path d="M1 1L9 5L1 9" fill="none" stroke="{c["line"]}" stroke-width="1.6" '
             f'stroke-linecap="round" stroke-linejoin="round"/></marker>'
             f'<pattern id="h" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
             f'<line x1="0" y1="0" x2="0" y2="8" stroke="{c["ground"]}" stroke-width="1.2"/></pattern></defs>')

    # ---------------- left: the geometry of one frame (side view)
    p.append(f'<text x="30" y="34" font-size="13" font-weight="600" fill="{c["muted"]}" letter-spacing="0.5">'
             f'ONE FRAME, SIDE VIEW</text>')
    gy = 262
    p.append(f'<rect x="30" y="{gy}" width="290" height="14" fill="url(#h)"/>')
    p.append(f'<line x1="30" y1="{gy}" x2="320" y2="{gy}" stroke="{c["ground"]}" stroke-width="1.5"/>')
    cx, cy = 92, 92                                   # camera
    near, far, hit = 150, 300, 232
    p.append(f'<polygon points="{cx},{cy} {near},{gy} {far},{gy}" fill="{c["accent"]}" fill-opacity="0.13"/>')
    for xg in (near, far):
        p.append(f'<line x1="{cx}" y1="{cy}" x2="{xg}" y2="{gy}" stroke="{c["accent"]}" stroke-width="1.2" '
                 f'stroke-opacity="0.75"/>')
    p.append(f'<line x1="{cx}" y1="{cy}" x2="{hit}" y2="{gy}" stroke="{c["accent"]}" stroke-width="2" '
             f'stroke-dasharray="5 4"/>')
    p.append(f'<circle cx="{hit}" cy="{gy}" r="5" fill="{c["accent"]}"/>')
    p.append(f'<text x="{hit}" y="{gy + 34}" text-anchor="middle" font-size="12" fill="{c["ink"]}">pixel (u, v) → lat, lon</text>')
    p.append(f'<line x1="{near}" y1="{gy + 50}" x2="{far}" y2="{gy + 50}" stroke="{c["accent"]}" stroke-width="3"/>')
    p.append(f'<text x="{(near + far) / 2}" y="{gy + 68}" text-anchor="middle" font-size="12" fill="{c["muted"]}">'
             f'footprint, ground resolution</text>')
    # drone: body + rotors + camera
    p.append(f'<rect x="{cx - 20}" y="{cy - 16}" width="40" height="9" rx="3" fill="{c["ink"]}"/>')
    for dx in (-30, 30):
        p.append(f'<line x1="{cx + dx * 0.6}" y1="{cy - 14}" x2="{cx + dx}" y2="{cy - 22}" stroke="{c["ink"]}" stroke-width="2"/>')
        p.append(f'<ellipse cx="{cx + dx}" cy="{cy - 24}" rx="15" ry="3" fill="none" stroke="{c["ink"]}" stroke-width="1.5"/>')
    p.append(f'<circle cx="{cx}" cy="{cy - 1}" r="5" fill="{c["accent"]}"/>')
    # altitude
    ax_ = 44
    p.append(f'<line x1="{ax_}" y1="{cy}" x2="{ax_}" y2="{gy - 3}" stroke="{c["line"]}" stroke-width="1" '
             f'marker-start="url(#a)" marker-end="url(#a)"/>')
    p.append(f'<text x="{ax_ + 8}" y="{(cy + gy) / 2 + 30}" font-size="12" fill="{c["muted"]}">altitude</text>')
    # pitch arc
    p.append(f'<path d="M {cx + 46} {cy} A 46 46 0 0 1 {cx + 30} {cy + 35}" fill="none" stroke="{c["line"]}" stroke-width="1"/>')
    p.append(f'<line x1="{cx}" y1="{cy}" x2="{cx + 58}" y2="{cy}" stroke="{c["line"]}" stroke-width="1" stroke-dasharray="2 3"/>')
    p.append(f'<text x="{cx + 52}" y="{cy + 24}" font-size="12" fill="{c["muted"]}">pitch, yaw, roll</text>')
    # divider
    p.append(f'<line x1="345" y1="30" x2="345" y2="330" stroke="{c["ground"]}" stroke-width="1"/>')

    # ---------------- right: the pipeline
    p.append(f'<text x="370" y="34" font-size="13" font-weight="600" fill="{c["muted"]}" letter-spacing="0.5">'
             f'THE PIPELINE</text>')
    col = [370, 512, 660, 812]
    w = 120
    ins = [("SRT sidecar", "DJI, all layouts"), ("MP4 metadata", "embedded track"), ("Live packets", "from a downlink")]
    ys = [64, 132, 200]
    for (t, s), y in zip(ins, ys):
        p.append(box(col[0], y, w, 52, t, [s], c))
        p.append(arrow(col[0] + w, y + 26, col[1] - 4, y + 26, c))
    p.append(box(col[1], 64, 126, 188, "TelemetryTrack", ["one per flight", "", "interpolation", "extrapolation", "clock offset"], c, core=True))
    p.append(arrow(col[1] + 126, 158, col[2] - 4, 158, c))
    p.append(box(col[2], 64, 126, 188, "FrameGeometry", ["one per frame", "", "camera model", "ray intersection", "pixel ↔ map"], c, core=True))
    outs = [("Coordinates", "WGS84, UTM, ITM"), ("Footprints", "GSD, homographies"), ("GIS files", "GeoTIFF, GeoParquet")]
    for (t, s), y in zip(outs, ys):
        p.append(arrow(col[2] + 126, 158, col[3] - 4, y + 26, c))
        p.append(box(col[3], y, 134, 52, t, [s], c))
    p.append("</svg>")
    return "\n".join(x for x in p if x)


if __name__ == "__main__":
    here = Path(__file__).parent
    for name, c in THEMES.items():
        (here / f"how-it-works-{name}.svg").write_text(svg(c), encoding="utf-8")
        print("wrote", here / f"how-it-works-{name}.svg")
