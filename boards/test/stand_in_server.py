"""A stand-in for ChairFrame that speaks docs/boards-protocol.md, to try a board (or a simulated one) against.

    uv run boards/test/stand_in_server.py --port 8090

It writes one line per question. `POST /act?answer=503&sleep=600` changes what it answers from then on:
answer = page (the default), cut (a picture that stops half way), silent, nosleep, or a status such as 503.
`POST /act?page=2` puts up another page.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from PIL import Image, ImageDraw, ImageFont

ACT = {"answer": "page", "sleep": "86123", "page": "1"}  # what to answer; changed by POST /act
# The palette's numbers are the panel's own; 4 is not used
INKS = [(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 0), (0, 0, 255), (0, 255, 0)]
NAMES = {0: "black", 1: "white", 2: "yellow", 3: "red", 5: "blue", 6: "green"}


def picture(size: tuple[int, int], page: int) -> bytes:
    """A page that shows at a glance whether inks, edges and direction are right."""
    w, h = size
    im = Image.new("P", size, 1)
    im.putpalette([v for ink in INKS for v in ink])
    d = ImageDraw.Draw(im)
    d.fontmode = "1"
    for i, (number, name) in enumerate(NAMES.items()):
        y = h // 4 + i * h // 10
        d.rectangle([w // 10, y, w // 2, y + h // 10 - 1], fill=number)
        d.text((w // 2 + w // 40, y), name, fill=0, font=ImageFont.load_default(h // 18))
    d.rectangle([0, 0, w - 1, h - 1], outline=3)  # the outermost pixels
    d.rectangle([4, 4, w // 12, w // 12], fill=5)  # blue is top left
    d.rectangle([w - w // 12, h - w // 12, w - 5, h - 5], fill=6)  # green is bottom right
    d.text((w // 8, h // 30), f"Page {page}", fill=0, font=ImageFont.load_default(h // 9))
    for x in range(w // 10, w - w // 10):  # single pixels
        d.point((x, h - h // 12), fill=x % 2)
    out = io.BytesIO()
    im.save(out, "PNG", bits=4)
    return out.getvalue()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, status: int, body: bytes = b"", kind: str = "application/json", **headers: str) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        if status != 304:
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        ACT.update(parse_qsl(urlsplit(self.path).query))
        self.reply(200, json.dumps(ACT).encode())

    def do_GET(self):
        url = urlsplit(self.path)
        ask = dict(parse_qsl(url.query))
        known = self.headers.get("If-None-Match")
        answer, sleep = ACT["answer"], ACT["sleep"]
        if url.path != "/api/page" or not {"device", "size"} <= ask.keys():
            return self.reply(422 if url.path == "/api/page" else 404, b'{"detail": "?"}')
        body = picture(tuple(int(n) for n in ask["size"].split("x")), int(ACT["page"]))
        etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
        if answer == "page" and known == etag:
            answer = "304"
        print(json.dumps({"ask": ask, "etag": known, "answer": answer, "bytes": len(body)}), flush=True)
        more = {"X_Sleep_Seconds": sleep, "ETag": etag, "X_Page_Day": "2026-12-29"}
        if answer == "silent":
            time.sleep(40)
            self.close_connection = True
        elif answer == "nosleep":
            del more["X_Sleep_Seconds"]
            self.reply(200, body, "image/png", **more)
        elif answer == "cut":
            self.send_response(200)
            for name, value in (*more.items(), ("Content_Length", str(len(body)))):
                self.send_header(name.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(body[: len(body) // 2])
            self.close_connection = True
        elif answer == "page":
            self.reply(200, body, "image/png", **more)
        elif answer == "304":
            self.reply(304, X_Sleep_Seconds=sleep)
        else:
            self.reply(int(answer), b'{"detail": "as asked"}', X_Sleep_Seconds=sleep)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--host", default="0.0.0.0")
    options = parser.parse_args()
    ThreadingHTTPServer((options.host, options.port), Handler).serve_forever()
