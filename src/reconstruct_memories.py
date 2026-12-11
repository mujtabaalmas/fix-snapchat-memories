#!/usr/bin/env python3
"""Reconstruct Snapchat Memories by applying exact-match overlay PNG files.

Source media is never changed. Outputs are separate and skipped on later runs,
so an overlay is never composited repeatedly.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image, JpegImagePlugin, PngImagePlugin, UnidentifiedImageError
except ImportError:
    Image = None
    JpegImagePlugin = None
    PngImagePlugin = None
    UnidentifiedImageError = OSError

from .embed_memory_dates import date_from_name
from .media_metadata import VIDEO_EXTENSIONS, ffmpeg_binary, ffmpeg_creation_time, set_file_dates, write_image_timestamp
from .processing_logger import ProcessingLogger


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAIN_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS


def is_inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def memory_key(path: Path, source_root: Path, marker: str) -> tuple[Path, str] | None:
    """Return the exact relative directory and Snapchat base name for one file."""
    ending = f"-{marker}{path.suffix.lower()}"
    if not path.name.lower().endswith(ending):
        return None
    base = path.name[:-len(ending)]
    return (path.parent.relative_to(source_root), base) if base else None


def find_files(source_root: Path, output_root: Path) -> tuple[dict[tuple[Path, str], Path], dict[tuple[Path, str], Path], list[Path]]:
    """Perform the only source-tree scan and build exact-match lookup tables."""
    mains: dict[tuple[Path, str], Path] = {}
    overlays: dict[tuple[Path, str], Path] = {}
    unsupported_mains: list[Path] = []
    for path in source_root.rglob("*"):
        if not path.is_file() or is_inside(path, output_root):
            continue
        suffix = path.suffix.lower()
        if key := memory_key(path, source_root, "main"):
            if suffix in MAIN_EXTENSIONS:
                mains[key] = path
            else:
                unsupported_mains.append(path)
        elif suffix == ".png" and (key := memory_key(path, source_root, "overlay")):
            overlays[key] = path
    return mains, overlays, unsupported_mains


def captured_datetime(source: Path) -> datetime | None:
    """Use the existing project's filename-day verification before trusting mtime."""
    date_in_name = date_from_name(source)
    captured = datetime.fromtimestamp(source.stat().st_mtime).astimezone()
    return captured if date_in_name and captured.date().isoformat() == date_in_name else None


def output_path(source: Path, source_root: Path, output_root: Path) -> Path:
    relative = source.relative_to(source_root)
    name = source.name[:-len(f"-main{source.suffix}")] + source.suffix
    return output_root / relative.parent / name


def temporary_path(destination: Path) -> Path:
    return destination.with_name(f".{destination.stem}.reconstructing{destination.suffix}")


def image_size(path: Path) -> tuple[int, int]:
    if Image is None:
        raise RuntimeError("Pillow is not installed. Run: python -m pip install -r requirements.txt")
    with Image.open(path) as image:
        return image.size


def png_text_metadata(image: Image.Image) -> PngImagePlugin.PngInfo | None:
    """Preserve PNG textual chunks Pillow exposes; unsupported chunks are reported."""
    if PngImagePlugin is None:
        return None
    text = PngImagePlugin.PngInfo()
    found = False
    for key, value in image.info.items():
        if isinstance(value, str):
            text.add_text(key, value)
            found = True
    return text if found else None


