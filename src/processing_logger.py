"""Append-only processing log support for Snapchat Memories reconstruction."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Mapping


class ProcessingLogger:
    """Write independent, timestamped reconstruction events to one log file."""

    def __init__(self, output_dir: Path) -> None:
        output_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.path = output_dir / "processing.log"
        self.logger = logging.getLogger(f"snapchat_memories.{self.run_id}")
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        handler = logging.FileHandler(self.path, mode="a", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        self.logger.addHandler(handler)
        self._handler = handler
        self.logger.info("RUN_ID=%s STARTED", self.run_id)

    def event(self, status: str, fields: Mapping[str, object]) -> None:
        """Append one complete file event; values are kept readable for auditing."""
        details = " | ".join(f"{key}={value}" for key, value in fields.items())
        self.logger.info("RUN_ID=%s STATUS=%s %s", self.run_id, status, details)

    def summary(self, fields: Mapping[str, object]) -> None:
        details = " | ".join(f"{key}={value}" for key, value in fields.items())
        self.logger.info("RUN_ID=%s RUN_SUMMARY %s", self.run_id, details)

    def close(self) -> None:
        self.logger.info("RUN_ID=%s FINISHED", self.run_id)
        self._handler.flush()
        self._handler.close()
        self.logger.removeHandler(self._handler)
