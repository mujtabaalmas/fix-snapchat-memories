#!/usr/bin/env python3
"""Write verified Snapchat Memory timestamps with Python and FFmpeg.

JPEG/WebP EXIF timestamps use piexif. MP4/MOV/M4V container creation_time
uses FFmpeg while streams are copied. PNG/GIF receive filesystem dates only;
their portable timestamp limitation is reported explicitly.
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import re

from .media_metadata import VIDEO_EXTENSIONS, ffmpeg_binary, rewrite_video_timestamp, set_file_dates, write_image_timestamp


NAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})_[0-9a-f-]+-(?:main|overlay)\.", re.I)
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov", ".m4v"}


def date_from_name(path: Path) -> str | None:
    match = NAME_DATE.match(path.name)
    if not match or path.suffix.lower() not in EXTENSIONS:
        return None
    return match.group(1)


assert date_from_name(Path("2024-01-26_8180845C-C57C-4497-84A7-DF4F562285BD-main.mp4")) == "2024-01-26"
assert date_from_name(Path("not-a-memory.jpg")) is None


def main() -> int:
    parser = argparse.ArgumentParser(description="Write verified extracted Snapchat timestamps with piexif and FFmpeg.")
    parser.add_argument("path", nargs="?", default="memories", type=Path, help="Extracted Memories folder (default: memories)")
    parser.add_argument("--apply", action="store_true", help="Write timestamps; otherwise only show planned changes.")
    parser.add_argument("--created-only", action="store_true", help="With --apply, set only filesystem Date created and Date modified.")
    parser.add_argument("--workers", type=int, default=16, help="Parallel workers for --created-only (default: 16)")
    args = parser.parse_args()
    if not args.path.is_dir():
        parser.error(f"not a folder: {args.path}")
    if args.workers < 1:
        parser.error("--workers must be at least 1")

    files: list[tuple[Path, datetime]] = []
    skipped = 0
    for path in args.path.rglob("*"):
        if not path.is_file():
            continue
        day = date_from_name(path)
        if not day:
            continue
        captured = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        if captured.date().isoformat() != day:
            skipped += 1
            continue
        files.append((path, captured))
    if skipped:
        print(f"Skipped {skipped} files whose Modified date disagrees with their filename date.", file=sys.stderr)
    if not args.apply:
        for path, captured in files:
            print(f"WOULD WRITE  {path}  ->  {captured.isoformat(sep=' ')}")
        print(f"Found {len(files)} matching media files. Dry run only; add --apply to write timestamps.")
        return 0

    failures = 0
    if args.created_only:
        def set_dates(item: tuple[Path, datetime]) -> tuple[Path, OSError | None]:
            path, captured = item
            try:
                set_file_dates(path, captured)
                return path, None
            except OSError as error:
                return path, error

        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = [executor.submit(set_dates, item) for item in files]
            for completed, future in enumerate(as_completed(futures), start=1):
                path, error = future.result()
                if error:
                    failures += 1
                    print(f"FAILED  {path}: {error}", file=sys.stderr)
                elif completed % 1000 == 0 or completed == len(files):
                    print(f"Progress: {completed:,} / {len(files):,} filesystem dates set")
        print(f"Set filesystem dates for {len(files) - failures} of {len(files)} media files.")
        return 1 if failures else 0

    ffmpeg = ffmpeg_binary()
    for path, captured in files:
        try:
            if path.suffix.lower() in VIDEO_EXTENSIONS:
                if not ffmpeg:
                    raise RuntimeError("FFmpeg was not found on PATH; it is required to write video container metadata")
                note = rewrite_video_timestamp(path, captured, ffmpeg)
            else:
                note = write_image_timestamp(path, path, captured)
            set_file_dates(path, captured)
            print(f"WROTE  {path}  ->  {captured.isoformat(sep=' ')}  ({note})")
        except Exception as error:
            failures += 1
            print(f"FAILED  {path}: {error}", file=sys.stderr)

    print(f"Wrote timestamps for {len(files) - failures} of {len(files)} media files.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
