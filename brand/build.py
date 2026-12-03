"""Build the kweights brand files from one definition.

Writes the SVG files in this folder and renders the PNG files with headless Chrome.
Text is converted to outlines (Montserrat, SIL Open Font License 1.1), so the files look
the same everywhere and need no font.

    python3 -m venv /tmp/brand-venv
    /tmp/brand-venv/bin/pip install fonttools==4.68.0 uharfbuzz==0.57.0
    /tmp/brand-venv/bin/python brand/build.py          # needs google-chrome (or CHROME=...)

Fonts are looked up in FONT_DIR (default: Fedora's /usr/share/fonts/julietaula-montserrat-fonts).

The mark: the ship is the cluster, the pipe is kweights, the boxes are the models.
All drawing is on a 64 x 64 grid.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
FONT_DIR = Path(os.getenv("FONT_DIR", "/usr/share/fonts/julietaula-montserrat-fonts"))
BOLD = FONT_DIR / "Montserrat-Bold.otf"
SEMIBOLD = FONT_DIR / "Montserrat-SemiBold.otf"
MEDIUM = FONT_DIR / "Montserrat-Medium.otf"
NAME = "kweights"
STEPS = ("Select", "Download", "Verify", "Serve")
TAGLINE = ("Load Hugging Face models into Kubernetes", "and OpenShift AI, verified and ready to serve.")

# ---- colours (also in brand/README.md, the web UI and the website) ---------------------

LIGHT = {
    "ship": "#14233C",       # hull and bridge (ink)
    "pipe": "#0E7C86",       # the pipe (teal)
    "joint": "#0A5D65",      # pipe couplings and mouth (deep teal)
    "box": "#F5A524",        # the models (amber)
    "word": "#14233C",       # "weights"
    "k": "#0E7C86",          # "k"
    "bg": "#FFFFFF",
}
DARK = {
    "ship": "#E6EDF5",
    "pipe": "#1C9CA3",
    "joint": "#3CC3C3",
    "box": "#F5A524",
    "word": "#E6EDF5",
    "k": "#3CC3C3",
    "bg": "#0D1522",
}

# ---- text to outlines ------------------------------------------------------------------


def text_paths(font: Path, text: str, size: float) -> tuple[list[tuple[str, str]], float]:
    """[(character, path data)], advance width; baseline at y=0, x from 0."""
    face = hb.Face(hb.Blob.from_file_path(str(font)))
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(hb.Font(face), buf, {"kern": True, "liga": True})
    tt = TTFont(str(font))
    glyphs, order = tt.getGlyphSet(), tt.getGlyphOrder()
    scale = size / tt["head"].unitsPerEm
    x, out = 0, []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions, strict=True):
        pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.2f}".rstrip("0").rstrip("."))
        glyphs[order[info.codepoint]].draw(TransformPen(pen, (scale, 0, 0, -scale, (x + pos.x_offset) * scale, 0)))
        if pen.getCommands():
            out.append((text[info.cluster], pen.getCommands()))
        x += pos.x_advance
    return out, x * scale


def text_path(font: Path, text: str, size: float, fill: str, x: float, y: float,
              attrs: str = "") -> tuple[str, float]:
    paths, width = text_paths(font, text, size)
    d = "".join(p for _, p in paths)
    return f'<path{attrs} transform="translate({x:g} {y:g})" fill="{fill}" d="{d}"/>', width


def wordmark(c: dict, size: float, x: float, baseline: float, ids: bool = False) -> tuple[str, float]:
    """"kweights": the k in teal, the rest in ink. Returns (svg, width)."""
    k, _ = text_path(BOLD, "k", size, c["k"], x, baseline, ' id="word-k"' if ids else "")
    # Shape the whole word once to keep kerning, then drop the k.
    paths, w_all = text_paths(BOLD, NAME, size)
    d = "".join(p for ch, p in paths[1:])
    rest = (f'<path{" id=\"word-rest\"" if ids else ""} transform="translate({x:g} {baseline:g})" '
            f'fill="{c["word"]}" d="{d}"/>')
    return k + "\n" + rest, w_all


# ---- the mark (64 x 64) ----------------------------------------------------------------
#
# Full detail (icon, logo, 48 px and up):
#   ship  = hull with raised bow, a row of portholes, bridge with window band and funnel
#   pipe  = enters top right, bends down through a 90 degree elbow, ends in a wide mouth
#   boxes = three on deck, one on top, one just leaving the mouth
# Small detail (favicon, 16 and 32 px): no portholes, windows, funnel or lids; fewer,
# larger boxes; thicker pipe; edges on the 4-unit grid (= whole pixels at 16 px).

BOX = 9.0
FULL_BOXES = [               # x, y of the top-left corner; the last one leaves the pipe
    (16.5, 34.0),
    (27.0, 34.0),
    (37.5, 34.0),
    (21.75, 24.0),
    (37.5, 22.0),
]
FULL_MOUTH = (42.0, 19.5)    # centre of the mouth opening (where the boxes come out)


def r(x: float, y: float, w: float, h: float, rx: float = 0) -> str:
    """Rectangle as path data (for compound paths with holes)."""
    if not rx:
        return f"M{x:g} {y:g}h{w:g}v{h:g}h{-w:g}z"
    return (f"M{x + rx:g} {y:g}h{w - 2 * rx:g}a{rx:g} {rx:g} 0 0 1 {rx:g} {rx:g}v{h - 2 * rx:g}"
            f"a{rx:g} {rx:g} 0 0 1 {-rx:g} {rx:g}h{-(w - 2 * rx):g}a{rx:g} {rx:g} 0 0 1 {-rx:g} {-rx:g}"
            f"v{-(h - 2 * rx):g}a{rx:g} {rx:g} 0 0 1 {rx:g} {-rx:g}z")


def css_colours(body: str) -> str:
    """fill="var(--x)" does not work in presentation attributes: move it into style=""."""
    return re.sub(r'(fill|stroke)="(var\(--kw-[a-z]+\))"', r'style="\1:\2"', body)


VARS = {k: f"var(--kw-{k})" for k in LIGHT}


def ship_full(c: dict) -> str:
    hull = "M3 43H51L61.5 38L56 56H8.5Z"
    portholes = "".join(r(x, 47.5, 4, 2.2, 1.1) for x in (14, 22, 30, 38, 46))
    bridge = r(5.5, 27, 10.5, 16.5, 1) + r(7.5, 29.5, 6.5, 2.5, 0.6)        # window band = hole
    funnel = "M8.25 27.6L8.75 20.5H13.25L13.75 27.6Z"
    return (f'<g id="ship"><path fill="{c["ship"]}" fill-rule="evenodd" d="{hull}{portholes}"/>'
            f'<path fill="{c["ship"]}" fill-rule="evenodd" d="{bridge}"/>'
            f'<path fill="{c["ship"]}" d="{funnel}"/></g>')


PIPE_PATH = f"M58 9.5H50A8 8 0 0 0 {FULL_MOUTH[0]:g} 17.5V{FULL_MOUTH[1] - 1:g}"


def pipe_full(c: dict, flow: bool = False) -> str:
    mx, my = FULL_MOUTH
    # flow: dashes inside the pipe that the animated logo moves (hidden when motion is reduced)
    dashes = (f'<path id="pipe-flow" d="{PIPE_PATH}" fill="none" stroke="#FFFFFF" stroke-opacity="0.45" '
              f'stroke-width="1.6" stroke-linecap="round" stroke-dasharray="0.01 4"/>') if flow else ""
    return (f'<g id="pipe"><path id="pipe-body" d="{PIPE_PATH}" fill="none" stroke="{c["pipe"]}" stroke-width="7"/>'
            + dashes
            + f'<path id="pipe-joints" fill="{c["joint"]}" d="'
            + r(58, 4.5, 3.5, 10, 1)            # inlet flange
            + r(52.5, 5.25, 2.5, 8.5, 0.6)      # coupling
            + r(mx - 6.5, my - 3, 13, 3.5, 1)   # mouth
            + '"/></g>')


def box(c: dict, x: float, y: float, s: float, i: int | None, rotate: float = 0) -> str:
    """A cargo box: a lid and a body, split by a thin gap (no extra colour)."""
    ident = f' id="box-{i}" class="kw-box"' if i is not None else ""
    d = r(x - 0.3, y, s + 0.6, 2.4, 0.8) + r(x, y + 3, s, s - 3, 1.2)
    shape = f'<path fill="{c["box"]}" d="{d}"/>'
    if rotate:      # inner group: the animation moves the outer one with CSS transforms
        shape = f'<g transform="rotate({rotate:g} {x + s / 2:g} {y + s / 2:g})">{shape}</g>'
    return f"<g{ident}>{shape}</g>"


def boxes_full(c: dict, ids: bool = False) -> str:
    last = len(FULL_BOXES) - 1
    out = [box(c, x, y, BOX, i + 1 if ids else None, rotate=-8 if i == last else 0)
           for i, (x, y) in enumerate(FULL_BOXES)]
    return '<g id="boxes">' + "".join(out) + "</g>" if ids else "<g>" + "".join(out) + "</g>"


def mark_full(c: dict, ids: bool = False) -> str:
    # boxes first: the box leaving the mouth starts under it
    body = boxes_full(c, ids) + "\n" + pipe_full(c, flow=ids) + "\n" + ship_full(c)
    if not ids:
        body = body.replace(' id="ship"', "").replace(' id="pipe"', "").replace(' id="pipe-body"', "")
        body = body.replace(' id="pipe-joints"', "")
    return body


def mark_small(c: dict) -> str:
    """Favicon geometry: edges on the 4-unit grid, so whole pixels at 16 px."""
    hull = "M2 44H48L62 38L56 56H8Z"
    bridge = r(4, 28, 12, 17, 1)
    pipe = (f'<path d="M58 12H50A10 10 0 0 0 40 22V22.5" fill="none" stroke="{c["pipe"]}" stroke-width="8"/>'
            f'<path fill="{c["joint"]}" d="{r(32, 20, 16, 4, 1)}{r(56, 4, 6, 16, 1.5)}"/>')
    bx = "".join(f'<path fill="{c["box"]}" d="{r(x, y, 12, 12, 1.5)}"/>' for x, y in ((16, 32), (32, 32)))
    return f'<g>{bx}</g>{pipe}<path fill="{c["ship"]}" d="{hull}{bridge}"/>'


def svg(width: float, height: float, body: str, title: str, extra: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:g} {height:g}" '
            f'width="{width:g}" height="{height:g}" role="img" aria-label="{title}"{extra}>\n'
            f"<title>{title}</title>\n{body}\n</svg>\n")


WORD_SIZE = 38
WORD_X = 74
WORD_BASELINE = 46


def logo(c: dict) -> str:
    """Icon + wordmark on one line, 64 units high."""
    word, w = wordmark(c, WORD_SIZE, WORD_X, WORD_BASELINE)
    return svg(WORD_X + w + 4, 64, mark_full(c) + "\n" + word, NAME)


def favicon() -> str:
    """Small geometry; colours follow the browser's light or dark theme."""
    style = ("<style>:root{" + "".join(f"--kw-{k}:{v};" for k, v in LIGHT.items()) + "}"
             "@media (prefers-color-scheme: dark){:root{"
             + "".join(f"--kw-{k}:{v};" for k, v in DARK.items()) + "}}</style>")
    return svg(64, 64, style + "\n" + css_colours(mark_small(VARS)), NAME)


