#!/usr/bin/env python3
"""The power-on logo: the picture U-Boot and the kernel show before Android starts.

On this frame it lives inside boot.img, in the Rockchip resource blob
("RSCE", the boot image's second section), as two identical BMPs:
logo.bmp (U-Boot) and logo_kernel.bmp (kernel).

  python3 make_poweron.py bmp
      Render wordmark.svg into logo.bmp: 800x1280, 8-bit, 220-colour palette,
      exactly as big as the stock logo, and stored rotated 90 degrees
      clockwise because the panel scans out in portrait.

  python3 make_poweron.py patch <stock boot.img> <out boot.img>
      Write logo.bmp over both logo entries and recompute the boot header's
      SHA-1 id (it covers the resource blob). Nothing else changes.

Needs rsvg-convert (librsvg) and Pillow. See ../README.md for flashing.
"""

import hashlib
import io
import os
import struct
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops

HERE = os.path.dirname(os.path.abspath(__file__))
SVG, BMP = os.path.join(HERE, "wordmark.svg"), os.path.join(HERE, "logo.bmp")
W, H, NPAL = 800, 1280, 220  # stock logo: 800x1280, 8 bpp, 220 colours
SIZE = 14 + 40 + NPAL * 4 + W * H  # = 1024934 bytes, the stock entry size
WORDMARK_LONG_SIDE = 820  # px along the panel's long axis


def make_bmp():
    png = subprocess.run(["rsvg-convert", "-w", "1600", "-b", "white", SVG], check=True, stdout=subprocess.PIPE).stdout
    wm = Image.open(io.BytesIO(png)).convert("RGB")
    wm = wm.crop(
        ImageChops.difference(wm, Image.new("RGB", wm.size, (255, 255, 255)))
        .convert("L")
        .point(lambda p: 255 if p > 10 else 0)
        .getbbox()
    )
    wm = wm.resize((WORDMARK_LONG_SIDE, round(wm.height * WORDMARK_LONG_SIDE / wm.width)), Image.LANCZOS)
    rot = wm.transpose(Image.ROTATE_270)  # stored rotated 90 degrees clockwise
    img = Image.new("RGB", (W, H), (255, 255, 255))
    img.paste(rot, ((W - rot.width) // 2, (H - rot.height) // 2))
    q = img.quantize(colors=NPAL, method=Image.MEDIANCUT, dither=Image.NONE)
    pal = (q.getpalette()[: NPAL * 3] + [0] * NPAL * 3)[: NPAL * 3]
    px = q.tobytes()
    rows = b"".join(px[y * W : (y + 1) * W] for y in range(H - 1, -1, -1))  # BMP is bottom-up
    table = b"".join(bytes((pal[i * 3 + 2], pal[i * 3 + 1], pal[i * 3], 0)) for i in range(NPAL))
    off = 14 + 40 + len(table)
    # header fields copied from the stock logo (biSizeImage 0, 5905 px/m, 220 colours used/important)
    bmp = (
        b"BM"
        + struct.pack("<IHHI", off + len(rows), 0, 0, off)
        + struct.pack("<IiiHHIIiiII", 40, W, H, 1, 8, 0, 0, 5905, 5905, NPAL, NPAL)
        + table
        + rows
    )
    assert len(bmp) == SIZE, len(bmp)
    Path(BMP).write_bytes(bmp)
    print(f"wrote {BMP} ({len(bmp)} bytes)")


def patch(src, dst):
    b = bytearray(Path(src).read_bytes())
    assert b[:8] == b"ANDROID!", "not an Android boot image"
    ks, _, rs, _, ss, _, _, P, hv, _ = struct.unpack_from("<10I", b, 8)
    assert hv == 2, f"expected boot header v2, got {hv}"

    def pad(n):
        return (n + P - 1) // P * P

    k, r = P, P + pad(ks)
    s = r + pad(rs)  # second section = Rockchip resource blob
    assert b[s : s + 4] == b"RSCE", "no RSCE resource in the second section"
    tbl_blk, ent_blk, n = b[s + 9], b[s + 10], struct.unpack_from("<I", b, s + 12)[0]
    logo = Path(BMP).read_bytes()
    done = []
    for i in range(n):
        e = s + (tbl_blk + i * ent_blk) * 512
        assert b[e : e + 4] == b"ENTR"
        name = bytes(b[e + 4 : e + 260]).split(b"\0")[0].decode()
        if name in ("logo.bmp", "logo_kernel.bmp"):
            off, size = struct.unpack_from("<II", b, e + 260)
            assert size == len(logo), f"{name}: entry is {size} bytes, new logo {len(logo)}"
            at = s + off * 512
            assert b[at : at + 2] == b"BM"
            b[at : at + size] = logo
            done.append(name)
    assert sorted(done) == ["logo.bmp", "logo_kernel.bmp"], done
    # boot v2 header id: SHA-1 over kernel, ramdisk, second, recovery_dtbo, dtb, each followed by its size
    (rd_sz,) = struct.unpack_from("<I", b, 1632)
    (dtb_sz,) = struct.unpack_from("<I", b, 1648)
    h = hashlib.sha1()
    for at, sz in ((k, ks), (r, rs), (s, ss), (s + pad(ss), rd_sz), (s + pad(ss) + pad(rd_sz), dtb_sz)):
        h.update(b[at : at + sz])
        h.update(struct.pack("<I", sz))
    b[576 : 576 + 32] = h.digest() + b"\0" * 12
    Path(dst).write_bytes(b)
    print(f"wrote {dst}: replaced {', '.join(done)}; sha256 {hashlib.sha256(b).hexdigest()}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["bmp"]:
        make_bmp()
    elif sys.argv[1:2] == ["patch"] and len(sys.argv) == 4:
        patch(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
