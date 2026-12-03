# Images for the README

| File | What |
| --- | --- |
| `kweights-demo.gif` | The web app: look up `unsloth/Qwen3-0.6B-GGUF`, one quantization ticked, import (sped up), verified, deploy settings. |
| `kweights-cli-s3.gif` | `oc apply` a `KWeight` into an S3 connection, watch it, Ready, the status with the deploy values. |

Both were recorded on a test cluster with OpenShift AI 3.5: the web app with Playwright (Chrome's
screencast, converted with ffmpeg), the terminal with [vhs](https://github.com/charmbracelet/vhs).

Rules for new images:

- No cluster host names, tokens, bucket keys or S3 endpoints may be visible.
- Keep each GIF under 6 MB: `fps=10`, 800 px wide, a 96-colour palette
  (`ffmpeg ... palettegen=max_colors=96 ... paletteuse`).
