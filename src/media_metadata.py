"""Shared Python/FFmpeg metadata helpers for Snapchat Memories tools."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import piexif


VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v"}
PIEXIF_EXTENSIONS = {".jpg", ".jpeg", ".webp"}


def run_ffmpeg(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg without opening a console window from the desktop app."""
    options: dict[str, object] = {"text": True, "capture_output": True, "check": True}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(command, **options)  # type: ignore[arg-type]


def set_windows_creation_time(path: Path, timestamp: float) -> None:
    """Set Windows Date created without changing the media contents."""
    if os.name != "nt":
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    create_file.restype = ctypes.c_void_p
    set_file_time = kernel32.SetFileTime
    set_file_time.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    set_file_time.restype = ctypes.c_int
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    close_handle.restype = ctypes.c_int
    handle = create_file(str(path), 0x0100, 0x00000007, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), f"Cannot open {path} to set Date created")
    filetime = ctypes.c_uint64(int((timestamp + 11644473600) * 10_000_000))
    try:
        if not set_file_time(handle, ctypes.byref(filetime), None, None):
            raise OSError(ctypes.get_last_error(), f"Cannot set Date created for {path}")
    finally:
        close_handle(handle)


def set_file_dates(path: Path, captured: datetime) -> None:
    """Set modified and Windows creation dates to the verified capture time."""
    os.utime(path, (path.stat().st_atime, captured.timestamp()))
    set_windows_creation_time(path, captured.timestamp())


def write_image_timestamp(source: Path, destination: Path, captured: datetime) -> str:
    """Copy supported EXIF from source and update its common capture timestamps."""
    if destination.suffix.lower() not in PIEXIF_EXTENSIONS:
        return f"Portable EXIF timestamp not written for {destination.suffix or 'this format'}; filesystem dates were set"
    try:
        exif = piexif.load(str(source))
    except (piexif.InvalidImageDataError, ValueError):
        exif = {"0th": {}, "Exif": {}, "GPS": {}, "Interop": {}, "1st": {}, "thumbnail": None}
    exif.setdefault("0th", {})
    exif.setdefault("Exif", {})
    timestamp = captured.strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
    exif["0th"][piexif.ImageIFD.DateTime] = timestamp
    exif["Exif"][piexif.ExifIFD.DateTimeOriginal] = timestamp
    exif["Exif"][piexif.ExifIFD.DateTimeDigitized] = timestamp
    piexif.insert(piexif.dump(exif), str(destination))
    return "EXIF timestamps written with piexif"


def ffmpeg_binary() -> str | None:
    local = Path(__file__).parent.parent / "tools" / "ffmpeg.exe"
    return str(local) if local.is_file() else shutil.which("ffmpeg")


def ffmpeg_creation_time(captured: datetime) -> str:
    return captured.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def rewrite_video_timestamp(path: Path, captured: datetime, ffmpeg: str) -> str:
    """Update a video container creation_time while copying all streams."""
    temp = path.with_name(f".{path.stem}.metadata{path.suffix}")
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
        "-map", "0", "-map_metadata", "0", "-c", "copy",
        "-metadata", f"creation_time={ffmpeg_creation_time(captured)}",
        "-movflags", "use_metadata_tags", str(temp),
    ]
    try:
        run_ffmpeg(command)
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()
    return "FFmpeg container creation_time written while streams were copied"
