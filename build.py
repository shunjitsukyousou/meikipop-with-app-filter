#!/usr/bin/env python3
"""Local build script for meikipop.

Mirrors the GitHub Actions workflows (.github/workflows/build-*.yml):
  1. create/reuse a virtual environment (.venv by default)
  2. pip install -e . + pyinstaller
  3. clean build/ and dist/
  4. run pyinstaller with the spec for the current platform
  5. package the result into dist/ (zip on Windows, tar.gz on Linux/macOS)

Usage:
    python build.py                 # full build
    python build.py --skip-install  # don't touch dependencies
    python build.py --no-venv       # use the current Python environment
    python build.py --no-archive    # leave the raw PyInstaller output only
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BUILD = ROOT / "build"


def log(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def run(cmd: list[str]) -> None:
    print("   $ " + " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True)


def detect_platform() -> tuple[str, Path, str]:
    """Return (label, spec file, archive name) for the current OS."""
    system = platform.system()
    if system == "Windows":
        return "windows", ROOT / "meikipop.win.x64.spec", "meikipop.windows.x64.zip"
    if system == "Linux":
        return "linux", ROOT / "meikipop.linux.x64.spec", "meikipop.linux.x64.tar.gz"
    if system == "Darwin":
        return "macos", ROOT / "meikipop.macos.spec", "meikipop.macos.tar.gz"
    sys.exit(f"unsupported platform: {system}")


def venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def ensure_venv(venv_dir: Path) -> Path:
    py = venv_python(venv_dir)
    if not py.exists():
        log(f"creating virtual environment in {venv_dir.name}/")
        run([sys.executable, "-m", "venv", str(venv_dir)])
    else:
        log(f"reusing virtual environment {venv_dir.name}/")
    return py


def clean() -> None:
    log("cleaning build/ and dist/")
    for d in (BUILD, DIST):
        shutil.rmtree(d, ignore_errors=True)


def package(archive_name: str) -> Path:
    outputs = [p for p in DIST.iterdir() if p.name.startswith("meikipop")]
    if not outputs:
        sys.exit("pyinstaller finished but nothing named meikipop* was found in dist/")

    archive = DIST / archive_name
    log(f"packaging {', '.join(p.name for p in outputs)} -> {archive.name}")

    if archive_name.endswith(".zip"):
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            for out in outputs:
                if out.is_file():
                    zf.write(out, out.name)
                else:
                    for f in out.rglob("*"):
                        zf.write(f, f.relative_to(DIST))
    else:
        with tarfile.open(archive, "w:gz") as tf:
            for out in outputs:
                tf.add(out, arcname=out.name)
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a standalone meikipop binary.")
    parser.add_argument("--no-venv", action="store_true",
                        help="use the current Python instead of a virtual environment")
    parser.add_argument("--venv", default=".venv",
                        help="virtual environment directory (default: .venv)")
    parser.add_argument("--skip-install", action="store_true",
                        help="don't install/upgrade dependencies")
    parser.add_argument("--no-clean", action="store_true",
                        help="keep existing build/ and dist/ folders")
    parser.add_argument("--no-archive", action="store_true",
                        help="don't create the zip/tar.gz")
    args = parser.parse_args()

    label, spec, archive_name = detect_platform()
    if not spec.exists():
        sys.exit(f"spec file not found: {spec.name}")
    log(f"building meikipop for {label} using {spec.name}")

    py = Path(sys.executable) if args.no_venv else ensure_venv(ROOT / args.venv)

    if not args.skip_install:
        log("installing dependencies")
        run([str(py), "-m", "pip", "install", "--upgrade", "pip"])
        run([str(py), "-m", "pip", "install", "-e", "."])
        run([str(py), "-m", "pip", "install", "--upgrade", "pyinstaller"])

    if not args.no_clean:
        clean()

    log("running pyinstaller")
    pyinstaller = [str(py), "-m", "PyInstaller", "--noconfirm", str(spec.name)]
    # the Linux CI build runs under a virtual X server; do the same when no display is available
    if label == "linux" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
        pyinstaller = ["xvfb-run", *pyinstaller]
    run(pyinstaller)

    if not args.no_archive:
        archive = package(archive_name)
        log(f"done: {archive.relative_to(ROOT)}")
    else:
        log("done: see dist/")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(f"\nbuild failed (exit code {e.returncode}): {' '.join(map(str, e.cmd))}")