def social_preview() -> str:
    """1280 x 640 image for the GitHub repository (Settings > Social preview)."""
    c = DARK
    w, h = 1280, 640
    scale = 4.2
    icon_size = 64 * scale
    word_size = 132
    _, word_w = text_paths(BOLD, NAME, word_size)
    gap = 48
    total = icon_size + gap + word_w
    x0 = (w - total) / 2
    top = 92
    icon_svg = f'<g transform="translate({x0:g} {top:g}) scale({scale:g})">{mark_full(c)}</g>'
    word, _ = wordmark(c, word_size, x0 + icon_size + gap, top + icon_size * 0.72)
    lines = []
    for i, line in enumerate(TAGLINE):
        _, lw = text_paths(MEDIUM, line, 38)
        p, _ = text_path(MEDIUM, line, 38, "#C3CEDB", (w - lw) / 2, 432 + i * 54)
        lines.append(p)
    # Steps along the bottom, with drawn arrows (the font's arrow is too small).
    words = [(word_, text_paths(SEMIBOLD, word_, 28)[1]) for word_ in STEPS]
    arrow_w, pad = 26, 22
    sw = sum(ww for _, ww in words) + (len(words) - 1) * (arrow_w + 2 * pad)
    x, parts = (w - sw) / 2, []
    for i, (word_, ww) in enumerate(words):
        parts.append(text_path(SEMIBOLD, word_, 28, c["box"], x, 604)[0])
        x += ww
        if i < len(words) - 1:
            ax = x + pad
            parts.append(f'<path d="M{ax:g} 594H{ax + arrow_w - 2:g}M{ax + arrow_w - 9:g} 587L{ax + arrow_w - 2:g} 594'
                         f'L{ax + arrow_w - 9:g} 601" fill="none" stroke="{c["k"]}" stroke-width="3.5" '
                         'stroke-linecap="round" stroke-linejoin="round"/>')
            x += arrow_w + 2 * pad
    steps = "\n".join(parts)
    body = (f'<rect width="{w}" height="{h}" fill="{c["bg"]}"/>\n'
            f'<rect y="{h - 90}" width="{w}" height="90" fill="#14233C"/>\n'
            f'{icon_svg}\n{word}\n' + "\n".join(lines) + "\n" + steps)
    return svg(w, h, body, f"{NAME}: " + " ".join(TAGLINE))