def reconstruct_image(source: Path, overlay: Path, destination: Path) -> str:
    """Alpha-composite a still image, proportionally fitting a size mismatch."""
    if Image is None:
        raise RuntimeError("Pillow is not installed. Run: python -m pip install -r requirements.txt")
    temp = temporary_path(destination)
    with Image.open(source) as original, Image.open(overlay) as layer:
        if getattr(original, "n_frames", 1) != 1:
            raise ValueError("animated images are not supported; no frames were changed")
        base = original.convert("RGBA")
        overlay = layer.convert("RGBA")
        note = "overlay dimensions matched the original"
        if base.size != overlay.size:
            scale = min(base.width / overlay.width, base.height / overlay.height)
            fitted_size = (max(1, round(overlay.width * scale)), max(1, round(overlay.height * scale)))
            overlay = overlay.resize(fitted_size, Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", base.size)
            canvas.alpha_composite(overlay, ((base.width - overlay.width) // 2, (base.height - overlay.height) // 2))
            overlay = canvas
            note = f"overlay proportionally fitted from {layer.size} to {fitted_size} and centered"
        composed = Image.alpha_composite(base, overlay)
        save_options: dict[str, object] = {}
        copied_keys = {"exif", "icc_profile"}
        if exif := original.info.get("exif"):
            save_options["exif"] = exif
        if icc_profile := original.info.get("icc_profile"):
            save_options["icc_profile"] = icc_profile
        if dpi := original.info.get("dpi"):
            save_options["dpi"] = dpi
            copied_keys.add("dpi")
        if source.suffix.lower() == ".png" and (png_info := png_text_metadata(original)):
            save_options["pnginfo"] = png_info
            copied_keys.update(key for key, value in original.info.items() if isinstance(value, str))
        if source.suffix.lower() in {".jpg", ".jpeg"}:
            composed = composed.convert("RGB")
            if getattr(original, "quantization", None):
                save_options["qtables"] = original.quantization
                save_options["subsampling"] = JpegImagePlugin.get_sampling(original)
            else:
                save_options["quality"] = 95
        composed.save(temp, **save_options)
        unhandled = sorted(str(key) for key in original.info if key not in copied_keys)
    metadata_note = "Pillow preserved available EXIF, ICC, DPI, and PNG text metadata"
    metadata_note = f"{metadata_note}; unhandled source metadata keys were not copied: {', '.join(unhandled)}" if unhandled else metadata_note
    return f"{note}; {metadata_note}"


def reconstruct_video(source: Path, overlay: Path, destination: Path, captured: datetime, ffmpeg: str) -> str:
    """Render an alpha PNG overlay, proportionally fitted without distortion."""
    temp = temporary_path(destination)
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", str(source),
        "-loop", "1", "-i", str(overlay),
        "-filter_complex", "[1:v][0:v]scale2ref=w=main_w:h=main_h:force_original_aspect_ratio=decrease[overlay][base];[base][overlay]overlay=(main_w-overlay_w)/2:(main_h-overlay_h)/2:format=auto[v]",
        "-map", "[v]", "-map", "0:a?", "-map_metadata", "0",
        "-metadata", f"creation_time={ffmpeg_creation_time(captured)}",
        "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "use_metadata_tags", "-shortest", str(temp),
    ]
    subprocess.run(command, text=True, capture_output=True, check=True)
    return "FFmpeg proportionally fitted/centered the overlay, copied source metadata/audio, and wrote container creation_time"


def process_pair(source: Path, overlay: Path, source_root: Path, output_root: Path, apply: bool, refresh_existing_metadata: bool, ffmpeg: str | None, log: ProcessingLogger) -> tuple[str, str, float]:
    """Process one independent pair and log all outcomes without stopping a run."""
    media_type = "video" if source.suffix.lower() in VIDEO_EXTENSIONS else "image"
    destination = output_path(source, source_root, output_root)
    started = datetime.now().isoformat(sep=" ", timespec="seconds")
    timer = time.monotonic()
    fields: dict[str, object] = {"source": source, "overlay": overlay, "type": media_type, "started": started}
    try:
        captured = captured_datetime(source)
        fields["original_capture_date"] = captured.isoformat(sep=" ") if captured else "unverified"
        if destination.exists() and not refresh_existing_metadata:
            log.event("SKIPPED", fields | {"reason": "output already exists", "output": destination, "completed": datetime.now().isoformat(sep=" ", timespec="seconds")})
            return "skipped", media_type, time.monotonic() - timer
        if captured is None:
            log.event("SKIPPED", fields | {"reason": "source modified date does not verify filename date", "completed": datetime.now().isoformat(sep=" ", timespec="seconds")})
            return "skipped", media_type, time.monotonic() - timer
        if not apply:
            log.event("SKIPPED", fields | {"reason": "dry run; add --apply to reconstruct", "output": destination, "completed": datetime.now().isoformat(sep=" ", timespec="seconds")})
            return "skipped", media_type, time.monotonic() - timer
        if destination.exists():
            if media_type != "image":
                log.event("SKIPPED", fields | {"reason": "existing video already preserves copied source metadata", "output": destination, "completed": datetime.now().isoformat(sep=" ", timespec="seconds")})
                return "skipped", media_type, time.monotonic() - timer
            note = write_image_timestamp(source, destination, captured)
            set_file_dates(destination, captured)
            elapsed = time.monotonic() - timer
            log.event("SUCCESS", fields | {"output": destination, "metadata": f"refreshed existing output: {note}", "completed": datetime.now().isoformat(sep=" ", timespec="seconds"), "duration_seconds": f"{elapsed:.2f}"})
            return "success", media_type, elapsed
        destination.parent.mkdir(parents=True, exist_ok=True)
        if media_type == "video":
            if not ffmpeg:
                raise RuntimeError("FFmpeg was not found. Put ffmpeg.exe in tools\\ or add it to PATH")
            note = reconstruct_video(source, overlay, destination, captured, ffmpeg)
        else:
            note = reconstruct_image(source, overlay, destination)
        temp = temporary_path(destination)
        if media_type == "image":
            note = f"{note}; source EXIF, including History time/GPS when present, was preserved"
        set_file_dates(temp, captured)
        if destination.exists():
            raise FileExistsError(f"refusing to overwrite output created during processing: {destination}")
        temp.replace(destination)
        elapsed = time.monotonic() - timer
        log.event("SUCCESS", fields | {"output": destination, "metadata": note, "completed": datetime.now().isoformat(sep=" ", timespec="seconds"), "duration_seconds": f"{elapsed:.2f}"})
        return "success", media_type, elapsed
    except Exception:
        elapsed = time.monotonic() - timer
        temp = temporary_path(destination)
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass
        log.event("FAILED", fields | {"completed": datetime.now().isoformat(sep=" ", timespec="seconds"), "duration_seconds": f"{elapsed:.2f}", "error": traceback.format_exc().replace("\n", "\\n")})
        return "failed", media_type, elapsed


def update_stats(stats: Counter[str], result: tuple[str, str, float]) -> None:
    status, media_type, elapsed = result
    stats[status] += 1
    stats[f"{media_type}_seconds"] += elapsed
    if status == "success":
        stats[f"success_{media_type}s"] += 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconstruct Snapchat Memories from exact main/overlay file pairs.")
    parser.add_argument("path", nargs="?", default="memories", type=Path, help="Extracted Memories folder (default: memories)")
    parser.add_argument("--output", type=Path, help="Separate output folder (default: <path>/reconstructed)")
    parser.add_argument("--apply", action="store_true", help="Write reconstructed files; otherwise report only")
    parser.add_argument("--refresh-existing-metadata", action="store_true", help="With --apply, refresh existing reconstructed image dates/GPS from their History-updated source")
    parser.add_argument("--image-workers", type=int, default=min(4, os.cpu_count() or 1), help="Independent image workers during --apply (default: 4 maximum)")
    args = parser.parse_args()
    if not args.path.is_dir():
        parser.error(f"not a folder: {args.path}")
    if args.image_workers < 1:
        parser.error("--image-workers must be at least 1")

    source_root = args.path.resolve()
    output_root = (args.output or source_root / "reconstructed").resolve()
    if output_root == source_root:
        parser.error("--output must be a separate folder")
    output_root.mkdir(parents=True, exist_ok=True)
    log = ProcessingLogger(output_root)
    run_started = time.monotonic()
    stats: Counter[str] = Counter()
    try:
        mains, overlays, unsupported_mains = find_files(source_root, output_root)
        pairs = set(mains) & set(overlays)
        missing, unmatched = set(mains) - set(overlays), set(overlays) - set(mains)
        stats.update(originals=len(mains) + len(unsupported_mains), overlays=len(overlays), pairs=len(pairs), missing_overlays=len(missing), unmatched_overlays=len(unmatched), unsupported_mains=len(unsupported_mains))
        for source in unsupported_mains:
            stats["skipped"] += 1
            log.event("SKIPPED", {"source": source, "type": "unsupported", "reason": f"unsupported main-media extension: {source.suffix}"})
        for key in sorted(missing):
            source = mains[key]
            stats["skipped"] += 1
            captured = captured_datetime(source)
            log.event("SKIPPED", {"source": source, "type": "image_or_video", "original_capture_date": captured.isoformat(sep=" ") if captured else "unverified", "reason": "matching overlay not found"})
        for key in sorted(unmatched):
            log.event("SKIPPED", {"overlay": overlays[key], "reason": "no exact matching main file"})

        image_pairs = [(mains[key], overlays[key]) for key in sorted(pairs) if mains[key].suffix.lower() in IMAGE_EXTENSIONS]
        video_pairs = [(mains[key], overlays[key]) for key in sorted(pairs) if mains[key].suffix.lower() in VIDEO_EXTENSIONS]
        ffmpeg = ffmpeg_binary()

        if args.apply and len(image_pairs) > 1 and args.image_workers > 1:
            with ThreadPoolExecutor(max_workers=args.image_workers) as executor:
                futures = [executor.submit(process_pair, source, overlay, source_root, output_root, args.apply, args.refresh_existing_metadata, ffmpeg, log) for source, overlay in image_pairs]
                for future in as_completed(futures):
                    update_stats(stats, future.result())
        else:
            for source, overlay in image_pairs:
                update_stats(stats, process_pair(source, overlay, source_root, output_root, args.apply, args.refresh_existing_metadata, ffmpeg, log))
        for source, overlay in video_pairs:
            update_stats(stats, process_pair(source, overlay, source_root, output_root, args.apply, args.refresh_existing_metadata, ffmpeg, log))

        elapsed = time.monotonic() - run_started
        processed = stats["success"] + stats["failed"]
        summary = {
            "total_originals": stats["originals"], "total_overlays": stats["overlays"], "matching_pairs": stats["pairs"],
            "success_images": stats["success_images"], "success_videos": stats["success_videos"], "failed": stats["failed"], "skipped": stats["skipped"],
            "missing_overlays": stats["missing_overlays"], "unmatched_overlays": stats["unmatched_overlays"],
            "unsupported_mains": stats["unsupported_mains"],
            "total_duration_seconds": f"{elapsed:.2f}", "image_processing_seconds": f"{stats['image_seconds']:.2f}", "video_processing_seconds": f"{stats['video_seconds']:.2f}",
            "average_seconds_per_processed_file": f"{(stats['image_seconds'] + stats['video_seconds']) / processed:.2f}" if processed else "0.00",
            "processed_per_minute": f"{processed / (elapsed / 60):.2f}" if elapsed else "0.00",
        }
        log.summary(summary)
        print("Reconstruction summary:", ", ".join(f"{key}={value}" for key, value in summary.items()))
        print(f"Persistent log: {log.path}")
        return 1 if stats["failed"] else 0
    finally:
        log.close()


if __name__ == "__main__":
    raise SystemExit(main())
