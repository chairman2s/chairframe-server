"""A Nordic landscape cut in wood, for mornings without a photograph. Season and weather decide the colours, the sky
and what falls from it; the date decides the place, so every day has its own and keeps it."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
from PIL import Image

from ..weathercard import Weather
from .cut import F32, Block, curve, gouge, scatter, stroke
from .model import Inks

SNOWY = ("snowy", "snowy-rainy")
STORMY = ("lightning", "lightning-rainy", "pouring", "hail", "exceptional")


@dataclass(frozen=True, slots=True)
class Mood:
    season: str  # winter, spring, summer, autumn
    sky: str  # clear, clouds, grey, storm, fog, snow
    night: bool = False
    falling: str = ""  # rain, pouring, snow, sleet, hail
    wind: bool = False
    bolt: bool = False
    snow: bool = False  # on the ground


def season(day: date) -> str:
    """As it looks in southern Norway."""
    n = (day.month, day.day)
    if n < (3, 20) or n >= (12, 1):
        return "winter"
    return "spring" if n < (6, 1) else "summer" if n < (9, 10) else "autumn"


def mood(weather: Weather | None, day: date) -> Mood:
    s = season(day)
    if weather is None:
        return Mood(s, "clear" if day.toordinal() % 3 else "clouds", snow=s == "winter")
    c = weather.condition
    sky = {"sunny": "clear", "clear-night": "clear", "partlycloudy": "clouds", "windy": "clouds", "fog": "fog"}.get(
        c, "grey"
    )
    if c in STORMY:
        sky = "storm"
    elif c in SNOWY:
        sky = "snow"
    falling = {
        "rainy": "rain",
        "lightning-rainy": "pouring",
        "pouring": "pouring",
        "snowy": "snow",
        "snowy-rainy": "sleet",
        "hail": "hail",
    }.get(c, "")
    snow = (s == "winter" and (weather.temperature < 7 or c in SNOWY)) or c == "snowy"
    return Mood(
        s, sky, not weather.daytime or c == "clear-night", falling, c.startswith("windy"), "lightning" in c, snow
    )


def landscape(weather: Weather | None, day: date, size: tuple[int, int], inks: Inks) -> Image.Image:
    return Scene(mood(weather, day), day.toordinal(), size, inks).cut()


class Scene:
    def __init__(self, m: Mood, seed: int, size: tuple[int, int], inks: Inks, place: str | None = None) -> None:
        self.m = m
        self.w, self.h = w, h = size
        self.u = math.sqrt(w * h) / 100  # sizes of things
        self.b = Block(w, h, inks, seed, pitch=max(4.0, self.u * 0.95))
        self.rng = np.random.default_rng(seed * 7 + 1)
        self.place = place or ("fjord", "lake", "fell", "coast")[(seed * 5 + seed // 4) % 4]
        self.flip = bool(self.rng.random() < 0.5)
        self.fine = max(1.4, self.u * 0.3)  # width of an outline

    def r(self, a: float, b: float) -> float:
        return float(self.rng.uniform(a, b))

    # ---- the picture, from the back to the front ----

    def cut(self) -> Image.Image:
        b, m, w, h = self.b, self.m, self.w, self.h
        horizon = h * {"fjord": 0.6, "lake": 0.56, "fell": 0.6, "coast": 0.6}[self.place]
        if w > 1.9 * h:
            horizon += 0.03 * h
        self.horizon = horizon
        self.light = (w * self.r(0.26, 0.42), h * (self.r(0.16, 0.26) if m.season != "winter" else self.r(0.24, 0.34)))
        self.sky()
        if self.place == "coast":
            self.mountain(horizon, h * 0.13, far=True, rough=0.5)
            self.water(horizon, h)
            self.skerry()
        elif self.place == "fjord":
            self.mountain(horizon, h * 0.3, far=True, rough=0.9)
            self.mountain(horizon, h * 0.44, far=False, rough=1.0, side=1)
            self.water(horizon, h)
            self.boat(w * self.r(0.3, 0.45), horizon + (h - horizon) * 0.36, self.u * 11)
            shore = self.hill(h * 0.87, h * 0.1, side=1)
            self.house(w * 0.7, shore, self.u * 15)
        elif self.place == "lake":
            self.mountain(horizon, h * 0.2, far=True, rough=0.35)
            self.wood(horizon, h * 0.11)
            self.water(horizon, h)
            shore = self.hill(h * 0.8, h * 0.08, side=1)
            self.house(w * 0.68, shore, self.u * 17)
        else:
            self.mountain(horizon, h * 0.42, far=True, rough=1.0)
            self.hill(horizon + h * 0.0, h * 0.06, far=True)
            self.wood(horizon + h * 0.03, h * 0.09, part=0.55)
            shore = self.hill(h * 0.7, h * 0.07, side=1)
            self.house(w * 0.66, shore, self.u * 17)
            self.fence(shore)
        if self.place != "coast":
            near = self.hill(h * 0.93, h * 0.08, side=-1)
            x = w * self.r(0.1, 0.17)
            tall = min(h * self.r(0.62, 0.74), w * 0.75)
            if self.rng.random() < 0.55:
                self.spruce(x, near(x) + self.u, tall)
                self.spruce(x + tall * 0.27, near(x + tall * 0.27) + self.u, tall * 0.6)
            else:
                self.birch(x + self.u * 4, near(x) + self.u, tall)
            self.tufts(near)
        if m.sky == "fog":
            self.fog(h * 0.42, h * 0.95, 0.5)
        self.fall()
        im = b.print(wobble=min(0.9, self.u * 0.13))
        return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if self.flip else im

    # ---- sky ----

    def sky(self) -> None:
        b, m, u = self.b, self.m, self.u
        x, y = self.light
        horizon = self.horizon
        dist = np.hypot(b.x - x, b.y - y)
        high = np.clip(1 - b.y / horizon, 0, 1)
        everywhere = np.ones_like(b.a, bool)
        r = u * (6.5 if m.night else 7.5)
        if m.night:
            b.put(everywhere, "black")
            if m.sky in ("clear", "clouds"):
                rings = np.clip(0.62 - dist / (u * 62), 0, 0.6)
                b.mark(b.lines(rings, dist, wobble=0.25), "blue" if b.colour else "white")
                b.put(b.lines(np.clip(0.5 - dist / (u * 26), 0, 0.5), dist, wobble=0.2), "white")
                self.stars()
                if m.season == "winter" and m.sky == "clear":
                    self.aurora()
                b.draw("black", round_=[(x, y, r * 1.22)])
                b.draw("yellow", round_=[(x, y, r)])
                b.put(
                    b.shape(round_=[(x, y, r)])
                    & ~b.shape(round_=[(x - r * 0.35, y - r * 0.3, r * 1.08)])
                    & b.lines(0.5, dist, pitch=max(3.2, u * 0.7), wobble=0.1),
                    "black",
                )
            else:
                b.put(
                    b.lines(np.clip(0.2 + 0.25 * b.noise(u * 14, 3), 0.05, 0.5), b.y + u * 5 * b.noise(u * 18, 2.5)),
                    "white",
                )
        elif m.sky in ("clear", "clouds"):
            deep = np.clip(0.12 + (dist - r * 1.6) / (u * 95), 0, 0.72) * (0.35 + 0.75 * high)
            b.mark(b.lines(deep, dist, wobble=0.25), "blue")
            warm = np.clip(0.62 - (dist - r) / (u * 26), 0, 0.6)
            glow = b.lines(warm, dist, wobble=0.2)
            if b.colour:
                b.put(glow & (dist < u * 24), "yellow")
            rays = 28
            for i in range(rays):
                a = 2 * math.pi * i / rays
                long = r * (2.5 if i % 2 else 1.95)
                b.draw(
                    "yellow" if b.colour else "black",
                    gouge(
                        x + math.cos(a) * (r * 1.25 + long) / 2,
                        y + math.sin(a) * (r * 1.25 + long) / 2,
                        long - r * 1.25,
                        r * 0.17,
                        a + math.pi,
                    ),
                )
            b.draw("black", round_=[(x, y, r + self.fine)])
            b.draw("yellow", round_=[(x, y, r)])
        elif m.sky == "grey":
            wave = b.y + u * 4 * b.noise(u * 20, 3)
            deep = np.clip(0.36 + 0.3 * b.noise(u * 13, 3.2) + 0.12 * high, 0.05, 0.75)
            b.mark(b.lines(deep, wave), "blue" if b.colour else "black")
            b.put(b.lines(np.clip(deep - 0.42, 0, 0.5), wave, wobble=0.35), "black")
        elif m.sky == "snow":
            b.put(everywhere, "blue" if b.colour else "dark" if b.inks == Inks.GREY4 else "black")
            soft = np.clip(0.1 + 0.55 * (1 - high) + 0.2 * b.noise(u * 14, 3), 0.02, 0.8)
            b.put(b.lines(soft, b.y + u * 3 * b.noise(u * 20, 3)), "white")
        elif m.sky == "storm":
            b.put(everywhere, "black")
            wave = b.y + u * 9 * b.noise(u * 22, 1.8)
            light = np.clip(0.16 + 0.36 * b.noise(u * 12, 2.4) + 0.42 * (1 - high) ** 2, 0, 0.75)
            b.put(b.lines(light, wave), "white")
            if b.colour:
                b.put(b.lines(np.clip(light - 0.12, 0, 0.5), wave + b.pitch * 0.5) & (b.a == 1), "blue")
            if m.bolt:
                self.bolt()
        elif m.sky == "fog":
            soft = np.clip(0.42 * (1 - dist / (u * 75)), 0, 0.4) * (dist > r * 1.5)
            b.mark(
                b.lines(
                    np.maximum(soft, 0.16 + 0.12 * b.noise(u * 12, 4)) * (dist > r * 1.35),
                    b.y + u * 2 * b.noise(u * 20, 4),
                ),
                "blue",
            )
            b.draw("yellow" if b.colour else "white", round_=[(x, y, r)])
        if m.sky == "clouds" or (m.wind and m.sky != "storm"):
            self.clouds(5 if m.wind else 3)

    def stars(self) -> None:
        b, u = self.b, self.u
        for x, y in scatter(self.rng, (0, 0, self.w, self.horizon * 0.9), (u * 9, u * 8)):
            if math.hypot(x - self.light[0], y - self.light[1]) < u * 15 or self.rng.random() < 0.25:
                continue
            q = u * (0.9 if self.rng.random() < 0.85 else 1.9)
            q = max(q, 1.5)
            b.draw(
                "white",
                [
                    (x - q, y),
                    (x - q * 0.25, y - q * 0.25),
                    (x, y - q),
                    (x + q * 0.25, y - q * 0.25),
                    (x + q, y),
                    (x + q * 0.25, y + q * 0.25),
                    (x, y + q),
                    (x - q * 0.25, y + q * 0.25),
                ],
            )

    def aurora(self) -> None:
        """Curtains of green light, cut upwards from a winding edge."""
        b, u, w = self.b, self.u, self.w
        for j in range(2):
            y0 = self.horizon * (0.5 + 0.2 * j)
            swing, turn = u * self.r(5, 9), self.r(0, 6)
            x = w * 0.3 if j else -u * 3
            while x < w * (1.02 if j else 0.95):
                t = x / w
                foot = y0 + swing * math.sin(turn + t * 7) - u * 14 * t
                long = u * (17 + 7 * math.sin(turn * 2 + t * 19) + self.r(-3, 3))
                lean = 0.18 * math.cos(turn + t * 7)
                b.mark(
                    b.shape(gouge(x + lean * long / 2, foot - long / 2, long, u * 1.25, -math.pi / 2 + lean)),
                    "green" if b.colour else "white",
                )
                x += u * (1.75 + 0.5 * math.cos(turn + t * 7))

    def bolt(self) -> None:
        b, u = self.b, self.u
        x, y = self.w * self.r(0.3, 0.55), -u
        path = [(x, y)]
        side = 1
        while y < self.horizon * 0.98:
            y += u * self.r(5, 9)
            x += side * u * self.r(2, 6)
            side = -side if self.rng.random() < 0.75 else side
            path.append((x, min(y, self.horizon)))
        twigs = [
            [p, (p[0] + s * u * 7, p[1] + u * 7), (p[0] + s * u * 6, p[1] + u * 14)]
            for p, s in ((path[len(path) // 3], 1), (path[len(path) // 2], -1))
        ]
        for grow, name in ((u * 1.7, "black"), (0, "yellow")):
            b.draw(name, stroke(path, u * 1.9 + grow, (1, 0.3)), *[stroke(t, u * 1.1 + grow, (1, 0)) for t in twigs])

    def clouds(self, count: int) -> None:
        b, u, w = self.b, self.u, self.w
        dark = self.m.night
        for i in range(count):
            wide = u * self.r(26, 42)
            x = w * ((i + self.r(0.2, 0.8)) / count) - wide * 0.4
            y = self.horizon * self.r(0.16, 0.6)
            n = 5
            puffs = [
                (
                    x + wide * (0.12 + 0.76 * k / (n - 1)),
                    y - wide * self.r(0.0, 0.07) * math.sin(math.pi * k / (n - 1)) * 1.8,
                    wide * (0.07 + 0.075 * math.sin(math.pi * (k + 0.5) / n) * self.r(0.8, 1.3)),
                )
                for k in range(n)
            ]
            foot = y + wide * 0.045

            def body(grow, dx=0.0, dy=0.0, puffs=puffs, foot=foot, x=x, y=y, wide=wide) -> np.ndarray:
                flat = curve((x - wide * 0.06, foot), (x + wide * 0.5, foot + u * 0.6), (x + wide * 1.08, foot), n=8)
                low = [(a + dx, c + grow + dy) for a, c in flat]
                top = [(x + wide * 0.9 + dx, y - wide * 0.02 + dy), (x + wide * 0.1 + dx, y - wide * 0.02 + dy)]
                return b.shape([*low, *top], round_=[(a + dx, c + dy, q + grow) for a, c, q in puffs]) & (
                    b.y < foot + u * 0.6 + grow + dy
                )

            whole = body(0)
            b.put(body(self.fine) | body(self.fine, self.fine * 0.6, self.fine * 0.6), "black")
            b.put(whole, "white")
            under = whole & ~body(0, -wide * 0.025, -wide * 0.05)
            b.put(under & b.lines(0.55, wobble=0.2), "black" if not dark else "blue")

    # ---- land ----

    def ridge(self, base: float, height: float, rough: float, side: int = 0) -> np.ndarray:
        """The skyline as a height for every column: a few peaks, broken again and again."""
        b, w = self.b, self.w
        n = b.a.shape[1]
        points = [self.r(0.2, 0.8) for _ in range(max(3, round(w / (self.u * 34))) + 1)]
        if side:  # one flank high, the other open
            points = [p * (0.15 + 1.05 * (i / (len(points) - 1)) ** 1.1) for i, p in enumerate(points)]
        line = np.array(points)
        amp = 0.34 * rough
        while len(line) < n:
            middle = (line[1:] + line[:-1]) / 2 + self.rng.normal(0, amp, len(line) - 1) * 0.7
            line = np.insert(line, range(1, len(line)), middle)
            amp *= 0.5
        line = np.interp(np.linspace(0, 1, n), np.linspace(0, 1, len(line)), line)
        low, top = line.min(), line.max()
        line = (line - low) / (top - low) if not side else line / top
        return (base - height * (0.22 * (not side) + (0.78 if not side else 1) * np.maximum(line, 0))).astype(F32)

    def mountain(self, base: float, height: float, far: bool, rough: float, side: int = 0) -> None:
        b, m, u = self.b, self.m, self.u
        top = self.ridge(base, height, rough, side)
        depth = b.y - top[None, :]
        body = (depth > 0) & (b.y < base + 1)
        # which way each part leans: looked up on the skyline above, a little to the side
        lean = 0.55 * b.noise(u * 13) + 0.12 * b.noise(u * 4)
        at = ((b.x + depth * lean) * b.k).astype(np.int32).clip(0, len(top) - 1)
        fall = []
        for wide in (1.2, 5):
            reach = max(2, int(u * wide * b.k))
            soft = np.convolve(np.pad(top, reach, mode="edge"), np.ones(2 * reach + 1) / (2 * reach + 1), mode="valid")
            fall.append(np.gradient(soft, 1 / b.k).astype(F32))
        t = np.clip(depth / (u * 11), 0, 1)
        slope = fall[0][at] * (1 - t) + fall[1][at] * t * 1.6 + 0.16 * b.noise(u * 3.2)
        shade = body & (slope > 0.06)
        lit = body & ~shade
        left, right = (b.x * 0.86 + b.y * 0.5), (b.x * 0.8 - b.y * 0.6)
        dim = m.night or m.sky in ("storm",)
        dark = "black" if (dim or not far or not b.colour) else "blue"
        cold = m.snow or m.season == "spring"
        low = np.clip(depth / height, 0, 1.0)
        if dim and far and b.colour:
            dark = "blue" if m.sky != "storm" else "black"
        b.put(body, "white")
        if cold or far:
            b.mark(lit & b.lines(np.clip(low * 0.5 - 0.02 + (0.15 if dim else 0), 0, 0.6), left, wobble=0.5), dark)
        else:  # green or burning slopes below bare rock
            leaf = {"summer": "green", "autumn": "red"}.get(m.season, "green")
            edge = 0.18 if leaf == "green" else 0.42
            b.put(lit & (low > edge + 0.14 * b.noise(u * 5)) & (b.lines(0.62, left) if leaf == "red" else True), leaf)
            b.put(lit & b.lines(np.clip(0.18 + low * 0.35, 0, 0.6), left, wobble=0.5), "black")
        b.mark(shade, dark)
        b.put(shade & b.lines(np.clip(0.36 - 0.3 * low, 0.04, 0.4), right, wobble=0.5), "white")
        b.mark((depth > -self.fine * 0.2) & (depth < self.fine) & (b.y < base), dark)
        if m.sky == "fog" or (far and m.sky in ("grey", "snow")):
            veil = np.clip((b.y - (base - height * (0.75 if m.sky == "fog" else 0.35))) / (height * 0.7), 0, 0.85)
            b.put(body & b.lines(veil, pitch=b.pitch * 1.1), "white")

    def hill(self, y: float, swell: float, side: int = 0, far: bool = False):
        """Ground with a soft skyline; gives back its height at x."""
        b, m, u, w = self.b, self.m, self.u, self.w
        p, q = self.r(0, 6), self.r(0.8, 1.3)

        def top(x: float) -> float:
            t = x / w
            v = 0.5 * math.sin(p + t * 4.5 * q) + 0.2 * math.sin(p * 2 + t * 11)
            tilt = side * (0.5 - t) * 2.4
            return y + swell * (v + tilt)

        line = np.array([top(v) for v in np.linspace(0, w, 80)])
        line = np.interp(b.x[0], np.linspace(0, w, 80), line).astype(F32)
        depth = b.y - line[None, :]
        body = depth > 0
        rows = depth * 0.8 + u * 1.2 * b.noise(u * 12, 2.5)
        grain = b.noise(u * 7, 3)
        if m.snow:
            b.put(body, "white")
            b.mark(
                body & b.lines(np.clip(0.16 + 0.36 * grain + depth / (u * 90), 0, 0.5), rows, pitch=b.pitch * 1.25),
                "blue" if b.colour else "black",
            )
        else:
            base = {"spring": "green", "summer": "green", "autumn": "yellow", "winter": "yellow"}[m.season]
            if m.night and b.colour:
                base = "blue"
            if b.inks == Inks.BW:
                b.put(body, "white")
                b.put(
                    body & b.lines(np.clip(0.42 + 0.3 * grain + 0.1 * (m.night or m.sky == "storm"), 0.08, 0.8), rows),
                    "black",
                )
            else:
                b.put(body, base)
                if m.season == "autumn" and not m.night:
                    b.mark(
                        body & b.lines(np.clip(0.1 + 0.4 * b.noise(u * 9, 2), 0, 0.6), rows, pitch=b.pitch * 1.3), "red"
                    )
                elif not m.night:
                    b.put(
                        body & b.lines(np.clip(0.02 + 0.42 * b.noise(u * 8, 3), 0, 0.5), rows + b.pitch / 2), "yellow"
                    )
                b.put(body & b.lines(np.clip(0.2 + 0.34 * grain + depth / (u * 110), 0, 0.7), rows), "black")
        b.put((depth > 0) & (depth < self.fine * (0.8 if far else 1.3)), "black")
        return top

    def water(self, y0: float, y1: float) -> None:
        """Level cuts, closer together the farther away; the light lies on it as a broken path."""
        b, m, u = self.b, self.m, self.u
        body = (b.y >= y0) & (b.y < y1)
        depth = np.maximum(b.y - y0, 0)
        c = u * 16
        rows = b.pitch * (c / b.pitch) * np.log1p(depth / c) * 1.15 + u * 0.35 * b.noise(u * 5, 5)
        choppy = 0.16 if m.wind or m.sky == "storm" else 0.0
        if choppy:
            rows = rows + u * 1.5 * b.noise(u * 7, 1.6)
        broken = b.noise(u * 2.2, 7)
        far = np.exp(-depth / (u * 5))
        if m.night or m.sky == "storm":
            b.put(body, "black")
            b.mark(body & b.lines(np.clip(0.3 + 0.4 * broken, 0, 0.6), rows), "blue" if b.colour else "white")
            b.put(
                body & b.lines(np.clip(0.02 + choppy + 0.42 * b.noise(u * 2.6, 6), 0, 0.5), rows + b.pitch / 2), "white"
            )
        else:
            b.put(body, "white")
            b.mark(body & b.lines(np.clip(0.5 + 0.42 * broken + 0.25 * far, 0.05, 0.93), rows), "blue")
            b.put(
                body
                & b.lines(np.clip(-0.12 + choppy + 0.4 * b.noise(u * 3, 6) + 0.45 * far, 0, 0.7), rows + b.pitch * 0.3),
                "black",
            )
        if m.sky in ("clear", "clouds"):
            wide = u * 3.4 + depth * 0.1
            path = body & (np.abs(b.x - self.light[0]) < wide * (0.75 + 0.7 * b.noise(u * 1.8, 2)))
            b.put(path, "black" if m.night else "white")
            b.put(path & b.lines(0.55, rows), "yellow" if b.colour else "white")
        b.put(body & (depth < self.fine * 0.8), "black")

    def skerry(self) -> None:
        """Rocks by the open sea, with a lighthouse."""
        b, m, u, w, h = self.b, self.m, self.u, self.w, self.h
        x = w * self.r(0.66, 0.74)
        top = self.horizon + u * self.r(3, 6)
        half = min(w * 0.3, u * 36)
        line = [
            (x - half * 1.15, h + 9),
            (x - half, h * 0.93),
            (x - half * 0.7, top + (h - top) * 0.52),
            (x - half * 0.42, top + u * 7),
            (x - half * 0.15, top + u),
            (x + half * 0.2, top),
            (x + half * 0.5, top + u * 5),
            (x + half * 0.8, top + u * 9),
            (x + half * 1.25, h * 0.9),
            (x + half * 1.5, h + 9),
        ]
        rock = b.shape([(a + self.r(-1, 1) * u, c + self.r(-0.6, 0.6) * u) for a, c in line])
        edge = b.shape([(a + math.copysign(self.fine, a - x), c - self.fine) for a, c in line])
        b.put(edge, "black")
        b.put(rock, "black")
        cuts = b.lines(
            np.clip(0.45 - (b.x - x) / (half * 2.2) + 0.35 * b.noise(u * 5), 0, 0.8),
            b.x * 0.5 + b.y * 0.87 + u * 2 * b.noise(u * 9),
        )
        b.put(rock & cuts, "white")
        if b.colour and not m.night and not m.snow:
            b.put(rock & cuts & (b.noise(u * 6) > 0.35), "yellow" if m.season == "autumn" else "green")
        self.lighthouse(x + half * 0.1, top + u * 1.5, min(h * 0.42, u * 40))
        for _ in range(3):  # small rocks and foam
            a, c = x - half * self.r(1.25, 1.9), h * self.r(0.8, 0.95)
            q = u * self.r(4, 8)
            b.draw("black", [(a - q, c), (a - q * 0.4, c - q * 0.42), (a + q * 0.3, c - q * 0.5), (a + q, c)])
            b.draw(
                "white",
                gouge(a - q * 0.2, c - q * 0.28, q * 0.8, q * 0.1, -0.5),
                stroke(curve((a - q * 1.6, c), (a, c + q * 0.12), (a + q * 1.6, c)), u),
            )
        if m.wind or m.sky == "storm":
            for _ in range(5):
                a, c = self.r(0, x - half * 0.4), self.horizon + (h - self.horizon) * self.r(0.25, 0.95)
                q = u * 9 * (c - self.horizon) / (h - self.horizon) + u * 3
                b.draw(
                    "black",
                    stroke(
                        curve(
                            (a - q, c + q * 0.22),
                            (a - q * 0.2, c - q * 0.2),
                            (a + q * 0.5, c - q * 0.28),
                            (a + q * 0.62, c),
                        ),
                        q * 0.26,
                    ),
                )
                b.draw(
                    "white",
                    stroke(
                        curve(
                            (a - q, c + q * 0.1),
                            (a - q * 0.2, c - q * 0.32),
                            (a + q * 0.5, c - q * 0.4),
                            (a + q * 0.75, c - q * 0.05),
                        ),
                        q * 0.18,
                    ),
                )
        if m.season in ("spring", "summer") and m.sky not in ("storm", "snow") and not m.night:
            self.gulls()

    def gulls(self) -> None:
        b, u = self.b, self.u
        for i in range(4):
            x, y = (
                self.w * (0.4 + 0.12 * i + self.r(0, 0.07)),
                self.horizon * (0.2 + 0.13 * ((i * 3) % 4) + self.r(0, 0.08)),
            )
            q = u * self.r(2.2, 4.0)
            wing = [
                curve((x - q, y - q * 0.3), (x - q * 0.45, y - q * 0.5), (x, y)),
                curve((x, y), (x + q * 0.5, y - q * 0.55), (x + q * 1.1, y - q * 0.2)),
            ]
            b.draw("black", *[stroke(p, max(1.6, q * 0.24)) for p in wing])

    def fence(self, top) -> None:
        """A skigard: slanting rails between pairs of stakes."""
        b, u, w = self.b, self.u, self.w
        rails, stakes = [], []
        for x in np.arange(-u * 6, w * 0.62, u * 3.6):
            y = top(max(0.0, float(x))) + u * 5.5
            rails.append(stroke([(x - u * 5, y + u * 0.6), (x + u * 5.2, y - u * 4.4)], u * 0.72))
            if int(x / (u * 3.6)) % 2 == 0:
                stakes += [
                    stroke([(x + d, y + u * 1.6), (x + d + u * 0.2, y - u * 5.6)], u * 0.62) for d in (0, u * 1.2)
                ]
        b.draw("black", *[[(a, c + u * 0.35) for a, c in r] for r in rails], *stakes)
        b.draw("white", *[[(a - u * 0.1, c - u * 0.1) for a, c in r] for r in rails[::2]] if self.m.snow else [])

    # ---- things ----

    def spruce(self, x: float, base: float, tall: float, light: bool = True) -> None:
        b, m, u = self.b, self.m, self.u
        rng = self.rng
        tiers = max(5, min(17, round(tall / (b.pitch * 2.1))))
        half = tall * 0.2
        left, right, cuts = [], [], []
        for i in range(1, tiers + 1):
            t = i / tiers
            y = base - tall * (1 - 0.94 * t)
            step = tall * 0.94 / tiers
            for side, out in ((-1, left), (1, right)):
                q = half * (t**0.85) * rng.uniform(0.82, 1.12)
                out.append((x + side * (q * 0.42), y - step * 0.12))
                out.append((x + side * q, y + step * rng.uniform(0.3, 0.55)))
                out.append((x + side * q * 0.72, y + step * 0.42))
                if side < 0 or i % 2:
                    cuts.append(
                        gouge(
                            x + side * q * 0.38,
                            y + step * 0.08,
                            q * 0.56,
                            max(1.5, step * (0.36 if side < 0 else 0.24)),
                            math.atan2(step * 0.3, side * q * 0.56),
                        )
                    )
        shape = [(x, base - tall), *right, (x + half * 0.2, base), (x - half * 0.2, base), *left[::-1]]
        b.draw("white", [(a + math.copysign(self.fine * 0.7, a - x), c) for a, c in shape])
        b.draw(
            "black",
            [
                (x - tall * 0.018, base - tall * 0.1),
                (x + tall * 0.018, base - tall * 0.1),
                (x + tall * 0.024, base + u),
                (x - tall * 0.024, base + u),
            ],
            shape,
        )
        if light:
            tint = "white" if m.snow or not b.colour else "blue" if m.night else "green"
            b.draw(tint, *cuts)

    def wood(self, y: float, tall: float, part: float = 1.0) -> None:
        """A far forest: many small spruces along the shore."""
        b, w = self.b, self.w
        step = tall * 0.24
        dark, cuts = [], []
        for x in np.arange(-step, w * part + step, step):
            q = tall * self.r(0.6, 1.1) * (1 if part == 1 else min(1.0, (w * part + step * 4 - x) / (step * 7)))
            half = q * 0.19
            x = float(x) + self.r(-0.3, 0.3) * step
            p = [(x, y - q)]
            for i in range(1, 5):
                p += [(x + half * i / 4, y - q * (1 - i * 0.22)), (x + half * i / 7, y - q * (1.03 - i * 0.22))]
            p += [(x + half, y + 2), (x - half, y + 2)]
            for i in range(4, 0, -1):
                p += [(x - half * i / 7, y - q * (1.03 - i * 0.22)), (x - half * i / 4, y - q * (1 - i * 0.22))]
            dark.append(p)
            cuts += [gouge(x - half * 0.4, y - q * v, q * 0.18, max(1.2, q * 0.035), 2.2) for v in (0.7, 0.5, 0.3)]
        b.draw("black", *dark)
        if self.m.snow or not b.colour:
            b.draw("white", *cuts)
        elif not self.m.night:
            b.draw("green", *cuts)

    def birch(self, x: float, base: float, tall: float) -> None:
        b, m, u, rng = self.b, self.m, self.u, self.rng
        thick = tall * 0.045
        lean = tall * self.r(-0.04, 0.08)
        trunk = curve(
            (x, base),
            (x + lean * 0.2, base - tall * 0.35),
            (x + lean, base - tall * 0.7),
            (x + lean * 1.6, base - tall * 0.97),
            n=30,
        )
        twigs: list[tuple[list, float]] = []
        tips: list[tuple[float, float]] = []

        def grow(px: float, py: float, angle: float, long: float, wide: float, left: int) -> None:
            bend = rng.uniform(-0.25, 0.25)
            ex, ey = px + math.cos(angle) * long, py + math.sin(angle) * long
            mx, my = px + math.cos(angle - bend) * long * 0.5, py + math.sin(angle - bend) * long * 0.5
            twigs.append((curve((px, py), (mx, my), (ex, ey), n=8), wide))
            tips.append((ex, ey))
            if left:
                for turn in (-1, 1):
                    grow(
                        ex,
                        ey,
                        angle + turn * rng.uniform(0.25, 0.6) + 0.1 * math.cos(angle),
                        long * rng.uniform(0.6, 0.78),
                        max(wide * 0.62, 1.3),
                        left - 1,
                    )

        for i, t in enumerate(np.linspace(0.34, 0.95, 9)):
            px, py = trunk[int(t * (len(trunk) - 1))]
            side = 1 if i % 2 else -1
            grow(
                px,
                py,
                -math.pi / 2 + side * rng.uniform(0.5, 0.95),
                tall * 0.17 * (1.25 - t * 0.7),
                max(1.6, thick * 0.34),
                2,
            )
        black = [stroke(p, q, (1, 0.35)) for p, q in twigs]
        wide = [[(a, c) for a, c in stroke(trunk, thick + 2 * self.fine, (1.0, 0.08))]]
        leaves = {
            "summer": ("green", "black", 7),
            "spring": ("green", "yellow", 3),
            "autumn": ("yellow", "red", 5),
        }.get(m.season)
        if leaves and not m.snow:
            first, second, many = leaves
            if not b.colour:
                first, second = "black", "white"
            elif m.night:
                first, second = "blue", "black"
            size = u * (1.5 if m.season != "spring" else 1.1)
            spots = [(a + rng.normal(0, u * 2.4), c + rng.normal(0, u * 2.4)) for a, c in tips for _ in range(many)]
            made = [
                gouge(a, c, size * rng.uniform(1.3, 2.2), size * rng.uniform(0.7, 1.05), rng.uniform(0.3, 2.4))
                for a, c in spots
            ]
            if b.colour:  # a dark block under the leaves
                b.draw("black", *[[(p + self.fine * 0.5, q + self.fine * 0.6) for p, q in g] for g in made])
            b.draw("black", *black, *wide)
            b.draw(first, *made[::2], *made[1::4])
            b.draw(second, *made[3::4])
        else:
            b.draw("black", *black, *wide)
            if m.snow:
                b.draw("white", *[stroke([(a, c - q * 0.5) for a, c in p], max(1.2, q * 0.5)) for p, q in twigs[::2]])
        bark = b.shape(stroke(trunk, thick, (1.0, 0.02)))
        b.put(bark, "white")
        b.put(bark & (b.noise(thick * 0.55, 3.2) > 0.42), "black")

    def house(self, x: float, top, wide: float) -> None:
        """A red cottage with white corners, a turf or snowy roof, and smoke when it is cold."""
        b, m, u = self.b, self.m, self.u
        y = max(top(x - wide * 0.5), top(x + wide * 0.75)) + u * 0.8
        tall, gable = wide * 0.36, wide * 0.42
        x0 = x - wide * 0.5
        x1, x2 = x0 + gable, x0 + wide * 1.18
        peak = (x0 + gable / 2, y - tall - gable * 0.62)
        ridge = (x2 - gable * 0.42, peak[1])
        f = self.fine
        front = [(x0, y), (x0, y - tall), peak, (x1, y - tall), (x1, y)]
        long = [(x1, y), (x1, y - tall), (x2, y - tall), (x2, y)]
        roof = [
            (peak[0], peak[1] - f),
            (ridge[0], ridge[1] - f),
            (x2 + wide * 0.05, y - tall + f),
            (x1 + wide * 0.01, y - tall + f),
        ]
        cx = ridge[0] - wide * 0.24
        stack = [
            (cx, peak[1] + u),
            (cx, peak[1] - wide * 0.13),
            (cx + wide * 0.075, peak[1] - wide * 0.13),
            (cx + wide * 0.075, peak[1] + u),
        ]
        if m.season == "winter" or m.snow:
            smoke = curve(
                (cx + wide * 0.04, peak[1] - wide * 0.15),
                (cx + wide * 0.12, peak[1] - wide * 0.4),
                (cx - wide * 0.02, peak[1] - wide * 0.62),
                (cx + wide * (0.5 if m.wind else 0.16), peak[1] - wide * 0.95),
                n=24,
            )
            b.draw("black", stroke(smoke, wide * 0.13 + 2 * f, (0.5, 0)))
            b.draw("white", stroke(smoke, wide * 0.13, (0.45, 0)))
        for p in (front, long, roof, stack):
            b.draw("black", _grown(p, f))
        wall = b.shape(front, long)
        b.mark(wall, "red")
        if b.colour:
            b.put(wall & (b.x > x1) & b.lines(0.34, pitch=max(3.4, wide * 0.05), wobble=0.1), "black")
            b.put(b.shape(front) & b.lines(0.2, angle=90, pitch=max(3.6, wide * 0.055), wobble=0.1), "black")
        b.draw("red" if b.colour else "white", stack)
        cover = b.shape(roof)
        if m.snow:
            b.put(cover, "white")
            b.mark(cover & b.lines(0.2, b.y + 0.3 * b.x, wobble=0.6), "blue" if b.colour else "black")
        else:
            b.put(cover, "black" if b.colour else "white")
            b.put(
                cover & b.lines(0.3, b.x * 0.75 - b.y * 0.66, pitch=max(3.6, wide * 0.07), wobble=0.4),
                "black" if not b.colour else "white" if m.night else "green",
            )
        trim = max(1.6, wide * 0.022)
        b.draw(
            "white",
            *[stroke([(a, y), (a, y - tall)], trim, (1, 1)) for a in (x0 + trim / 2, x1, x2 - trim / 2)],
            stroke([(x0 - trim, y - tall + trim), peak, (x1 + trim * 0.4, y - tall + trim)], trim * 1.2, (1, 1)),
        )
        pane = (
            "white"
            if not b.colour
            else "yellow"
            if (m.night or m.season == "winter" or m.sky in ("storm", "snow", "fog"))
            else "black"
        )
        s = wide * 0.115
        for a, c in (
            (x0 + gable / 2, y - tall * 0.56),
            (x1 + (x2 - x1) * 0.24, y - tall * 0.56),
            (x1 + (x2 - x1) * 0.78, y - tall * 0.56),
        ):
            _box(b, "white", a, c, s + 1.2 * trim, s * 1.15 + 1.2 * trim)
            _box(b, pane, a, c, s, s * 1.15)
            if s > 6:
                _box(b, "white" if pane == "black" else "black", a, c, max(1.1, s * 0.13), s * 1.15)
                _box(b, "white" if pane == "black" else "black", a, c - s * 0.1, s, max(1.1, s * 0.12))
        door = x1 + (x2 - x1) * 0.51
        _box(b, "white", door, y - tall * 0.36, s * 1.05 + trim, tall * 0.72 + trim * 0.4)
        _box(b, "black", door, y - tall * 0.35, s * 1.0, tall * 0.68)
        if m.snow:  # a drift against the wall
            b.draw(
                "white",
                [
                    *curve(
                        (x0 - u * 2, y + u),
                        (x0 + gable * 0.7, y - u * 0.7),
                        (x1 + u * 6, y - u * 0.2),
                        (x2 + u * 2, y + u),
                    ),
                    (x2, y + u * 2),
                    (x0, y + u * 2),
                ],
            )

    def lighthouse(self, x: float, y: float, tall: float) -> None:
        b, m, u, f = self.b, self.m, self.u, self.fine
        foot, neck = tall * 0.115, tall * 0.07
        body = [(x - foot, y), (x - neck, y - tall * 0.72), (x + neck, y - tall * 0.72), (x + foot, y)]
        lamp = y - tall * 0.82
        if m.night or m.sky in ("storm", "fog", "snow", "grey"):  # its beam
            for turn, long in ((math.pi - 0.1, 62), (0.12, 40)):
                c, s = math.cos(turn), math.sin(turn)
                q = u * long
                beam = b.shape(
                    [
                        (x, lamp - u * 0.6),
                        (x + c * q, lamp + s * q - q * 0.13),
                        (x + c * q, lamp + s * q + q * 0.13),
                        (x, lamp + u * 0.6),
                    ]
                )
                reach = np.clip(0.8 - np.hypot(b.x - x, b.y - lamp) / (q * 1.02), 0, 0.7)
                fan = np.arctan2(b.y - lamp, np.abs(b.x - x)) * u * 50
                b.put(
                    beam & b.lines(reach, fan, wobble=0.0),
                    "yellow" if b.colour else "white" if m.night or m.sky == "storm" else "black",
                )
        b.draw("black", _grown(body, f))
        tower = b.draw("white", body)
        bands = ((b.y > y - tall * 0.26) & (b.y < y - tall * 0.08)) | (
            (b.y > y - tall * 0.62) & (b.y < y - tall * 0.44)
        )
        b.put(tower & bands, "red" if b.colour else "black")
        b.put(tower & (b.x > x + foot * 0.25) & b.lines(0.4, pitch=max(3.4, tall * 0.03), wobble=0.1), "black")
        b.draw(
            "black",
            [
                (x - neck * 1.5, y - tall * 0.72),
                (x - neck * 1.5, y - tall * 0.75),
                (x + neck * 1.5, y - tall * 0.75),
                (x + neck * 1.5, y - tall * 0.72),
            ],
            [
                (x - neck * 0.85, y - tall * 0.74),
                (x - neck * 0.85, y - tall * 0.9),
                (x + neck * 0.85, y - tall * 0.9),
                (x + neck * 0.85, y - tall * 0.74),
            ],
            [(x - neck * 1.15, y - tall * 0.89), (x, y - tall * 1.0), (x + neck * 1.15, y - tall * 0.89)],
            round_=[(x, y - tall, max(1.4, neck * 0.18))],
        )
        _box(b, "yellow", x - neck * 0.36, lamp, neck * 0.5, tall * 0.1)
        _box(b, "yellow", x + neck * 0.36, lamp, neck * 0.5, tall * 0.1)

    def boat(self, x: float, y: float, wide: float) -> None:
        """A small boat with a square sail in fair wind, else with bare masts."""
        b, m, u, f = self.b, self.m, self.u, self.fine
        hull = [
            *curve(
                (x - wide * 0.62, y - wide * 0.24),
                (x - wide * 0.34, y - wide * 0.02),
                (x, y + wide * 0.03),
                (x + wide * 0.36, y - wide * 0.02),
                (x + wide * 0.62, y - wide * 0.26),
            ),
            *curve((x + wide * 0.62, y - wide * 0.26), (x, y - wide * 0.1), (x - wide * 0.62, y - wide * 0.24)),
        ]
        mast = wide * 1.15
        b.draw("white", _grown(hull, f))
        b.draw("black", hull, stroke([(x, y - wide * 0.05), (x, y - mast)], max(1.8, wide * 0.045), (1, 1)))
        b.draw(
            "white",
            stroke(
                curve((x - wide * 0.5, y - wide * 0.15), (x, y - wide * 0.03), (x + wide * 0.5, y - wide * 0.16)),
                max(1.1, wide * 0.035),
            ),
        )
        if m.sky != "storm":
            sail = [
                (x - wide * 0.36, y - mast * 0.94),
                (x + wide * 0.36, y - mast * 0.94),
                *curve(
                    (x + wide * 0.36, y - mast * 0.94),
                    (x + wide * 0.5, y - mast * 0.55),
                    (x + wide * 0.4, y - wide * 0.24),
                    n=8,
                ),
                *curve((x + wide * 0.4, y - wide * 0.24), (x, y - wide * 0.17), (x - wide * 0.4, y - wide * 0.24), n=8),
                *curve(
                    (x - wide * 0.4, y - wide * 0.24),
                    (x - wide * 0.26, y - mast * 0.55),
                    (x - wide * 0.36, y - mast * 0.94),
                    n=8,
                ),
            ]
            b.draw("black", _grown(sail, f))
            cloth = b.draw("white", sail)
            b.put(cloth & (np.floor((b.x - x) / (wide * 0.16) + 0.5) % 2 == 0), "red" if b.colour else "black")
        for i in range(3):
            b.draw(
                "black", gouge(x + self.r(-0.2, 0.2) * wide, y + u * (1.6 + 1.7 * i), wide * (1.0 - 0.25 * i), u * 0.7)
            )

    def tufts(self, top) -> None:
        """Grass, flowers or straw at the lower edge."""
        b, m, u, w, h = self.b, self.m, self.u, self.w, self.h
        blades, spots = [], []
        for x in np.arange(0, w, u * 7):
            x = float(x) + self.r(-3, 3) * u
            y = self.r(min(top(x) + u * 5, h - u), h + u * 2)
            for d in (-1.3, -0.7, -0.15, 0.4, 1.0):
                foot, long = x + d * u * 0.9, u * self.r(3, 5.5) * (1.1 - 0.3 * abs(d))
                blades.append(
                    stroke(
                        curve((foot, y), (foot + d * u * 0.5, y - long * 0.6), (foot + d * u * 1.9, y - long), n=8),
                        u * 0.5,
                        (0.9, 0),
                    )
                )
            spots.append((x + u * self.r(-3, 3), y - u * self.r(3.5, 5.5)))
        b.draw("black", *blades)
        if m.season in ("spring", "summer") and not m.snow and not m.night:
            q = max(1.7, u * 0.85)
            b.draw("black", round_=[(x, y, q * 1.5) for x, y in spots])
            tint = "white" if m.season == "spring" or not b.colour else "red"
            b.draw(
                tint,
                round_=[
                    (x + q * 0.7 * math.cos(a), y + q * 0.7 * math.sin(a), q * 0.62)
                    for x, y in spots
                    for a in np.arange(0, 6.2, 1.257)
                ],
            )
            b.draw("yellow" if b.colour else "black", round_=[(x, y, q * 0.42) for x, y in spots])

    # ---- weather in front ----

    def fog(self, y0: float, y1: float, most: float) -> None:
        b, u = self.b, self.u
        t = np.clip((b.y - y0) / (y1 - y0), 0, 1)
        veil = most * np.sin(math.pi * t) * np.clip(0.75 + 0.7 * b.noise(u * 9, 5), 0, 1.2)
        b.put(b.lines(veil, b.y + u * 1.5 * b.noise(u * 16, 4), wobble=0.3), "white")

    def fall(self) -> None:
        b, m, u, w, h = self.b, self.m, self.u, self.w, self.h
        if m.falling in ("rain", "pouring", "sleet"):
            hard = m.falling == "pouring"
            gap = (u * (6.5 if hard else 8), u * (10 if hard else 12))
            slope = 1.9 if hard or m.wind else 1.78
            long = u * (11 if hard else 8)
            drops = b.shape(
                *[
                    gouge(x, y, long * self.r(0.6, 1.1), max(1.5, u * 0.36), slope)
                    for x, y in scatter(self.rng, (0, 0, w, h), gap)
                ]
            )
            if m.sky == "storm" or m.night:
                b.put(drops, "white")
            else:
                n = max(1, round(self.fine * 0.8 * b.k))  # a white edge, so that they show on dark and light
                b.put(drops | np.roll(drops, n, 1) | np.roll(drops, -n, 1), "white")
                b.mark(drops, "blue")
        if m.falling in ("snow", "sleet", "hail"):
            gap = u * (4.6 if m.falling == "snow" else 7)
            spots = scatter(self.rng, (0, 0, w, h), (gap, gap))
            sizes = [max(1.3, u * self.r(0.35, 1.15) * (0.7 if m.falling == "hail" else 1)) for _ in spots]
            b.draw("white", round_=[(x, y, q) for (x, y), q in zip(spots, sizes, strict=True)])
        if m.wind:
            for _ in range(5):
                x, y, q = self.r(0, w * 0.8), self.horizon * self.r(0.1, 0.9), u * self.r(16, 30)
                line = stroke(curve((x, y), (x + q * 0.4, y - u * 1.2), (x + q, y + u * 0.4), n=16), u * 0.9)
                b.draw("white", _grown(line, self.fine * 0.7))
                b.draw("black", line)


def _grown(p, by: float) -> list[tuple[float, float]]:
    """A shape a little larger all round (from its middle)."""
    a = np.asarray(p, float)
    middle = (a.min(0) + a.max(0)) / 2
    half = np.maximum((a.max(0) - a.min(0)) / 2, 1e-6)
    return [tuple(v) for v in middle + (a - middle) * (1 + by / half)]


def _box(b: Block, name: str, x: float, y: float, w: float, h: float) -> None:
    b.draw(name, [(x - w / 2, y - h / 2), (x + w / 2, y - h / 2), (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)])
