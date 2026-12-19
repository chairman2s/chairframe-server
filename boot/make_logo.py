#!/usr/bin/env python3
"""Build the ChairFrame boot animation (bootanimation.zip) from the logo SVG.

part0 fades the logo in once; part1 loops with the drive wheel's hub
spinning. The spin is done in the vector: every frame re-renders the SVG
with only the hub group (id="hub") rotated about its centre, so everything else
(chassis, tyre, footrest) is pixel-identical from frame to frame.

The zip is STORED and padded to exactly ORIG bytes, because the frame's
/system ext4 is full by design and the file can only be replaced in place
by one of the same size. See README.md.

Requires: rsvg-convert (librsvg) and Pillow.  Run:  python3 make_logo.py
"""
import io, math, os, re, sys, zipfile, hashlib, subprocess
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
SVG  = os.path.join(HERE, "chairframe-logo.svg")
OUT  = os.path.join(HERE, "bootanimation.zip")

W, H, FPS = 1280, 800, 20      # exactly the screen (landscape, no rotation) -> no black bars
ORIG = 446633                  # must equal the stock bootanimation.zip size
N0, N1 = 4, 20                 # fade-in frames, spin frames (one full turn)
RENDER = 2048                  # SVG render width before crop/scale

# The drive-wheel hub is the SVG group id="hub"; its rotation centre is in data-cx/data-cy.
svg_src = open(SVG, encoding="utf-8").read()
_hub = re.search(r'<g id="hub" data-cx="([0-9.]+)" data-cy="([0-9.]+)">', svg_src)
HUB_TAG, HUB = _hub.group(0), (float(_hub.group(1)), float(_hub.group(2)))

def svg_with_hub(angle):
    return svg_src.replace(HUB_TAG, HUB_TAG[:-1] + f' transform="rotate({angle:.4f} {HUB[0]} {HUB[1]})">')

def render(angle):
    png = subprocess.run(["rsvg-convert", "-w", str(RENDER), "-b", "white"],
                         input=svg_with_hub(angle).encode(), check=True,
                         stdout=subprocess.PIPE).stdout
    return Image.open(io.BytesIO(png)).convert("RGB")

# One crop box and one scale for every frame, taken from the still logo.
still = render(0)
bbox = ImageChops.difference(still, Image.new("RGB", still.size, (255, 255, 255))) \
        .convert("L").point(lambda p: 255 if p > 12 else 0).getbbox()
TW = 420                       # logo width on screen, px
TH = int((bbox[3] - bbox[1]) * TW / (bbox[2] - bbox[0]))
POS = ((W - TW) // 2, (H - TH) // 2)

def compose(logo_render):
    c = Image.new("RGB", (W, H), (255, 255, 255))
    c.paste(logo_render.crop(bbox).resize((TW, TH), Image.LANCZOS), POS)
    return c

base = compose(still)
frames = []
for i in range(N0):
    frames.append(("part0", f"{i:03d}.png",
                   Image.blend(Image.new("RGB", (W, H), (255, 255, 255)), base, i / (N0 - 1))))

# clockwise (positive in SVG) = rolling forward; a full 360 so the gradient loops cleanly
angles = [i * 360.0 / N1 for i in range(N1)]
with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as ex:
    spun = list(ex.map(lambda a: compose(render(a)), angles))
for i, img in enumerate(spun):
    frames.append(("part1", f"{i:03d}.png", img))

def build(entries, pad=0):
    bio = io.BytesIO()
    z = zipfile.ZipFile(bio, "w", zipfile.ZIP_STORED)
    z.writestr("desc.txt", f"{W} {H} {FPS}\np 1 0 part0\np 0 0 part1\n")
    for part, name, data in entries:
        z.writestr(f"{part}/{name}", data)
    if pad:
        z.writestr("zz_pad.bin", b"\0" * pad)
    z.close()
    return bio.getvalue()

def quantize(colors):
    pal = frames[-1][2].quantize(colors=colors, method=Image.FASTOCTREE)
    out = []
    for part, name, img in frames:
        buf = io.BytesIO()
        img.quantize(palette=pal, dither=Image.NONE).save(buf, format="PNG", optimize=True)
        out.append((part, name, buf.getvalue()))
    return out

for colors in (128, 96, 64, 48, 32, 24):
    entries = quantize(colors)
    if len(build(entries)) <= ORIG - 128:
        break
else:
    sys.exit("cannot fit under budget")

deficit = ORIG - len(build(entries))
overhead = 30 + len("zz_pad.bin") + 46 + len("zz_pad.bin")   # local + central header
final = build(entries, pad=deficit - overhead)
assert len(final) == ORIG, f"size {len(final)} != {ORIG}"

with open(OUT, "wb") as fh:
    fh.write(final)
print(f"wrote {OUT}  size={len(final)}  sha256={hashlib.sha256(final).hexdigest()}  "
      f"colors={colors}  frames={len(frames)}")
