#!/usr/bin/env python3
"""Build the ChairFrame boot animation (bootanimation.zip) from the logo SVG.

Renders chairframe-logo.svg, composes a portrait splash on white with a
loading sweep, quantizes the frames, and writes a STORED zip padded to
exactly ORIG bytes.

Why the exact byte size: the frame's /system ext4 filesystem is full by
design (no allocatable free blocks), so the file can only be replaced in
place with one of the *same size and block count*. See README.md for how
the zip is flashed.

Requires: rsvg-convert (librsvg) and Pillow.  Run:  python3 make_logo.py
"""
import os, io, sys, zipfile, hashlib, subprocess
from PIL import Image, ImageChops, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
SVG  = os.path.join(HERE, "chairframe-logo.svg")
OUT  = os.path.join(HERE, "bootanimation.zip")

W, H, FPS = 540, 1112, 20          # authored small; the panel scales it up
ORIG = 446633                      # must equal the stock bootanimation.zip size
N0, N1 = 5, 10                     # fade-in frames, loading-sweep frames
BLUE = (0x2E, 0x9B, 0xE0)

# 1. render the vector logo to a crisp raster, trim its white margin
png = subprocess.run(["rsvg-convert", "-w", "2048", "-h", "2048", "-b", "white", SVG],
                     check=True, stdout=subprocess.PIPE).stdout
logo = Image.open(io.BytesIO(png)).convert("RGB")
bbox = ImageChops.difference(logo, Image.new("RGB", logo.size, (255, 255, 255))) \
        .convert("L").point(lambda p: 255 if p > 12 else 0).getbbox()
if bbox:
    logo = logo.crop(bbox)

def base_canvas():
    c = Image.new("RGB", (W, H), (255, 255, 255))
    tw = int(W * 0.86)
    th = int(logo.height * tw / logo.width)
    c.paste(logo.resize((tw, th), Image.LANCZOS), ((W - tw) // 2, int(H * 0.46) - th // 2))
    return c, int(H * 0.46) - th // 2 + th

def progress_bar(c, baseline, frac):
    d = ImageDraw.Draw(c)
    bw, bh, by = int(W * 0.5), 8, baseline + 120
    bx = (W - bw) // 2
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=4, fill=(0xE3, 0xE8, 0xEF))
    if frac > 0:
        d.rounded_rectangle([bx, by, bx + int(bw * frac), by + bh], radius=4, fill=BLUE)
    return c

# 2. compose frames: part0 fades the logo in, part1 loops the loading bar
base, baseline = base_canvas()
frames = []
for i in range(N0):
    frames.append(("part0", f"{i:03d}.png",
                   Image.blend(Image.new("RGB", (W, H), (255, 255, 255)), base, i / (N0 - 1))))
for i in range(N1):
    img = base.copy(); progress_bar(img, baseline, (i + 1) / N1)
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

# 3. largest palette that fits, then pad to EXACTLY ORIG bytes
for colors in (128, 96, 64, 48, 32, 24):
    entries = quantize(colors)
    if len(build(entries)) <= ORIG - 128:
        break
else:
    sys.exit("cannot fit under budget")

deficit = ORIG - len(build(entries))
overhead = 30 + len("zz_pad.bin") + 46 + len("zz_pad.bin")   # local + central hdr
final = build(entries, pad=deficit - overhead)
assert len(final) == ORIG, f"size {len(final)} != {ORIG}"

with open(OUT, "wb") as fh:
    fh.write(final)
print(f"wrote {OUT}  size={len(final)}  sha256={hashlib.sha256(final).hexdigest()}  colors={colors}")
