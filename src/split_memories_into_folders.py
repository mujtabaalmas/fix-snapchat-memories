#!/usr/bin/env python3
"""Move extracted Snapchat image/video files into numbered folders of 1,000."""

from __future__ import annotations

import argparse
from pathlib import Path


MEDIA_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".m4v", ".webm"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Split direct media files into numbered folders.")
    parser.add_argument("path", nargs="?", default="memories", type=Path,
                        help="Folder containing the extracted files (default: memories)")
    parser.add_argument("--apply", action="store_true", help="Move files; otherwise only report the plan.")
    parser.add_argument("--batch-size", type=int, default=1000, help="Maximum files per numbered folder (default: 1000)")
    args = parser.parse_args()
    if not args.path.is_dir():
        parser.error(f"not a folder: {args.path}")
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")

    existing_batches = [entry for entry in args.path.iterdir() if entry.is_dir() and entry.name.isdecimal()]
    if existing_batches:
        parser.error("numbered folders already exist; refusing to mix a new run with an earlier split")

    # Intentionally do not sort: the user requested no particular ordering.
    media = [entry for entry in args.path.iterdir() if entry.is_file() and entry.suffix.lower() in MEDIA_EXTENSIONS]
    batches = (len(media) + args.batch_size - 1) // args.batch_size
    print(f"Found {len(media):,} image/video files. Will use {batches:,} folders of at most {args.batch_size:,} files.")
    if not args.apply:
        print("Dry run only. No folders or files were changed. Re-run with --apply to move them.")
        return 0

    for index, source in enumerate(media):
        batch = index // args.batch_size + 1
        destination_dir = args.path / str(batch)
        destination_dir.mkdir(exist_ok=True)
        destination = destination_dir / source.name
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite existing file: {destination}")
        source.rename(destination)
        if (index + 1) % args.batch_size == 0 or index + 1 == len(media):
            print(f"Moved {index + 1:,} / {len(media):,} files")

    print("Finished. HTML, JSON, and other non-media files were not moved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
