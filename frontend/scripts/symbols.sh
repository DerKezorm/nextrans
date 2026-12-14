#!/bin/sh
# The symbols of the installed app, drawn from the mark (public/logo.svg, light look) with rsvg-convert:
# icon-*.png the tile as it is, maskable-*.png the mark on a ground to every corner (the system cuts its own shape,
# so the mark keeps inside the middle 80 %), apple-touch-icon.png square and without see-through.
# Run from frontend/ after a change of the mark, then raise ?v= in index.html and the manifest.
set -eu
out=public/icons
mkdir -p "$out"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# The light look only: an icon file knows no dark mode.
python3 - "$tmp" <<'PY'
import re, sys
from pathlib import Path
tmp = Path(sys.argv[1])
svg = Path("public/logo.svg").read_text()
light = re.sub(r"@media \(prefers-color-scheme:dark\)\{.*\}\}", "", svg)
(tmp / "light.svg").write_text(light)
head, rest = light.split("</defs>", 1)
inner = re.sub(r'<rect class="t"[^>]*/>', "", rest.replace("</svg>", ""))
for name, scale, shift in (("maskable", 0.8, 6.4), ("touch", 0.9, 3.2)):
    (tmp / f"{name}.svg").write_text(
        head + '</defs><rect width="64" height="64" fill="#ffffff"/>'
        + f'<g transform="translate({shift} {shift}) scale({scale})">{inner}</g></svg>')
PY
for size in 192 512; do
  rsvg-convert -w "$size" -h "$size" "$tmp/light.svg" -o "$out/icon-$size.png"
  rsvg-convert -w "$size" -h "$size" "$tmp/maskable.svg" -o "$out/maskable-$size.png"
done
# iPhone wants RGB: the ground is white already, the alpha channel goes.
rsvg-convert -w 180 -h 180 -b '#ffffff' "$tmp/touch.svg" -o "$tmp/touch.png"
python3 -c "
import sys
from PIL import Image
Image.open(sys.argv[1]).convert('RGB').save(sys.argv[2], optimize=True)
" "$tmp/touch.png" "$out/apple-touch-icon.png"
