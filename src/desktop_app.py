"""Windows desktop interface for the Snapchat Memories processor.

The application never alters the selected ZIP.  Every run is extracted and
written to a new timestamped folder chosen by the user.
"""

from __future__ import annotations

import queue
import threading
import traceback
import zipfile
import os
from datetime import datetime
from pathlib import Path, PurePosixPath
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .build_fixed_memories import main as build_memories


MAX_ARCHIVE_FILES = 250_000
MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024 * 1024


def safe_extract(zip_path: Path, destination: Path, report: callable) -> None:
    """Extract a ZIP after rejecting path traversal and implausibly large exports."""
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        total_size = sum(item.file_size for item in members)
        if len(members) > MAX_ARCHIVE_FILES:
            raise ValueError(f"ZIP contains too many files ({len(members):,}).")
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("ZIP expands beyond the 250 GB safety limit.")
        for item in members:
            name = item.filename.replace("\\", "/")
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("ZIP contains an unsafe file path and was not extracted.")
        for number, item in enumerate(members, start=1):
            archive.extract(item, destination)
            if number == 1 or number == len(members) or number % 100 == 0:
                report(f"Extracting the Snapchat export: {number:,}/{len(members):,} files")


def locate_export(extracted: Path) -> tuple[Path, Path]:
    """Locate Snapchat's media HTML and History JSON in normal ZIP layouts."""
    histories = list(extracted.rglob("memories_history.json"))
    html_files = list(extracted.rglob("*.html"))
    if not histories or not html_files:
        raise ValueError("This ZIP does not contain both Snapchat Memories HTML files and memories_history.json.")
    media_dir = Path(os.path.commonpath([str(path.parent) for path in html_files]))
    return media_dir, histories[0]


class MemoriesApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Snapchat Memories Fixer")
        self.minsize(700, 480)
        self.zip_path = tk.StringVar()
        self.destination = tk.StringVar()
        self.confirmed = tk.BooleanVar()
        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._build_screen()
        self.after(100, self._drain_events)

    def _build_screen(self) -> None:
        content = ttk.Frame(self, padding=18)
        content.grid(sticky="nsew")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        content.columnconfigure(1, weight=1)
        ttk.Label(content, text="Snapchat Memories Fixer", font=("Segoe UI", 18, "bold")).grid(columnspan=3, sticky="w")
        ttk.Label(content, text="Choose your downloaded Snapchat ZIP. Your original ZIP and its files are never changed.", wraplength=650).grid(columnspan=3, row=1, pady=(4, 18), sticky="w")
        self._path_row(content, 2, "Snapchat export ZIP", self.zip_path, self._choose_zip)
        self._path_row(content, 3, "Save results in", self.destination, self._choose_destination)
        ttk.Checkbutton(content, variable=self.confirmed, text="I understand matching uses Snapchat export order; create the corrected files.").grid(columnspan=3, row=4, pady=(12, 10), sticky="w")
        self.start_button = ttk.Button(content, text="Process ZIP", command=self._start)
        self.start_button.grid(columnspan=3, row=5, sticky="ew")
        self.progress = ttk.Progressbar(content, mode="indeterminate")
        self.progress.grid(columnspan=3, row=6, pady=(12, 4), sticky="ew")
        self.status = tk.StringVar(value="Waiting for a Snapchat ZIP.")
        ttk.Label(content, textvariable=self.status, wraplength=650).grid(columnspan=3, row=7, sticky="w")
        self.log = tk.Text(content, height=13, state="disabled", wrap="word")
        self.log.grid(columnspan=3, row=8, pady=(8, 0), sticky="nsew")
        content.rowconfigure(8, weight=1)

    def _path_row(self, parent: ttk.Frame, row: int, label: str, value: tk.StringVar, command: callable) -> None:
        ttk.Label(parent, text=label).grid(column=0, row=row, padx=(0, 8), pady=5, sticky="w")
        ttk.Entry(parent, textvariable=value).grid(column=1, row=row, pady=5, sticky="ew")
        ttk.Button(parent, text="Browse…", command=command).grid(column=2, row=row, padx=(8, 0), pady=5)

    def _choose_zip(self) -> None:
        selected = filedialog.askopenfilename(title="Select Snapchat export ZIP", filetypes=[("ZIP files", "*.zip")])
        if selected:
            self.zip_path.set(selected)

    def _choose_destination(self) -> None:
        selected = filedialog.askdirectory(title="Select a folder for the new corrected library")
        if selected:
            self.destination.set(selected)

    def _start(self) -> None:
        archive_text, destination_text = self.zip_path.get().strip(), self.destination.get().strip()
        archive, destination = Path(archive_text), Path(destination_text)
        if not archive_text or not archive.is_file() or archive.suffix.lower() != ".zip":
            messagebox.showerror("Choose a ZIP", "Select the Snapchat ZIP file first.")
            return
        if not destination_text or not destination.is_dir():
            messagebox.showerror("Choose a destination", "Select an existing folder in which to save the results.")
            return
        if not self.confirmed.get():
            messagebox.showwarning("Confirmation required", "Confirm the export-order matching before creating files.")
            return
        self.start_button.configure(state="disabled")
        self.progress.start(12)
        threading.Thread(target=self._run, args=(archive, destination), daemon=True).start()

    def _report(self, message: str) -> None:
        self.events.put(("status", message))

    def _run(self, archive: Path, destination: Path) -> None:
        try:
            run_folder = destination / f"Snapchat_Memories_{datetime.now():%Y%m%d_%H%M%S_%f}"
            extracted = run_folder / "extracted_export"
            output = run_folder / "fixed_memories"
            failed = run_folder / "failed_memories"
            self._report("Checking the ZIP for safe extraction…")
            safe_extract(archive, extracted, self._report)
            self._report("Finding Snapchat Memories pages and History JSON…")
            media_dir, history = locate_export(extracted)
            self._report("Applying verified timestamps, location metadata, and overlays…")
            result = build_memories([
                "--media-dir", str(media_dir), "--history", str(history), "--output", str(output),
                "--failed-output", str(failed), "--apply", "--assume-export-order",
            ], progress_callback=lambda progress: self._report(str(progress["message"])))
            if result:
                raise RuntimeError("Some files could not be processed. Review processing.log and failed_memories.")
            self.events.put(("complete", run_folder))
        except BaseException as error:
            self.events.put(("error", f"{error}\n\n{traceback.format_exc()}"))

    def _drain_events(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "status":
                    self.status.set(str(value))
                    self.log.configure(state="normal")
                    self.log.insert("end", f"{value}\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                elif kind == "complete":
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    self.status.set("Completed successfully.")
                    messagebox.showinfo("Completed", f"Your corrected library is ready:\n{value / 'fixed_memories'}")
                elif kind == "error":
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    self.status.set("Processing stopped. See the message for details.")
                    messagebox.showerror("Processing stopped", str(value).split("\n\n", 1)[0])
        except queue.Empty:
            pass
        self.after(100, self._drain_events)


def main() -> None:
    MemoriesApp().mainloop()


if __name__ == "__main__":
    main()
