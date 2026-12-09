#!/usr/bin/env python3
"""Move exact Snapchat main/overlay pairs into a separate folder.

Only a `-main` file with an exact same-directory `-overlay.png` companion is
moved. The default is a dry run, so source media is changed only with --apply.
"""

from __future__ import annotations

import argparse
from pathlib import Path


MAIN_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".mov", ".m4v", ".webm"}


def is_inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def pair_key(path: Path, source_root: Path, marker: str) -> tuple[Path, str] | None:
    ending = f"-{marker}{path.suffix.lower()}"
    if not path.name.lower().endswith(ending):
        return None
    base = path.name[:-len(ending)]
    return (path.parent.relative_to(source_root), base) if base else None


def find_pairs(source_root: Path, output_root: Path) -> tuple[dict[tuple[Path, str], Path], dict[tuple[Path, str], Path]]:
    mains: dict[tuple[Path, str], Path] = {}
    overlays: dict[tuple[Path, str], Path] = {}
    for path in source_root.rglob("*"):
        if not path.is_file() or is_inside(path, output_root):
            continue
        suffix = path.suffix.lower()
        if suffix in MAIN_EXTENSIONS and (key := pair_key(path, source_root, "main")):
            mains[key] = path
        elif suffix == ".png" and (key := pair_key(path, source_root, "overlay")):
            overlays[key] = path
    return mains, overlays


def destination(path: Path, source_root: Path, output_root: Path) -> Path:
    """Keep relative folders, preventing names from different folders colliding."""
    return output_root / path.relative_to(source_root)


def main() -> int:
    parser = argparse.ArgumentParser(description="Move exact Snapchat main/overlay pairs to a separate folder.")
    parser.add_argument("path", nargs="?", default="memories", type=Path, help="Extracted Memories folder (default: memories)")
    parser.add_argument("--output", type=Path, help="Pair destination (default: <path>/Overlay files)")
    parser.add_argument("--apply", action="store_true", help="Move pairs; otherwise only show the plan")
    args = parser.parse_args()
    if not args.path.is_dir():
        parser.error(f"not a folder: {args.path}")

    source_root = args.path.resolve()
    output_root = (args.output or source_root / "Overlay files").resolve()
    if output_root == source_root:
        parser.error("--output must be a folder separate from the source folder")
    if is_inside(source_root, output_root):
        parser.error("--output cannot be an ancestor of the source folder")

    mains, overlays = find_pairs(source_root, output_root)
    pairs = sorted(set(mains) & set(overlays))
    missing = sorted(set(mains) - set(overlays))
    unmatched = sorted(set(overlays) - set(mains))
    print(f"Found {len(mains):,} main files, {len(overlays):,} overlay files, and {len(pairs):,} exact pairs.")
    print(f"Missing overlays: {len(missing):,}. Unmatched overlays: {len(unmatched):,}.")
    for key in missing:
        print(f"MISSING OVERLAY  {mains[key]}")
    for key in unmatched:
        print(f"UNMATCHED OVERLAY  {overlays[key]}")

    plan = [(mains[key], overlays[key], destination(mains[key], source_root, output_root), destination(overlays[key], source_root, output_root)) for key in pairs]
    collisions = [item for item in plan if item[2].exists() or item[3].exists()]
    if collisions:
        for main_source, overlay_source, main_destination, overlay_destination in collisions:
            print(f"EXISTS  {main_destination if main_destination.exists() else overlay_destination}")
        print("Refusing to overwrite an existing destination. Move or rename it, then try again.")
        return 1

    for main_source, overlay_source, main_destination, overlay_destination in plan:
        print(f"{'MOVE' if args.apply else 'WOULD MOVE'}  {main_source}  +  {overlay_source}  ->  {main_destination.parent}")
    if not args.apply:
        print("Dry run only. No folders or files were changed. Re-run with --apply to move complete pairs.")
        return 0

    moved = 0
    failures = 0
    for main_source, overlay_source, main_destination, overlay_destination in plan:
        try:
            main_destination.parent.mkdir(parents=True, exist_ok=True)
            overlay_destination.parent.mkdir(parents=True, exist_ok=True)
            overlay_source.rename(overlay_destination)
            try:
                main_source.rename(main_destination)
            except OSError:
                if overlay_destination.exists() and not overlay_source.exists():
                    overlay_destination.rename(overlay_source)
                raise
            moved += 1
            print(f"MOVED  {main_source.name}  +  {overlay_source.name}")
        except OSError as error:
            failures += 1
            print(f"FAILED  {main_source} / {overlay_source}: {error}")
    print(f"Moved {moved:,} of {len(plan):,} exact pairs to {output_root}.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
