"""Build a self-contained GitHub Pages site from an explicit public allowlist."""

import argparse
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
PUBLIC_FILES = ("index.html", "style.css", "app.js", "dashboard.py", "settings.json")
VERSION = "0.28.3"
CDN = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full"
RUNTIME_FILES = {
    "pyodide.mjs": "635a6da3218fe4e5668da595acfe8b5ce77453d597d602f19a423dd250653441",
    "pyodide.asm.js": "b22e5831eade9ff10e6fe2c811c68688cd91f10154377b4f80debcf5bafa1e56",
    "pyodide.asm.wasm": "5effb6a1a6cc4a1a85bec4622701aa797c031e1de923cbbaf2ad47abdc4ab325",
    "python_stdlib.zip": "71fee17f88a6260ec8c9c7c063533ee59c021fdc88a1ce76247378d3c4a35f4c",
    "pyodide-lock.json": "f6e6f42f451f42affbbcddb00e8c9a3278dcbf399f57aab9f3f568839a7ff4a6",
    "LICENSE": "1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5",
}


def download_runtime(destination):
    for name, digest in RUNTIME_FILES.items():
        url = f"{CDN}/{name}"
        if name == "LICENSE":
            url = f"https://cdn.jsdelivr.net/gh/pyodide/pyodide@{VERSION}/LICENSE"
        with urlopen(url, timeout=60) as response:
            data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch: {url}")
        (destination / name).write_bytes(data)


def build(output):
    if output.exists():
        raise FileExistsError(f"Build destination already exists: {output}")
    with TemporaryDirectory() as temp:
        staging = Path(temp)
        runtime = staging / "pyodide"
        runtime.mkdir()
        download_runtime(runtime)
        for name in PUBLIC_FILES:
            copyfile(ROOT / name, staging / name)
        copyfile(ROOT / "browser_backend.js", staging / "backend.js")
        (staging / ".nojekyll").touch()
        output.mkdir()
        (output / "pyodide").mkdir()
        for file in staging.rglob("*"):
            if file.is_file():
                copyfile(file, output / file.relative_to(staging))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="new output directory")
    args = parser.parse_args()
    try:
        build(args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Pages build failed: {error}\n")
    print(f"Pages site built: {args.output}")
