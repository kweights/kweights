# kweights brand files

Always write the name in lower case: **kweights**.

## The mark

The mark is a cargo ship that takes boxes from a pipe.

- The ship is the cluster.
- The pipe is kweights, the pipeline.
- The boxes are the models. They come out of the end of the pipe and land on the deck.

The colours carry the same split: ink for the cluster, teal for kweights, amber for the models.
The "k" in the wordmark is teal for the same reason.

## Files

| File | Use |
| --- | --- |
| `logo.svg` | Icon and wordmark, for light backgrounds |
| `logo-dark.svg` | Icon and wordmark, for dark backgrounds |
| `icon.svg` | Square icon, light backgrounds, 48 px and larger |
| `icon-dark.svg` | Square icon, dark backgrounds, 48 px and larger |
| `favicon.svg` | Simplified icon for 16 to 40 px (browser tab, web UI masthead); follows the browser's light or dark theme |
| `favicon-32.png` | PNG of `favicon.svg` at 32 px |
| `favicon-192.png` | PNG of `icon.svg` at 192 px (web app manifest, apple-touch-icon) |
| `icon-512.png` | PNG of `icon.svg` at 512 px (OperatorHub, chat avatars) |
| `social-preview.png` | 1280 × 640 image for GitHub: Settings → General → Social preview |
| `social-preview.svg` | Source of the social preview |
| `logo-animated.svg` | `logo.svg` with element ids and a CSS animation, for the website |
| `animation-demo.html` | Self-contained page that shows the animation in light and dark |
| `preview-sheet.png` | Contact sheet of all files at several sizes, for review |
| `build.py` | Writes all of the above from one definition |

### Small sizes

`icon.svg` has portholes, a bridge window, a funnel, box lids and five boxes.
Below about 48 px these details turn to noise, so `favicon.svg` draws a simpler mark:
hull and bridge, a thicker pipe with its mouth, and two large boxes.
Its edges sit on a 4-unit grid, which is whole pixels at 16 px.
Use `favicon.svg` (or `favicon-32.png`) for anything smaller than 48 px.

## Animation

`logo-animated.svg` draws the same picture as `logo.svg`. The boxes slide out of the pipe
one by one, drop and move to their place on deck. Dashes move through the pipe. The loop takes
10 seconds. With `prefers-reduced-motion: reduce` the logo does not move.

Element ids, for your own animation:

| Id | Element |
| --- | --- |
| `#ship` | Hull and bridge |
| `#pipe` | The pipe: `#pipe-body`, `#pipe-flow` (moving dashes), `#pipe-joints` (flanges and mouth) |
| `#boxes` | The boxes, clipped above the mouth so they appear to come out of it |
| `#box-1` … `#box-5` | One group per box, class `kw-box`. 1–3 on deck, 4 on top, 5 leaving the mouth |
| `#word-k`, `#word-rest` | The wordmark |

Colours are CSS variables (`--kw-ship`, `--kw-pipe`, `--kw-joint`, `--kw-box`, `--kw-word`, `--kw-k`).
Add the class `kw-dark` to the `<svg>` or to a parent element for the dark palette.
Inline the SVG in the page for the class to work; as an `<img>` it always uses the light palette.

## Colours

| Name | Light | Dark | Used for |
| --- | --- | --- | --- |
| Ink | `#14233C` | `#E6EDF5` | Ship, "weights", body text |
| Teal | `#0E7C86` | `#1C9CA3` | Pipe, primary buttons and links |
| Teal text | `#0E7C86` | `#3CC3C3` | The "k" in the wordmark |
| Deep teal | `#0A5D65` | `#3CC3C3` | Pipe flanges and mouth, hover states |
| Amber | `#F5A524` | `#F5A524` | Boxes (the models), highlights. Never body text on white |
| Background | `#FFFFFF` | `#0D1522` | Page background |

White text on teal `#0E7C86` has a contrast ratio of about 4.9:1 (passes WCAG AA).
Ink on amber is about 8:1.

## Type

The wordmark is Montserrat Bold, converted to outlines. The social preview also uses
Montserrat SemiBold and Medium. Montserrat is licensed under the SIL Open Font License 1.1.
The files do not need the font.

## Usage rules

- Clear space: keep free space around the logo at least as wide as one box
  (one seventh of the icon's height) on every side.
- Minimum size: `logo.svg` 32 px high; `icon.svg` 48 px; below that use `favicon.svg`.
- Use the light files on light backgrounds and the dark files on dark backgrounds.
- Do not recolour, stretch, rotate, outline or add shadows to the mark.
  Do not use red: it is not part of the palette.
- Do not change the wordmark's letters, case or font. Do not set "kweights" in another font
  next to the icon; use `logo.svg`.
- Do not add other companies' logos or names to the artwork. "for OpenShift AI" or
  "for Kubernetes" may appear as a description next to the logo, not inside it.

## Trademarks

OpenShift and Red Hat are trademarks of Red Hat, Inc. kweights is not affiliated with or
endorsed by Red Hat. Kubernetes is a trademark of The Linux Foundation. Hugging Face is a
trademark of Hugging Face, Inc.

## Rebuilding

```
python3 -m venv /tmp/brand-venv
/tmp/brand-venv/bin/pip install fonttools==4.68.0 uharfbuzz==0.57.0
/tmp/brand-venv/bin/python brand/build.py
```

PNG files are rendered with headless Chrome (`google-chrome`, or set `CHROME`). The script
reads Montserrat from `/usr/share/fonts/julietaula-montserrat-fonts` (Fedora package
`julietaula-montserrat-fonts`); set `FONT_DIR` elsewhere.
