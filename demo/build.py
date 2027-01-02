"""Builds the demo page: python demo/build.py <out> [folder with the unpacked npm packages for reading photos]."""

import base64
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
PAGES = HERE.parent / "src/chairframe/static/family"
TITLES = {"wall": "Wall", "phone": "Phone", "tv": "TV", "eink": "E-ink"}


def main(out: Path, npm: Path | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    names = ("index.html", "page.css", "page.js", "status.js", "bridge.js")
    for f in (*(HERE / x for x in names), *HERE.glob("server*.js")):
        shutil.copy(f, out / f.name)
    for f in (*PAGES.glob("*.js"), *PAGES.glob("*.css"), *HERE.glob("*.jpg")):
        shutil.copy(f, out / f.name)
    shutil.copytree(PAGES / "fonts", out / "fonts", dirs_exist_ok=True)
    page = re.sub(r"\?v=\{\{VERSION\}\}", "", (PAGES / "index.html").read_text()).replace("/family/static/", "")
    page = page.replace('<script src="api.js">', '<script src="bridge.js"></script>\n<script src="api.js">')
    for screen, title in TITLES.items():
        own = page.replace('<html lang="en">', f'<html lang="en" data-screen="{screen}">')
        (out / f"{screen}.html").write_text(own.replace("Family calendar</title>", f"{title}: family calendar</title>"))
    if npm:
        ocr = out / "ocr"
        ocr.mkdir(exist_ok=True)
        dist = next(npm.glob("x-tesseract.js-7*")) / "package/dist"
        shutil.copy(dist / "tesseract.min.js", ocr)
        shutil.copy(dist / "worker.min.js", ocr)
        shutil.copy(HERE / "ocr-worker.js", ocr / "worker.js")
        shutil.copy(npm / "core7/package/tesseract-core-simd-lstm.wasm.js", ocr / "core.js")
        for lang in ("nor", "eng"):
            data = next(npm.glob(f"x-tesseract.js-data-{lang}*")) / f"package/4.0.0_best_int/{lang}.traineddata.gz"
            text = json.dumps(base64.b64encode(data.read_bytes()).decode())
            (ocr / f"{lang}.js").write_text(f"self.OCR=self.OCR||{{}};OCR.{lang}={text};\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else None)
