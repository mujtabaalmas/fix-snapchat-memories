#!/usr/bin/env python3
"""Build a separate final Snapchat Memories library without changing sources."""

from __future__ import annotations

import argparse
import os
import shutil
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Callable

from .apply_history_metadata import (
    coordinates,
    all_html_entries,
    history_queues,
    indexed_media_paths,
    media_type,
    requested_timezone,
    write_image_gps,
    write_video_metadata,
)
from .media_metadata import VIDEO_EXTENSIONS, ffmpeg_binary, set_file_dates, write_image_timestamp
from .processing_logger import ProcessingLogger
from .reconstruct_memories import reconstruct_image, reconstruct_video, temporary_path


def output_path(source: Path, output_dir: Path) -> Path:
    """Use one flat final library while removing only the Snapchat -main suffix."""
    suffix = source.suffix
    name = source.name[: -len(f"-main{suffix}")] + suffix
    return output_dir / name


def overlay_for(source: Path) -> Path:
    return source.with_name(source.name[: -len(f"-main{source.suffix}")] + "-overlay.png")


def copy_failed_files(source: Path, overlay: Path, failed_output: Path) -> str:
    """Preserve failed source files for review without changing the originals."""
    failed_output.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for path in (source, overlay):
        if not path.is_file():
            continue
        destination = failed_output / path.name
        if destination.exists():
            copied.append(f"already exists: {destination}")
            continue
        shutil.copy2(path, destination)
        copied.append(f"copied: {destination}")
    return "; ".join(copied) or "no source or overlay file to copy"


class ProgressReporter:
    """Render one live terminal line; detailed events remain in processing.log."""

    def __init__(self, total: int, callback: Callable[[dict[str, object]], None] | None = None) -> None:
        self.total = total
        self.started = time.monotonic()
        self.counts: Counter[str] = Counter()
        self.callback = callback

    def advance(self, status: str) -> None:
        self.counts[status] += 1
        completed = sum(self.counts.values())
        elapsed = time.monotonic() - self.started
        rate = completed / elapsed * 60 if elapsed else 0
        message = (
            f"Progress: {completed:,}/{self.total:,} | "
            f"success {self.counts['success']:,} | skipped {self.counts['skipped']:,} | "
            f"failed {self.counts['failed']:,} | previewed {self.counts['previewed']:,} | "
            f"{rate:.1f} files/min | {elapsed:.0f}s"
        )
        print(f"\r{message}", end="", flush=True)
        if self.callback:
            self.callback({"completed": completed, "total": self.total, "status": status, "message": message})

    def finish(self) -> None:
        print()


def build_one(
    source: Path,
    captured_utc: datetime,
    location: tuple[float, float] | None,
    pakistan_time: datetime,
    output_dir: Path,
    failed_output: Path,
    apply: bool,
    ffmpeg: str | None,
    log: ProcessingLogger,
) -> tuple[str, str]:
    """Create one metadata-correct final file; source files are read-only."""
    kind = "video" if source.suffix.lower() in VIDEO_EXTENSIONS else "image"
    destination = output_path(source, output_dir)
    overlay = overlay_for(source)
    fields: dict[str, object] = {
        "source": source,
        "overlay": overlay if overlay.is_file() else "none",
        "output": destination,
        "type": kind,
        "json_utc": captured_utc.isoformat(sep=" "),
        "pakistan_time": pakistan_time.isoformat(sep=" "),
        "location": location or "unavailable",
    }
    if destination.exists():
        log.event("SKIPPED", fields | {"reason": "output already exists"})
        return "skipped", kind
    if not apply:
        log.event("PREVIEW", fields | {"reason": "dry run"})
        return "previewed", kind
    if kind == "video" and not ffmpeg:
        log.event("FAILED", fields | {"reason": "FFmpeg not found in tools\\ or PATH"})
        return "failed", kind

    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = temporary_path(destination)
    try:
        if overlay.is_file():
            if kind == "video":
                note = reconstruct_video(source, overlay, destination, captured_utc, ffmpeg)
            else:
                note = reconstruct_image(source, overlay, destination)
        else:
            shutil.copy2(source, temp)
            note = "no overlay; copied original media"

        if kind == "image":
            note = f"{note}; {write_image_timestamp(source, temp, pakistan_time)}"
            note = f"{note}; {write_image_gps(temp, captured_utc, location)}" if location else f"{note}; no valid GPS location"
        else:
            note = f"{note}; {write_video_metadata(temp, captured_utc, location, ffmpeg)}"
        set_file_dates(temp, captured_utc)
        temp.replace(destination)
        log.event("SUCCESS", fields | {"metadata": note})
        return "success", kind
    except Exception:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
        try:
            failed_copy = copy_failed_files(source, overlay, failed_output)
        except OSError as error:
             failed_copy = f"copy failed: {error}"        
        log.event("FAILED", fields | {"error": traceback.format_exc().replace("\n", "\\n"), "failed_files": failed_copy})
        return "failed", kind


def record_result(stats: Counter[str], result: tuple[str, str]) -> None:
    status, kind = result
    stats[status] += 1
    if status == "success":
        stats[f"success_{kind}s"] += 1


