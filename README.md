# Snapchat Memories Tools

These scripts help organize a Snapchat Memories export, restore dates, add available time/location metadata, and combine Snapchat main media with overlay files.

**Important:** keep an untouched backup of your export. Every script below starts in preview mode. Read the preview before using `--apply`, because `--apply` changes or moves files.

## First-time setup

Open PowerShell in this project folder, then create and activate a virtual environment:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, run this only for the current PowerShell window, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

Install the required Python packages:

```powershell
python -m pip install -r requirements.txt
```

For video work, this project already includes `tools\ffmpeg.exe`. Do not delete it. Confirm it works:

```powershell
.\tools\ffmpeg.exe -version
```

If `tools\ffmpeg.exe` is missing after copying the project to another laptop, download an FFmpeg Essentials build from <https://www.gyan.dev/ffmpeg/builds/> and put `ffmpeg.exe` in the `tools` folder.

## Your folder layout

The usual layout is:

```text
snapchat memories/               # Extract all zip file snapchat provides
|-- memories/                    # Downloaded media and memories.html
|-- json/memories_history.json   # Snapchat History data
|-- requirements.txt
`-- scripts...
```

Run all commands below from this project folder.

## Repeat this for a friend's Snapchat export

Follow these steps in this exact order. Work on a copy of their export, not their only copy.

1. Copy this whole project folder to their laptop, including the `tools` folder and `tools\ffmpeg.exe`.
2. Extract the Snapchat ZIP into the project folder so these two items exist:

   ```text
   memories\memories.html
   json\memories_history.json
   ```

3. Open PowerShell in the project folder. Create/activate the virtual environment and install packages using the commands in **First-time setup** above.
4. Confirm the files exist before changing anything:

   ```powershell
   Test-Path memories\memories.html
   Test-Path json\memories_history.json
   Test-Path tools\ffmpeg.exe
   ```

   All three commands should print `True`.

5. Preview the History date/time/location matching. This does not change media:

   ```powershell
   python apply_history_metadata.py
   Get-Content memories\history_metadata.log -Tail 50
   ```

6. If the preview log looks correct, write the real dates, Pakistan time, and available GPS locations:

   ```powershell
   python apply_history_metadata.py --apply --assume-export-order
   ```

7. Preview and then move only complete main/overlay pairs:

   ```powershell
   python move_overlay_pairs.py memories
   python move_overlay_pairs.py memories --apply
   ```

8. Preview and then reconstruct the moved overlay pairs:

   ```powershell
   python reconstruct_memories.py memories
   python reconstruct_memories.py memories --apply
   ```

9. Check the result and logs:

   ```powershell
   Get-ChildItem memories\reconstructed -Recurse -File
   Get-Content memories\reconstructed\processing.log -Tail 50
   ```

Do not run `fix_memory_dates.py` or `embed_memory_dates.py` before step 6. They can replace unknown times with a generic time such as `12:00`.

## 1. Move main files and overlay files together

Use this when you want to separate files that have a matching Snapchat overlay. It moves both files only when they have the same base name:

```text
2018-06-16_<uuid>-main.jpg
2018-06-16_<uuid>-overlay.png
```

Preview what will move:

```powershell
python move_overlay_pairs.py memories
```

Move complete pairs to `memories\Overlay files\`:

```powershell
python move_overlay_pairs.py memories --apply
```

Files without a matching partner stay where they are. The script never overwrites an existing destination file.

## 2. Reconstruct photos and videos with overlays

This creates a separate reconstructed copy of each exact main/overlay pair. Your original files are not changed.

Preview:

```powershell
python reconstruct_memories.py memories
```

Create reconstructed files in `memories\reconstructed\`:

```powershell
python reconstruct_memories.py memories --apply
```

Use another output folder if wanted:

```powershell
python reconstruct_memories.py memories --output Reconstructed --apply
```

The script skips files already created in the output folder, so it is safe to run again. Read `memories\reconstructed\processing.log` to see successes, skips, and errors.

If you used script 3 after reconstructing, refresh metadata in existing reconstructed photos from their corrected source files:

```powershell
python reconstruct_memories.py memories --apply --refresh-existing-metadata
```

## 3. Add correct History date, Pakistan time, and location

This reads:

- `memories\memories.html` for exact downloaded filenames and dates.
- `json\memories_history.json` for UTC time and GPS location.

It converts UTC to Pakistan time (`UTC+05:00`) for photo EXIF dates. It works even when Windows Python does not include the timezone database, because Pakistan uses the required fixed `UTC+05:00` offset. First preview every proposed match:

```powershell
python apply_history_metadata.py
```

Read the log before changing files:

```powershell
Get-Content memories\history_metadata.log -Tail 50
```

Then write the metadata:

```powershell
python apply_history_metadata.py --apply --assume-export-order
```

The extra `--assume-export-order` is required because Snapchat's History JSON does not contain the media filename or UUID. The script matches files using the export order within the same date and media type. Missing files, missing dates, and unsupported formats are skipped and recorded in the log.

## 4. Restore only Windows file dates from filenames

Use this only when you do not have the exact time. Snapchat filenames contain a date but not a time, so this gives every file the chosen time on its filename date.

Preview:

```powershell
python fix_memory_dates.py memories --time 12:00:00
```

Apply the dates:

```powershell
python fix_memory_dates.py memories --time 12:00:00 --apply
```

Do **not** use this if you want the real per-file Pakistan time from History JSON. Use script 3 instead.

## 5. Write existing verified timestamps into media metadata

This uses a file's existing modified time only when that file's date agrees with its Snapchat filename.

Do not run this after `fix_memory_dates.py` if you need original times: it will use the chosen file time (such as 12:00) because the original per-file time is already gone. Use script 3 to restore the exact History JSON time and location.

Preview:

```powershell
python embed_memory_dates.py memories
```

Write metadata and Windows dates:

```powershell
python embed_memory_dates.py memories --apply
```

Set only Windows Date created and Date modified, without rewriting media metadata:

```powershell
python embed_memory_dates.py memories --created-only --apply
```

## 6. Split many media files into smaller folders

Use this when you have many files and want folders of 1,000 files each.

Preview:

```powershell
python split_memories_into_folders.py memories
```

Move the files:

```powershell
python split_memories_into_folders.py memories --apply
```

Use 500 files per folder instead:

```powershell
python split_memories_into_folders.py memories --batch-size 500 --apply
```

## Technical notes

- Images are handled with Pillow and piexif. JPEG and WebP can receive EXIF dates and GPS. PNG and GIF do not have a reliable writable EXIF GPS format, so this limitation is logged.
- Videos use FFmpeg/FFprobe. Video reconstruction re-encodes video to place the overlay on every frame but copies audio without re-encoding. Video timestamps and locations are written as container metadata.
- `processing.log` and `history_metadata.log` always use append mode: old log entries are kept.
- Overlay matching is exact: files must share the same base name and be in the same relative folder.
- `apply_history_metadata.py` is necessarily order-based because Snapchat's History JSON does not provide a filename/UUID connection to each record. Always inspect its preview log before applying metadata.