# ---- animation-ready logo ---------------------------------------------------------------
#
# logo-animated.svg is logo.svg with ids and CSS: the boxes come out of the pipe one by one,
# drop, and slide to their place on deck; dashes move through the pipe. Colours are CSS
# variables (--kw-*); add class "kw-dark" to the svg or a parent for the dark palette.
# With prefers-reduced-motion the logo is static (the same picture as logo.svg).

CYCLE = 10.0                 # seconds for one loop


def box_keyframes() -> str:
    mx, my = FULL_MOUTH
    out = []
    t = 0.4
    for i, (x, y) in enumerate(FULL_BOXES, start=1):
        col = mx - BOX / 2                      # x of a box centred under the mouth
        sx, sy0, sy1 = col - x, (my - BOX - 1) - y, (my + 0.5) - y
        times = [t, t + 0.35]
        frames = [f"transform:translate({sx:g}px,{sy0:g}px);opacity:1;animation-timing-function:ease-out",
                  f"transform:translate({sx:g}px,{sy1:g}px);opacity:1;animation-timing-function:ease-in"]
        if abs(sy1) > 0.01:                     # drop to its row
            times.append(times[-1] + 0.15 + abs(sy1) * 0.03)
            frames.append(f"transform:translate({sx:g}px,0px);opacity:1;animation-timing-function:ease-in-out")
        if abs(sx) > 0.01:                      # slide along the deck
            times.append(times[-1] + 0.15 + abs(sx) * 0.02)
            frames.append("transform:translate(0px,0px);opacity:1")
        pct = [f"{100 * v / CYCLE:.2f}%" for v in times]
        body = "".join(f"{p}{{{f}}}" for p, f in zip(pct, frames, strict=True))
        out.append(f"@keyframes kw-box-{i}{{0%{{transform:translate({sx:g}px,{sy0:g}px);opacity:1}}{body}"
                   f"90%{{transform:translate(0px,0px);opacity:1}}97%,100%{{transform:translate(0px,0px);opacity:0}}}}"
                   f"#box-{i}{{animation:kw-box-{i} {CYCLE:g}s infinite}}")
        t = times[-1] + 0.35
    return "\n".join(out)


