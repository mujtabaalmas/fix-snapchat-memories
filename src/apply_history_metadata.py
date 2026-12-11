#!/usr/bin/env python3
"""Apply Snapchat History JSON timestamps and GPS to media listed in HTML.

The HTML gives exact downloaded filenames in ascending order. Snapchat's History
JSON has no filename/UUID and is newest-first, so this script reverses it and
uses the next record with the same date and media type. That is an export-order
assumption, therefore applying changes requires explicit confirmation.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import time
import traceback
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import piexif

from .media_metadata import PIEXIF_EXTENSIONS, VIDEO_EXTENSIONS, ffmpeg_binary, ffmpeg_creation_time, set_file_dates, write_image_timestamp


DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOCATION_TEXT = re.compile(r"^Latitude, Longitude:\s*([-+]?\d+(?:\.\d+)?),\s*([-+]?\d+(?:\.\d+)?)$")


class MemoriesHtmlParser(HTMLParser):
    """Extract a downloaded main filename and its date from each HTML card."""

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[tuple[str, str]] = []
        self.filename: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in {"img", "video", "source"}:
            return
        source = dict(attrs).get("src")
        if source and "-main." in source.lower():
            self.filename = Path(source.replace("\\", "/")).name

    def handle_data(self, data: str) -> None:
        date = data.strip()
        if self.filename and DATE_TEXT.fullmatch(date):
            self.entries.append((self.filename, date))
            self.filename = None


def html_entries(path: Path) -> list[tuple[str, str]]:
    parser = MemoriesHtmlParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser.entries


def natural_sort_key(path: Path) -> list[object]:
    """Sort memories2.html before memories10.html without extra packages."""
    return [int(part) if part.isdecimal() else part.casefold() for part in re.split(r"(\d+)", path.name)]


def all_html_entries(media_dir: Path, selected_html: list[Path] | None = None) -> tuple[list[tuple[str, str]], list[Path]]:
    """Read every export HTML page and merge its entries oldest-to-newest.

    Snapchat pages normally contain chronological ranges. Entries are sorted by
    displayed date; entries with the same date retain their page/HTML order.
    """
    html_files = selected_html if selected_html else sorted(media_dir.rglob("*.html"), key=natural_sort_key)
    entries_with_order: list[tuple[str, int, int, str]] = []
    used_files: list[Path] = []
    for page_order, html_path in enumerate(html_files):
        if not html_path.is_file():
            continue
        entries = html_entries(html_path)
        if entries:
            used_files.append(html_path)
            entries_with_order.extend((date, page_order, item_order, filename) for item_order, (filename, date) in enumerate(entries))
    entries_with_order.sort(key=lambda item: (item[0], item[1], item[2]))
    return [(filename, date) for date, _, _, filename in entries_with_order], used_files


def indexed_media_paths(media_dir: Path, entries: list[tuple[str, str]]) -> dict[str, list[Path]]:
    """Find HTML-listed filenames once, including pairs moved into subfolders."""
    wanted = {filename for filename, _ in entries}
    paths: dict[str, list[Path]] = defaultdict(list)
    for path in media_dir.rglob("*"):
        if path.is_file() and path.name in wanted:
            paths[path.name].append(path)
    return paths


def media_type(filename: str) -> str | None:
    suffix = Path(filename).suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        return "Video"
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return "Image"
    return None


def history_queues(path: Path) -> dict[tuple[str, str], deque[dict[str, object]]]:
    """Create oldest-first queues keyed by History JSON date and media type."""
    history = json.loads(path.read_text(encoding="utf-8"))
    saved_media = history.get("Saved Media")
    if not isinstance(saved_media, list):
        raise ValueError("History JSON does not contain a Saved Media list")
    queues: dict[tuple[str, str], deque[dict[str, object]]] = defaultdict(deque)
    for record in reversed(saved_media):
        if not isinstance(record, dict):
            continue
        date, kind = record.get("Date"), record.get("Media Type")
        if not isinstance(date, str) or not isinstance(kind, str):
            continue
        try:
            captured_utc = datetime.strptime(date, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        queues[(captured_utc.date().isoformat(), kind)].append({"captured_utc": captured_utc, "location": record.get("Location")})
    return queues


def coordinates(value: object) -> tuple[float, float] | None:
    if not isinstance(value, str) or not (match := LOCATION_TEXT.fullmatch(value)):
        return None
    latitude, longitude = float(match.group(1)), float(match.group(2))
    return (latitude, longitude) if -90 <= latitude <= 90 and -180 <= longitude <= 180 and (latitude or longitude) else None


def dms(value: float) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    absolute = abs(value)
    degrees = int(absolute)
    minutes_float = (absolute - degrees) * 60
    minutes = int(minutes_float)
    seconds = round((minutes_float - minutes) * 60 * 10_000)
    return ((degrees, 1), (minutes, 1), (seconds, 10_000))


def write_image_gps(path: Path, captured_utc: datetime, location: tuple[float, float]) -> str:
    """Add WGS-84 EXIF GPS while retaining all existing EXIF fields."""
    if path.suffix.lower() not in PIEXIF_EXTENSIONS:
        return f"GPS not written: {path.suffix or 'this format'} has no supported writable EXIF path"
    try:
        exif = piexif.load(str(path))
    except (piexif.InvalidImageDataError, ValueError):
        exif = {"0th": {}, "Exif": {}, "GPS": {}, "Interop": {}, "1st": {}, "thumbnail": None}
    latitude, longitude = location
    gps = exif.setdefault("GPS", {})
    gps[piexif.GPSIFD.GPSVersionID] = (2, 3, 0, 0)
    gps[piexif.GPSIFD.GPSLatitudeRef] = b"N" if latitude >= 0 else b"S"
    gps[piexif.GPSIFD.GPSLatitude] = dms(latitude)
    gps[piexif.GPSIFD.GPSLongitudeRef] = b"E" if longitude >= 0 else b"W"
    gps[piexif.GPSIFD.GPSLongitude] = dms(longitude)
    gps[piexif.GPSIFD.GPSMapDatum] = b"WGS-84"
    gps[piexif.GPSIFD.GPSDateStamp] = captured_utc.strftime("%Y:%m:%d").encode("ascii")
    gps[piexif.GPSIFD.GPSTimeStamp] = ((captured_utc.hour, 1), (captured_utc.minute, 1), (captured_utc.second, 1))
    piexif.insert(piexif.dump(exif), str(path))
    return "WGS-84 GPS written to EXIF"


def write_video_metadata(path: Path, captured_utc: datetime, location: tuple[float, float] | None, ffmpeg: str) -> str:
    """Write MP4/MOV container time/location while copying all streams."""
    temp = path.with_name(f".{path.stem}.history-metadata{path.suffix}")
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
        "-map", "0", "-map_metadata", "0", "-c", "copy",
        "-metadata", f"creation_time={ffmpeg_creation_time(captured_utc)}",
    ]
    if location:
        latitude, longitude = location
        iso6709 = f"{latitude:+08.4f}{longitude:+09.4f}/"
        command.extend(["-metadata", f"location={iso6709}", "-metadata", f"com.apple.quicktime.location.ISO={iso6709}"])
    command.extend(["-movflags", "use_metadata_tags", str(temp)])
    try:
        subprocess.run(command, text=True, capture_output=True, check=True)
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()
    return "FFmpeg creation_time" + (" and ISO-6709 location written" if location else " written; no valid GPS location")


def open_log(path: Path) -> tuple[logging.Logger, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    logger = logging.getLogger(f"history_metadata.{run_id}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.FileHandler(path, mode="a", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(handler)
    logger.info("RUN_ID=%s STARTED matching=html-order-within-date-and-media-type", run_id)
    return logger, run_id


def log(logger: logging.Logger, run_id: str, status: str, fields: dict[str, object]) -> None:
    logger.info("RUN_ID=%s STATUS=%s %s", run_id, status, " | ".join(f"{key}={value}" for key, value in fields.items()))


def requested_timezone(name: str) -> timezone | ZoneInfo:
    """Use fixed PKT when Windows Python lacks the IANA timezone database."""
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name == "Asia/Karachi":
            return timezone(timedelta(hours=5), name="PKT")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply Pakistan timestamps and GPS from Snapchat History JSON to HTML-listed files.")
    parser.add_argument("--media-dir", type=Path, default=Path("memories"), help="Downloaded Memories folder (default: memories)")
    parser.add_argument("--html", type=Path, default=Path("memories/memories.html"), help="Memories HTML file")
    parser.add_argument("--history", type=Path, default=Path("json/memories_history.json"), help="Memories History JSON file")
    parser.add_argument("--timezone", default="Asia/Karachi", help="Timezone for EXIF wall-clock date (default: Asia/Karachi, UTC+05:00)")
    parser.add_argument("--apply", action="store_true", help="Write metadata and filesystem dates; otherwise preview only")
    parser.add_argument("--assume-export-order", action="store_true", help="Required with --apply because JSON records do not contain filenames")
    parser.add_argument("--log", type=Path, help="Append-only log file (default: <media-dir>/history_metadata.log)")
    args = parser.parse_args()
    if not args.media_dir.is_dir() or not args.html.is_file() or not args.history.is_file():
        parser.error("--media-dir must be a folder and --html / --history must be files")
    if args.apply and not args.assume_export_order:
        parser.error("--apply requires --assume-export-order; run the preview and review the log first")
    try:
        pakistan_timezone = requested_timezone(args.timezone)
    except ZoneInfoNotFoundError:
        parser.error(f"unknown timezone: {args.timezone}")

    logger, run_id = open_log(args.log or args.media_dir / "history_metadata.log")
    stats: Counter[str] = Counter()
    started = time.monotonic()
    try:
        entries = html_entries(args.html)
        paths_by_filename = indexed_media_paths(args.media_dir, entries)
        queues = history_queues(args.history)
        stats["html_entries"] = len(entries)
        ffmpeg = ffmpeg_binary()
        for filename, date in entries:
            kind = media_type(filename)
            source_paths = paths_by_filename.get(filename, [])
            fields: dict[str, object] = {"filename": filename, "html_date": date, "type": kind or "unsupported"}
            if not source_paths:
                stats["skipped"] += 1
                log(logger, run_id, "SKIPPED", fields | {"reason": "file listed in HTML is not present"})
                continue
            if len(source_paths) > 1:
                stats["skipped"] += 1
                log(logger, run_id, "SKIPPED", fields | {"reason": f"ambiguous duplicate filename paths: {source_paths}"})
                continue
            source = source_paths[0]
            fields["source"] = source
            if not kind:
                stats["skipped"] += 1
                log(logger, run_id, "SKIPPED", fields | {"reason": f"unsupported extension: {source.suffix}"})
                continue
            candidates = queues[(date, kind)]
            if not candidates:
                stats["skipped"] += 1
                log(logger, run_id, "SKIPPED", fields | {"reason": "no remaining JSON record for this date and media type"})
                continue
            record = candidates.popleft()
            captured_utc = record["captured_utc"]
            assert isinstance(captured_utc, datetime)
            captured_pakistan = captured_utc.astimezone(pakistan_timezone)
            location = coordinates(record["location"])
            fields |= {"json_utc": captured_utc.isoformat(sep=" "), "pakistan_time": captured_pakistan.isoformat(sep=" "), "location": location or "unavailable"}
            if not args.apply:
                stats["previewed"] += 1
                log(logger, run_id, "PREVIEW", fields | {"reason": "dry run"})
                continue
            try:
                if kind == "Video":
                    if not ffmpeg:
                        raise RuntimeError("FFmpeg is required to write video timestamps and locations")
                    note = write_video_metadata(source, captured_utc, location, ffmpeg)
                else:
                    note = write_image_timestamp(source, source, captured_pakistan)
                    note = f"{note}; {write_image_gps(source, captured_utc, location)}" if location else f"{note}; no valid GPS location"
                set_file_dates(source, captured_utc)
                stats["success"] += 1
                log(logger, run_id, "SUCCESS", fields | {"metadata": note})
            except Exception:
                stats["failed"] += 1
                log(logger, run_id, "FAILED", fields | {"error": traceback.format_exc().replace("\n", "\\n")})
        elapsed = time.monotonic() - started
        logger.info("RUN_ID=%s RUN_SUMMARY html_entries=%s previewed=%s success=%s failed=%s skipped=%s duration_seconds=%.2f", run_id, stats["html_entries"], stats["previewed"], stats["success"], stats["failed"], stats["skipped"], elapsed)
        print(f"History metadata summary: previewed={stats['previewed']}, success={stats['success']}, failed={stats['failed']}, skipped={stats['skipped']}")
        print(f"Append-only log: {args.log or args.media_dir / 'history_metadata.log'}")
        return 1 if stats["failed"] else 0
    finally:
        for handler in logger.handlers[:]:
            handler.flush()
            handler.close()
            logger.removeHandler(handler)


if __name__ == "__main__":
    raise SystemExit(main())
