"""Regression test: a second run appends to, rather than replaces, processing.log."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from .processing_logger import ProcessingLogger


class ProcessingLoggerTests(unittest.TestCase):
    def test_second_run_appends_existing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            first = ProcessingLogger(output)
            first.event("SUCCESS", {"source": "first.jpg"})
            first.close()
            first_content = (output / "processing.log").read_text(encoding="utf-8")

            second = ProcessingLogger(output)
            second.event("SUCCESS", {"source": "second.jpg"})
            second.close()
            combined = (output / "processing.log").read_text(encoding="utf-8")

            self.assertIn(first_content, combined)
            self.assertIn("source=second.jpg", combined)


if __name__ == "__main__":
    unittest.main()