def animated_logo() -> str:
    word, w = wordmark(VARS, WORD_SIZE, WORD_X, WORD_BASELINE, ids=True)
    light = "".join(f"--kw-{k}:{v};" for k, v in LIGHT.items())
    dark = "".join(f"--kw-{k}:{v};" for k, v in DARK.items())
    style = (f"<style>\n.kw{{{light}}}\n.kw-dark .kw,.kw.kw-dark{{{dark}}}\n"
             f"{box_keyframes()}\n"
             "@keyframes kw-flow{to{stroke-dashoffset:-8}}\n"
             "#pipe-flow{animation:kw-flow .6s linear infinite}\n"
             "@media (prefers-reduced-motion: reduce){.kw-box{animation:none!important}"
             "#pipe-flow{animation:none;display:none}}\n</style>")
    # The boxes are clipped above the mouth, so they slide out of it (and hide inside the pipe).
    clip = (f'<defs><clipPath id="kw-mouth-clip"><rect x="0" y="{FULL_MOUTH[1] - 1:g}" width="64" '
            f'height="{65 - FULL_MOUTH[1]:g}"/></clipPath></defs>')
    mark = mark_full(VARS, ids=True).replace('<g id="boxes">', '<g id="boxes" clip-path="url(#kw-mouth-clip)">')
    body = css_colours(clip + mark + "\n" + word)
    return svg(WORD_X + w + 4, 64, style + "\n" + body, NAME, ' class="kw"')