def main(
    argv: list[str] | None = None,
    progress_callback: Callable[[dict[str, object]], None] | None = None,
    pause_wait_callback: Callable[[], None] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Build a separate, metadata-correct final Snapchat Memories folder.")
    parser.add_argument("--media-dir", type=Path, default=Path("memories"), help="Downloaded Memories folder (default: memories)")
    parser.add_argument("--html", type=Path, action="append", help="Optional specific HTML file; repeat for multiple files. Default: all .html files under --media-dir")
    parser.add_argument("--history", type=Path, default=Path("json/memories_history.json"), help="Memories History JSON file")
    parser.add_argument("--output", type=Path, default=Path("fixed_memories"), help="Separate final output folder (default: fixed_memories)")
    parser.add_argument("--failed-output", type=Path, default=Path("failed_memories"), help="Copy failed main/overlay pairs here (default: failed_memories)")
    parser.add_argument("--apply", action="store_true", help="Build files; otherwise preview only")
    parser.add_argument("--assume-export-order", action="store_true", help="Required with --apply because History JSON has no filenames")
    parser.add_argument("--image-workers", type=int, default=min(4, os.cpu_count() or 1), help="Independent image workers during --apply (default: 4 maximum)")
    parser.add_argument("--video-workers", type=int, default=1, help="Concurrent FFmpeg video workers during --apply (default: 1)")
    args = parser.parse_args(argv)
    if not args.media_dir.is_dir() or not args.history.is_file():
        parser.error("--media-dir must be a folder and --history must be a file")
    if args.html and any(not html_path.is_file() for html_path in args.html):
        parser.error("every --html path must be a file")
    if args.output.resolve() == args.media_dir.resolve():
        parser.error("--output must be separate from --media-dir")
    if args.apply and not args.assume_export_order:
        parser.error("--apply requires --assume-export-order; preview and review the log first")
    if args.image_workers < 1 or args.video_workers < 1:
        parser.error("--image-workers and --video-workers must be at least 1")

    pakistan_timezone = requested_timezone("Asia/Karachi")
    args.output.mkdir(parents=True, exist_ok=True)
    log = ProcessingLogger(args.output)
    stats: Counter[str] = Counter()
    started = time.monotonic()
    try:
        entries, html_files = all_html_entries(args.media_dir, args.html)
        if not entries:
            parser.error("no -main media entries were found in the selected HTML files")
        paths_by_filename = indexed_media_paths(args.media_dir, entries)
        queues = history_queues(args.history)
        ffmpeg = ffmpeg_binary()
        total = len(entries)
        reporter = ProgressReporter(total, progress_callback)
        tasks: list[tuple[int, str, Path, datetime, tuple[float, float] | None, datetime]] = []
        for index, (filename, date) in enumerate(entries, start=1):
            paths = paths_by_filename.get(filename, [])
            kind = media_type(filename)
            if not paths:
                stats["skipped"] += 1
                log.event("SKIPPED", {"filename": filename, "reason": "file listed in HTML is not present"})
                reporter.advance("skipped")
                continue
            if len(paths) != 1 or not kind:
                stats["skipped"] += 1
                log.event("SKIPPED", {"filename": filename, "reason": "ambiguous path or unsupported media type"})
                reporter.advance("skipped")
                continue
            records = queues[(date, kind)]
            if not records:
                stats["skipped"] += 1
                log.event("SKIPPED", {"source": paths[0], "reason": "no remaining History JSON record for this date/type"})
                reporter.advance("skipped")
                continue
            record = records.popleft()
            captured_utc = record["captured_utc"]
            assert isinstance(captured_utc, datetime)
            tasks.append((index, filename, paths[0], captured_utc, coordinates(record["location"]), captured_utc.astimezone(pakistan_timezone)))

        def process_task(task: tuple[int, str, Path, datetime, tuple[float, float] | None, datetime]) -> tuple[tuple[int, str, Path, datetime, tuple[float, float] | None, datetime], tuple[str, str]]:
            if pause_wait_callback:
                pause_wait_callback()
            _, _, source, captured_utc, location, pakistan_time = task
            return task, build_one(source, captured_utc, location, pakistan_time, args.output, args.failed_output, args.apply, ffmpeg, log)

        def finish(task: tuple[int, str, Path, datetime, tuple[float, float] | None, datetime], result: tuple[str, str]) -> None:
            _, _, _, _, _, _ = task
            record_result(stats, result)
            reporter.advance(result[0])

        if not args.apply:
            for task in tasks:
                _, result = process_task(task)
                finish(task, result)
        else:
            image_tasks = [task for task in tasks if task[2].suffix.lower() not in VIDEO_EXTENSIONS]
            video_tasks = [task for task in tasks if task[2].suffix.lower() in VIDEO_EXTENSIONS]
            with ThreadPoolExecutor(max_workers=args.image_workers) as executor:
                futures = [executor.submit(process_task, task) for task in image_tasks]
                for future in as_completed(futures):
                    task, result = future.result()
                    finish(task, result)
            with ThreadPoolExecutor(max_workers=args.video_workers) as executor:
                futures = [executor.submit(process_task, task) for task in video_tasks]
                for future in as_completed(futures):
                    task, result = future.result()
                    finish(task, result)
        reporter.finish()
        duration = time.monotonic() - started
        summary = {
            "html_files": len(html_files), "html_entries": len(entries), "success_images": stats["success_images"], "success_videos": stats["success_videos"],
            "previewed": stats["previewed"], "skipped": stats["skipped"], "failed": stats["failed"], "duration_seconds": f"{duration:.2f}",
        }
        log.summary(summary)
        print("Fixed Memories summary:", ", ".join(f"{key}={value}" for key, value in summary.items()))
        print(f"Persistent log: {log.path}")
        return 1 if stats["failed"] else 0
    finally:
        log.close()


if __name__ == "__main__":
    raise SystemExit(main())
