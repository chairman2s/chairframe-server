"""Living photos: a still picture turned into a slowly moving 3D scene, as a video the frame loops.

A depth model (Depth Anything V2 Small, run on the CPU with onnxruntime) says how near each part of the picture
is; a virtual camera then drifts in a small ellipse, so near things move against far ones. One turn takes
LOOP_S seconds and ends where it began, so the loop has no seam.

    available(model: Path | None) -> bool
    render_living(src: Path, model: Path, cache_dir: Path, key: str, nice: int = 10, stop=None) -> Rendition
        cache_dir/vid/<key>.mp4 and cache_dir/img/<key>.poster.jpg, by the frame's video recipe (render.py).
        The picture fills the screen (cropped, unlike a still, so that no edge can drift into view).
        Raises RenderError; OSError when the source cannot be opened (worth a retry); Stopped when stop() says so.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from . import render as r
from .models import Rendition

LOOP_S = 14
FPS = 30
OVER = 1.1  # the picture is this much larger than the screen: room for the camera to move in
SHIFT_X, SHIFT_Y = 26.0, 13.0  # how far the nearest things move against the farthest, in pixels, each way
DEPTH_W, DEPTH_H = 518, 924  # the model's input: multiples of 14, in the screen's shape
PIVOT = 0.45  # the depth that stands still (0 = farthest, 1 = nearest)
BAND = 120  # rows warped at a time (small enough for the CPU's cache)


class Stopped(Exception):
    """The server is shutting down."""


def available(model: Path | None) -> bool:
    return model is not None and model.is_file()


def estimate_depth(im: Image.Image, model: Path) -> Image.Image:
    """How near each part is, 0 (farthest) to 1 (nearest), as a float picture the size of `im`."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    session = ort.InferenceSession(str(model), opts, providers=["CPUExecutionProvider"])
    x = np.asarray(im.resize((DEPTH_W, DEPTH_H), Image.Resampling.BICUBIC), np.float32) / 255
    x = (x - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    d = session.run(None, {session.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0]
    lo, hi = np.percentile(d, (2, 98))
    d = np.clip((d - lo) / max(1e-6, hi - lo), 0, 1)
    near = Image.fromarray((d * 255).astype(np.uint8))
    # near things grow a little, so their edges move with them; then soft, so the stretch behind them is gradual
    near = near.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(3))
    soft = np.asarray(near, np.float32) / 255
    return Image.fromarray(soft, "F").resize(im.size, Image.Resampling.BICUBIC)


def frames(im: Image.Image, depth: Image.Image, n: int, stop: Callable[[], bool] | None = None) -> Iterator[bytes]:
    """n upright W×H RGB frames, one turn of the camera. im and depth are larger than the screen (OVER)."""
    src = np.asarray(im, np.float32)
    sh, sw = src.shape[:2]
    flat = src.reshape(-1, 3)
    d = (np.asarray(depth, np.float32) - PIVOT).ravel()
    x0, y0 = (sw - r.W) / 2, (sh - r.H) / 2
    xs = np.arange(r.W, dtype=np.float32)[None, :] + x0
    for k in range(n):
        if stop is not None and stop():
            raise Stopped
        a = 2 * math.pi * k / n
        cx, cy = SHIFT_X * math.sin(a), SHIFT_Y * math.cos(a)
        out = np.empty((r.H, r.W, 3), np.uint8)
        for top in range(0, r.H, BAND):
            ys = np.arange(top, min(r.H, top + BAND), dtype=np.float32)[:, None] + y0
            # what lands on a pixel depends on the depth of what lands there: two rounds settle it
            z = d[ys.astype(np.int32) * sw + xs.astype(np.int32)]
            for _ in range(2):
                ix = np.clip(xs + cx * z, 0, sw - 1.001).astype(np.int32)
                iy = np.clip(ys + cy * z, 0, sh - 1.001).astype(np.int32)
                z = 0.5 * (z + d[iy * sw + ix])
            px = np.clip(xs + cx * z, 0, sw - 1.001)
            py = np.clip(ys + cy * z, 0, sh - 1.001)
            ix, iy = px.astype(np.int32), py.astype(np.int32)
            fx, fy = (px - ix)[..., None], (py - iy)[..., None]
            at = iy * sw + ix
            upper = flat[at] * (1 - fx) + flat[at + 1] * fx
            lower = flat[at + sw] * (1 - fx) + flat[at + sw + 1] * fx
            out[top : top + BAND] = (upper * (1 - fy) + lower * fy + 0.5).astype(np.uint8)
        yield out.tobytes()


def render_living(
    src: Path, model: Path, cache_dir: Path, key: str, nice: int = 10, stop: Callable[[], bool] | None = None
) -> Rendition:
    im = r.filled_picture(Path(src), (round(r.W * OVER), round(r.H * OVER)))
    try:
        depth = estimate_depth(im, model)
    except Exception as e:
        raise r.RenderError(f"the depth model failed: {e}") from e
    make = partial(frames, im, depth, LOOP_S * FPS, stop)
    return r.render_frames(make, FPS, Path(cache_dir), key, nice)