def animation_demo() -> str:
    logo_svg = (HERE / "logo-animated.svg").read_text()
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>kweights logo animation</title>
<style>
  body {{ margin: 0; font: 16px/1.5 system-ui, sans-serif; background: #E9EEF3; color: #14233C; }}
  main {{ max-width: 960px; margin: 0 auto; padding: 32px 24px; display: grid; gap: 24px; }}
  .stage {{ border-radius: 12px; padding: 48px; background: #FFFFFF; }}
  .stage.kw-dark {{ background: #0D1522; }}
  .stage svg {{ width: 100%; height: auto; display: block; }}
  code {{ background: #FFFFFF; padding: 1px 4px; border-radius: 4px; }}
</style>
</head>
<body>
<main>
<h1>kweights logo animation</h1>
<p>The pipe (kweights) delivers the boxes (models) onto the ship (the cluster).
If your system asks for reduced motion, the logo stays still.
The button switches the palette by toggling the class <code>kw-dark</code>.</p>
<p><button type="button" onclick="document.getElementById('stage').classList.toggle('kw-dark')">Light / dark</button></p>
<div class="stage" id="stage">
{logo_svg}
</div>
<p>Element ids: <code>#ship</code>, <code>#pipe</code> (<code>#pipe-body</code>, <code>#pipe-flow</code>,
<code>#pipe-joints</code>), <code>#boxes</code> (<code>#box-1</code> to <code>#box-5</code>),
<code>#word-k</code>, <code>#word-rest</code>. Source: <code>brand/build.py</code>.</p>
</main>
</body>
</html>
"""


# ---- PNG export ------------------------------------------------------------------------


def chrome() -> str:
    for name in (os.getenv("CHROME"), "google-chrome", "chromium", "chromium-browser"):
        if name and shutil.which(name):
            return shutil.which(name)
    raise SystemExit("google-chrome or chromium is needed for the PNG files (or set CHROME)")


def screenshot(html: str, png: Path, width: int, height: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(html)
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=1", f"--window-size={width},{height}",
                        "--default-background-color=00000000", f"--user-data-dir={tmp}/profile",
                        f"--screenshot={png}", page.as_uri()],
                       check=True, capture_output=True)


def render_png(svg_file: Path, png: Path, width: int, height: int, background: str = "transparent") -> None:
    screenshot(f"<!DOCTYPE html><html><body style='margin:0;background:{background}'>"
               f"<img src='{svg_file.as_uri()}' width='{width}' height='{height}' style='display:block'>"
               "</body></html>", png, width, height)


def preview_sheet(png: Path) -> None:
    """Contact sheet for review: every file on light and dark, small sizes also zoomed."""
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        for name, size in (("icon.svg", 64), ("icon-dark.svg", 64), ("favicon.svg", 32), ("favicon.svg", 16),
                           ("icon.svg", 32), ("icon.svg", 16)):
            render_png(HERE / name, tmpd / f"{name}-{size}.png", size, size)

        def cell(label: str, inner: str, bg: str) -> str:
            fg = "#14233C" if bg != DARK["bg"] else "#C3CEDB"
            return (f"<div style='background:{bg};color:{fg};padding:16px;border-radius:8px;"
                    f"display:flex;flex-direction:column;gap:8px;align-items:flex-start'>{inner}"
                    f"<small>{label}</small></div>")

        def img(src: Path, w: int, h: int | None = None, zoom: bool = False) -> str:
            style = "image-rendering:pixelated" if zoom else ""
            hh = f" height='{h}'" if h else ""
            return f"<img src='{src.as_uri()}' width='{w}'{hh} style='{style}'>"

        rows = []
        for bg, icon_file, dark_fav in (("#FFFFFF", "icon.svg", False), (DARK["bg"], "icon-dark.svg", True)):
            ic = HERE / icon_file
            cells = [cell("icon 512", img(ic, 512), bg),
                     cell("icon 64 / 32 / 16", img(ic, 64) + img(ic, 32) + img(ic, 16), bg),
                     cell("favicon.svg 32 / 16 (dark follows browser theme)" if dark_fav else
                          "favicon.svg 32 / 16", img(HERE / "favicon.svg", 32) + img(HERE / "favicon.svg", 16), bg)]
            if not dark_fav:
                cells.append(cell("favicon 32 and 16 px, zoomed x6",
                                  img(tmpd / "favicon.svg-32.png", 192, zoom=True)
                                  + img(tmpd / "favicon.svg-16.png", 96, zoom=True), bg))
                cells.append(cell("full icon at 32 and 16 px, zoomed x6 (why favicon is simplified)",
                                  img(tmpd / "icon.svg-32.png", 192, zoom=True)
                                  + img(tmpd / "icon.svg-16.png", 96, zoom=True), bg))
            rows.append("<div style='display:flex;gap:16px;flex-wrap:wrap;align-items:flex-start'>"
                        + "".join(cells) + "</div>")
        rows.append("<div style='display:flex;gap:16px;flex-wrap:wrap'>"
                    + cell("logo.svg", img(HERE / "logo.svg", 420), "#FFFFFF")
                    + cell("logo-dark.svg", img(HERE / "logo-dark.svg", 420), DARK["bg"])
                    + cell("logo.svg at 32 px high", img(HERE / "logo.svg", 0, 32).replace(" width='0'", ""), "#FFFFFF")
                    + cell("logo-dark.svg at 32 px high",
                           img(HERE / "logo-dark.svg", 0, 32).replace(" width='0'", ""), DARK["bg"])
                    + "</div>")
        rows.append(cell("social-preview.png (1280 x 640, shown at 50%)",
                         img(HERE / "social-preview.png", 640, 320), "#E9EEF3"))
        html = ("<!DOCTYPE html><html><body style='margin:0;padding:24px;background:#E9EEF3;"
                "font:14px sans-serif;display:flex;flex-direction:column;gap:16px'>"
                + "".join(rows) + "</body></html>")
        screenshot(html, png, 1500, 1720)


def main() -> None:
    files = {
        "icon.svg": svg(64, 64, mark_full(LIGHT), NAME),
        "icon-dark.svg": svg(64, 64, mark_full(DARK), NAME),
        "logo.svg": logo(LIGHT),
        "logo-dark.svg": logo(DARK),
        "favicon.svg": favicon(),
        "social-preview.svg": social_preview(),
        "logo-animated.svg": animated_logo(),
    }
    for name, content in files.items():
        (HERE / name).write_text(content)
        print("wrote", name)
    (HERE / "animation-demo.html").write_text(animation_demo())
    print("wrote animation-demo.html")
    render_png(HERE / "favicon.svg", HERE / "favicon-32.png", 32, 32)
    render_png(HERE / "icon.svg", HERE / "favicon-192.png", 192, 192)
    render_png(HERE / "icon.svg", HERE / "icon-512.png", 512, 512)
    render_png(HERE / "social-preview.svg", HERE / "social-preview.png", 1280, 640)
    # GitHub organization avatar: opaque white square with margin, readable in light and dark themes.
    screenshot("<!DOCTYPE html><html><body style='margin:0;background:#ffffff'>"
               f"<img src='{(HERE / 'icon.svg').as_uri()}' width='400' height='400' "
               "style='display:block;margin:56px'></body></html>", HERE / "avatar-512.png", 512, 512)
    print("wrote favicon-32.png, favicon-192.png, icon-512.png, social-preview.png, avatar-512.png")
    preview_sheet(HERE / "preview-sheet.png")
    print("wrote preview-sheet.png")


if __name__ == "__main__":
    main()
