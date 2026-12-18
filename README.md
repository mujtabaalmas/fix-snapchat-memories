# Snapchat Memories Tools

### Windows app (no Python required)
![snapchat memories fixer](src/snapchat_memories_fixer.png)            
For friends or non-technical users, download `SnapchatMemoriesFixer-Setup.exe`
from this repository's **Releases** page, run the installer, then open
**Snapchat Memories Fixer** from the Start menu. Choose the downloaded Snapchat
ZIP and a destination folder. The app safely checks and extracts the ZIP, shows
each processing step, and writes a new timestamped folder containing:

```text
Snapchat_Memories_YYYYMMDD_HHMMSS/
  extracted_export/  # the ZIP contents retained unchanged
  fixed_memories/    # corrected final media
  failed_memories/   # only files that need review
```

Python, FFmpeg, and the project source are packaged inside the installer; users
do not need to install any developer tools. The first published installer is
created by the **Build Windows installer** GitHub Actions workflow. Run it
manually to download a test artifact, or publish a GitHub Release to attach the
installer automatically. Windows may show a SmartScreen warning until the EXE
is code-signed; only install the installer downloaded from your own Release.

The app asks for confirmation before writing output because Snapchat History has
no media filenames. Matching is based on the export's order within its date and
media type, exactly as described below.

Use these tools to create a new `fixed_memories` folder with the correct Snapchat History date, Pakistan time, available GPS location, and overlay reconstruction. Your original `memories` folder is not changed by the recommended workflow.

## Recommended order: create `fixed_memories`

This is the only workflow needed for a new Snapchat export. Do not run the older date scripts first.

### 1. Prepare the export

Extract the Snapchat ZIP inside this project so these files exist:

```text
memories\memories.html, memories1.html, memories2.html, and so on
json\memories_history.json
src\                            # Script implementation code
```

Keep an untouched copy of the original Snapchat ZIP.

### 2. Set up Python once

Open PowerShell in this project folder:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If activation is blocked:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

The project includes `tools\ffmpeg.exe` for videos. Do not delete it. Check it works:

```powershell
.\tools\ffmpeg.exe -version
```

All Python code is in `src`. Run commands from the project root with `python -m src.<script-name>`.

### 3. Check required files

```powershell
Get-ChildItem memories -Recurse -Filter *.html
Test-Path json\memories_history.json
Test-Path tools\ffmpeg.exe
```

The first command must list one or more HTML files. The History JSON and FFmpeg checks must print `True`. The builder automatically reads every `.html` file under `memories`, so names such as `memories.html`, `memories1.html`, and `memories2.html` are all supported.

### 4. Preview the final output

This only creates `fixed_memories\processing.log`; it does not create or change media files.

```powershell
python -m src.build_fixed_memories
Get-Content fixed_memories\processing.log -Tail 50
```

The preview matches the exact filenames in `memories.html` with History JSON records in Snapchat export order, within the same date and media type. Check the log before continuing.

### 5. Build the final folder

```powershell
python -m src.build_fixed_memories --apply --assume-export-order
```

By default, it processes up to four independent images at once and one video at a time. If your computer is powerful and has fast disk storage, use two video workers:

```powershell
python -m src.build_fixed_memories --apply --assume-export-order --image-workers 4 --video-workers 2
```

Keep `--video-workers 1` on slower computers; each video worker runs FFmpeg and uses substantial CPU/disk resources.

While it runs, the terminal shows one live progress line with completed files, success/skipped/failed counts, processing rate, and elapsed time.
```powershell
example: Progress: 820/1,834 | success 790 | skipped 25 | failed 5 | previewed 0 | 42.6 files/min | 115s
```
 Full per-file details remain in `fixed_memories\processing.log`.

The final files are created directly in:

```text
fixed_memories\
```

Each final file has:

- Original date and exact time from `memories_history.json`
- Pakistan time (`UTC+05:00`) in supported photo metadata
- Windows Date created and Date modified
- GPS location for JPEG/WebP and supported video containers
- Snapchat overlay applied when there is an exact valid overlay file

`build_fixed_memories.py` is the complete recommended command. Do not run `apply_history_metadata.py`, `fix_memory_dates.py`, `embed_memory_dates.py`, `move_overlay_pairs.py`, or `reconstruct_memories.py` before it.

Check the completed files and log:

```powershell
Get-ChildItem fixed_memories -File
Get-Content fixed_memories\processing.log -Tail 50
```

It is safe to run again: existing files in `fixed_memories` are skipped. A Snapchat proprietary `SCOF` overlay cannot be decoded as a PNG, so it is logged as failed rather than producing an incorrect output.

When a file fails, the original main file and its overlay (if present) are copied to `failed_memories` for review. This does not change or remove files from `memories`.

## Repeat for a friend's export

Copy this whole project folder to their laptop, including `tools\ffmpeg.exe`. Extract their Snapchat export into `memories` and `json`, then follow steps 2 through 5 above. Each person should use a separate project folder and separate `fixed_memories` folder.

## Optional tools (not part of the recommended order)

### Move overlay pairs

This moves matching main/overlay pairs inside the original `memories` folder. It is not needed for `build_fixed_memories.py`.

```powershell
python -m src.move_overlay_pairs memories
python -m src.move_overlay_pairs memories --apply
```

### Reconstruct overlays into another output folder

This is an alternative to `fixed_memories`, not an extra required step.

```powershell
python -m src.reconstruct_memories memories
python -m src.reconstruct_memories memories --apply
```

### Apply History metadata directly to original files

This changes the original `memories` files. Prefer `build_fixed_memories.py` instead.

```powershell
python -m src.apply_history_metadata
python -m src.apply_history_metadata --apply --assume-export-order
```

### Filename-only date repair

Use only if there is no History JSON. It cannot recover the exact capture time, because filenames contain only a date.

```powershell
python -m src.fix_memory_dates memories --time 12:00:00
python -m src.fix_memory_dates memories --time 12:00:00 --apply
```

### Split files into smaller folders

```powershell
python -m src.split_memories_into_folders memories
python -m src.split_memories_into_folders memories --apply
```

## Technical notes

- JPEG and WebP support EXIF date/GPS. PNG/GIF do not have a reliable writable EXIF GPS format.
- Videos use the included FFmpeg. Video overlay rendering re-encodes the video stream but copies audio.
- Logs are append-only; previous runs remain in `processing.log`.
- Snapchat History JSON does not contain media filenames/UUIDs, so matching uses its export order within the same date and media type. Always review preview logs before `--apply`.
