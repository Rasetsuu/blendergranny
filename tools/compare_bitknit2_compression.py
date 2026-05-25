#!/usr/bin/env python3
"""Compare clean BitKnit2 encoder output against the Granny 2.11.8 compressor.

Research-only helper. It writes transient raw/oracle buffers under ignored
`research_artifacts/` unless `--write-dir` is provided.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from io_scene_gr2.gr2.bitknit2_encode import encode_bitknit2_best_effort
from io_scene_gr2.gr2.constants import COMPRESSION_BITKNIT2
from io_scene_gr2.gr2.decompress import DecompressionError, DecompressionUnsupported, decompress_section
from io_scene_gr2.gr2.decompress.bitknit import decompress_bitknit
from io_scene_gr2.gr2.file import GR2Section, read_gr2
from tools.probe_bitknit_compress import DEFAULT_BUILD_DIR, DEFAULT_DLL, _build_probe, _check_dll


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--dll", type=Path, default=Path(os.environ.get("GR2_ORACLE_DLL", DEFAULT_DLL)))
    parser.add_argument("--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    parser.add_argument("--write-dir", type=Path)
    parser.add_argument("--wine", default=os.environ.get("WINE", "wine"))
    parser.add_argument("--max-files", type=int, default=0)
    parser.add_argument("--max-sections", type=int, default=0)
    parser.add_argument("--section", type=int, action="append", default=[])
    parser.add_argument("--all-sections", action="store_true")
    parser.add_argument("--keep-buffers", action="store_true")
    args = parser.parse_args()

    _check_dll(args.dll)
    exe = _build_probe(args.build_dir)
    out_root = args.write_dir or args.build_dir / "compare"
    out_root.mkdir(parents=True, exist_ok=True)

    counts: Counter[str] = Counter()
    failed = 0
    rows = []
    with TemporaryDirectory(dir=out_root, prefix="tmp_", ignore_cleanup_errors=True) as tmp:
        tmp_dir = Path(tmp)
        for item in _iter_inputs(args.paths, args.max_files, args.section, args.all_sections):
            if args.max_sections and counts["sections"] >= args.max_sections:
                break
            counts["sections"] += 1
            try:
                row = _compare_item(item, args, exe, tmp_dir, out_root)
            except Exception as exc:
                failed += 1
                row = item.to_row() | {"status": "fail", "error": str(exc)}
            rows.append(row)
            counts[row.get("status", "unknown")] += 1
            if row.get("same"):
                counts["same"] += 1
            if row.get("ours_ok"):
                counts["ours_ok"] += 1
            if row.get("oracle_ok"):
                counts["oracle_ok"] += 1
            print(json.dumps(row, sort_keys=True))

    summary = {"summary": dict(counts), "failed": failed, "rows": len(rows)}
    print(json.dumps(summary, sort_keys=True))
    return 1 if failed or counts["ours_bad"] or counts["oracle_bad"] else 0


class CompareItem:
    def __init__(
        self,
        *,
        path: Path,
        raw: bytes,
        kind: str,
        section: GR2Section | None = None,
    ) -> None:
        self.path = path
        self.raw = raw
        self.kind = kind
        self.section = section

    @property
    def label(self) -> str:
        if self.section is None:
            return self.path.stem
        return f"{self.path.stem}.section{self.section.index}"

    def to_row(self) -> dict:
        row = {
            "path": str(self.path),
            "kind": self.kind,
            "raw_size": len(self.raw),
            "raw_sha256": hashlib.sha256(self.raw).hexdigest(),
        }
        if self.section is not None:
            row.update(
                {
                    "section": self.section.index,
                    "section_name": self.section.semantic_name,
                    "source_compression": self.section.compression_name,
                    "source_compressed_size": self.section.data_size,
                }
            )
        return row


def _iter_inputs(
    paths: list[Path],
    max_files: int,
    requested_sections: list[int],
    all_sections: bool,
):
    files_seen = 0
    requested = set(requested_sections)
    for path in _iter_files(paths):
        if max_files and files_seen >= max_files:
            break
        files_seen += 1
        if path.suffix.lower() == ".gr2":
            yield from _iter_gr2_sections(path, requested, all_sections)
        else:
            yield CompareItem(path=path, raw=path.read_bytes(), kind="raw")


def _iter_files(paths: list[Path]):
    seen: set[Path] = set()
    for path in paths:
        candidates = [path] if path.is_file() else sorted(
            candidate for candidate in path.rglob("*") if candidate.is_file()
        )
        for candidate in candidates:
            if candidate.suffix.lower() not in {".gr2", ".bin"}:
                continue
            key = candidate.resolve()
            if key in seen:
                continue
            seen.add(key)
            yield candidate


def _iter_gr2_sections(path: Path, requested: set[int], all_sections: bool):
    gr2 = read_gr2(path)
    for section in gr2.sections:
        if requested and section.index not in requested:
            continue
        if not requested and not all_sections and section.compression != COMPRESSION_BITKNIT2:
            continue
        if section.expanded_size == 0:
            continue
        raw_section = gr2.section_bytes(section)
        try:
            raw = decompress_section(section, raw_section)
        except (DecompressionUnsupported, DecompressionError) as exc:
            yield CompareItem(
                path=path,
                raw=b"",
                kind=f"section-skip:{exc}",
                section=section,
            )
            continue
        yield CompareItem(path=path, raw=raw, kind="section", section=section)


def _compare_item(
    item: CompareItem,
    args: argparse.Namespace,
    exe: Path,
    tmp_dir: Path,
    out_root: Path,
) -> dict:
    if item.kind.startswith("section-skip"):
        return item.to_row() | {"status": "skip", "error": item.kind}
    if not item.raw:
        return item.to_row() | {"status": "skip", "error": "empty raw buffer"}

    stem = _safe_stem(item.label)
    raw_path = tmp_dir / f"{stem}.raw.bin"
    oracle_path = (out_root if args.keep_buffers else tmp_dir) / f"{stem}.oracle.bk2"
    raw_path.write_bytes(item.raw)

    oracle = _run_oracle(
        exe=exe,
        dll=args.dll,
        raw_path=raw_path,
        oracle_path=oracle_path,
        wine=args.wine,
    )
    ours = encode_bitknit2_best_effort(item.raw)

    ours_ok = _clean_decode_ok(ours, item.raw)
    oracle_ok = _clean_decode_ok(oracle, item.raw)
    row = item.to_row()
    row.update(
        {
            "status": "ok" if ours_ok and oracle_ok else "bad",
            "ours_size": len(ours),
            "oracle_size": len(oracle),
            "size_delta": len(ours) - len(oracle),
            "same": ours == oracle,
            "ours_ok": ours_ok,
            "oracle_ok": oracle_ok,
            "ours_sha256": hashlib.sha256(ours).hexdigest(),
            "oracle_sha256": hashlib.sha256(oracle).hexdigest(),
        }
    )
    if not ours_ok:
        row["status"] = "ours_bad"
    if not oracle_ok:
        row["status"] = "oracle_bad"
    if args.keep_buffers:
        ours_path = out_root / f"{stem}.ours.bk2"
        ours_path.write_bytes(ours)
        row["ours_path"] = str(ours_path)
        row["oracle_path"] = str(oracle_path)
    return row


def _run_oracle(
    *,
    exe: Path,
    dll: Path,
    raw_path: Path,
    oracle_path: Path,
    wine: str,
) -> bytes:
    command = [str(exe), str(dll), str(raw_path), str(oracle_path), "4", "1"]
    if platform.system() != "Windows":
        command = [wine, *command]
    proc = subprocess.run(command, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip())
    return oracle_path.read_bytes()


def _clean_decode_ok(compressed: bytes, raw: bytes) -> bool:
    section = GR2Section(
        index=0,
        compression=COMPRESSION_BITKNIT2,
        data_offset=0,
        data_size=len(compressed),
        expanded_size=len(raw),
        internal_alignment=4,
        first_16bit=0,
        first_8bit=0,
        pointer_fixup_offset=0,
        pointer_fixup_count=0,
        mixed_marshalling_offset=0,
        mixed_marshalling_count=0,
    )
    try:
        return decompress_bitknit(section, compressed) == raw
    except Exception:
        return False


def _safe_stem(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value)


if __name__ == "__main__":
    raise SystemExit(main())
