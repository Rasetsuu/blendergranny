#!/usr/bin/env python3
"""Probe Granny 2.11.8 BitKnit/BitKnit2 compression on raw bytes.

Research-only helper. It compiles `tools/bitknit_compress_probe.c` into
`research_artifacts/` and runs it through Wine on Linux.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.oracle_sections import GRANNY_2118_SHA256


DEFAULT_DLL = Path(os.environ.get("GR2_ORACLE_DLL", "__missing_gr2_oracle_dll__"))
DEFAULT_BUILD_DIR = Path("research_artifacts/bitknit_compress_probe")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--dll", type=Path, default=DEFAULT_DLL)
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compression-type", type=int, default=4)
    parser.add_argument("--contents-count", type=int, default=1)
    parser.add_argument("--wine", default=os.environ.get("WINE", "wine"))
    args = parser.parse_args()

    _check_dll(args.dll)
    exe = _build_probe(args.build_dir)
    out_path = args.output or args.build_dir / f"{args.input.stem}.type{args.compression_type}.compressed.bin"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    command = [
        str(exe),
        str(args.dll),
        str(args.input),
        str(out_path),
        str(args.compression_type),
        str(args.contents_count),
    ]
    if platform.system() != "Windows":
        command = [args.wine, *command]
    proc = subprocess.run(command, check=False, capture_output=True, text=True)
    if proc.stderr:
        print(proc.stderr.strip())
    if proc.stdout:
        print(proc.stdout.strip())
    if proc.returncode != 0:
        return proc.returncode

    data = out_path.read_bytes()
    print(
        f"{args.input}: compressed_size={len(data)} "
        f"sha256={hashlib.sha256(data).hexdigest()} out={out_path}"
    )
    return 0


def _check_dll(path: Path) -> None:
    if not path.is_file():
        raise FileNotFoundError(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != GRANNY_2118_SHA256:
        raise RuntimeError(f"{path} is not Granny 2.11.8.0 oracle: {digest}")


def _build_probe(build_dir: Path) -> Path:
    build_dir.mkdir(parents=True, exist_ok=True)
    exe = build_dir / "bitknit_compress_probe.exe"
    source = Path(__file__).with_name("bitknit_compress_probe.c")
    compiler = shutil.which("i686-w64-mingw32-gcc")
    if compiler is None:
        raise RuntimeError("i686-w64-mingw32-gcc not found")
    if exe.exists() and exe.stat().st_mtime >= source.stat().st_mtime:
        return exe
    subprocess.run([compiler, "-O2", "-static", "-o", str(exe), str(source)], check=True)
    return exe


if __name__ == "__main__":
    raise SystemExit(main())
