#!/usr/bin/env python3
"""Restore Windows file dates for extracted Snapchat Memories.

Snapchat export media is named like:
    2024-01-26_8180845C-C57C-4497-84A7-DF4F562285BD-main.mp4

This script uses that leading YYYY-MM-DD value.  It deliberately does not
edit JPEG EXIF or MP4 embedded metadata: the export filename has no capture
time, so changing embedded timestamps would invent an inaccurate time.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import sys
from datetime import datetime
from pathlib import Path


DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})_[0-9A-Fa-f-]+-(?:main|overlay)\.", re.I)
MEDIA_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mov", ".m4v"}


def parsed_timestamp(path: Path, time_of_day: str) -> float | None:
    match = DATE_PREFIX.match(path.name)
    if not match or path.suffix.lower() not in MEDIA_EXTENSIONS:
        return None
    try:
        # astimezone() attaches the computer's local timezone, which is what
        # Windows Explorer normally displays for these file dates.
        return datetime.fromisoformat(f"{match.group(1)}T{time_of_day}").astimezone().timestamp()
    except ValueError:
        return None


def set_windows_creation_time(path: Path, timestamp: float) -> None:
    """Set CreationTime without changing the file contents (Windows only)."""
    if os.name != "nt":
        return

    file_write_attributes = 0x0100
    share_read_write_delete = 0x00000007
    open_existing = 3
    flags = 0x80  # FILE_ATTRIBUTE_NORMAL
    invalid_handle = ctypes.c_void_p(-1).value
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                            ctypes.c_void_p]
    create_file.restype = ctypes.c_void_p
    set_file_time = kernel32.SetFileTime
    set_file_time.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    set_file_time.restype = ctypes.c_int
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    handle = create_file(str(path), file_write_attributes, share_read_write_delete,
                         None, open_existing, flags, None)
    if handle == invalid_handle:
        raise OSError(ctypes.get_last_error(), f"Cannot open {path} to set creation time")

    # Windows FILETIME is 100-nanosecond ticks since 1601-01-01 UTC.
    ticks = int((timestamp + 11644473600) * 10_000_000)
    filetime = ctypes.c_uint64(ticks)
    try:
        if not set_file_time(handle, ctypes.byref(filetime), None, None):
            raise OSError(ctypes.get_last_error(), f"Cannot set creation time for {path}")
    finally:
        close_handle(handle)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Set extracted Snapchat media creation/modified dates from their filename date prefix."
    )
    parser.add_argument("path", nargs="?", default=".", type=Path,
                        help="Folder containing extracted memories (default: current folder)")
    parser.add_argument("--apply", action="store_true",
                        help="Actually update dates. Without this flag, only report changes.")
    parser.add_argument("--time", default="12:00:00", metavar="HH:MM:SS",
                        help="Local time to use because filenames contain no time (default: 12:00:00)")
    args = parser.parse_args()

    try:
        datetime.strptime(args.time, "%H:%M:%S")
    except ValueError:
        parser.error("--time must use HH:MM:SS, for example 12:00:00")
    if not args.path.is_dir():
        parser.error(f"not a folder: {args.path}")

    candidates = 0
    changed = 0
    failed = 0
    for path in args.path.rglob("*"):
        if not path.is_file():
            continue
        timestamp = parsed_timestamp(path, args.time)
        if timestamp is None:
            continue
        candidates += 1
        target = datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S %Z")
        if not args.apply:
            print(f"WOULD SET  {path}  ->  {target}")
            continue
        try:
            stat = path.stat()
            # Preserve last-access time; only change the requested dates.
            os.utime(path, (stat.st_atime, timestamp))
            set_windows_creation_time(path, timestamp)
            changed += 1
            print(f"SET        {path}  ->  {target}")
        except OSError as error:
            failed += 1
            print(f"FAILED     {path}: {error}", file=sys.stderr)

    action = "Changed" if args.apply else "Found"
    print(f"{action} {changed if args.apply else candidates} of {candidates} matching media files.")
    if not args.apply:
        print("Dry run only. Re-run with --apply after reviewing the output.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
