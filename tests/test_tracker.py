# tests/test_tracker.py
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from slackFiles.tracker import load_downloaded_ids, persist_downloaded_ids


class TestTracker(unittest.TestCase):
    def test_load_and_persist_ids(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "ids.txt"
            ids_to_save = {"a", "b", "c"}

            persist_downloaded_ids(ids_to_save, file_path)
            loaded_ids = load_downloaded_ids(file_path)

            self.assertEqual(loaded_ids, ids_to_save)

    def test_failed_save_keeps_old_tracker(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "ids.txt"
            persist_downloaded_ids({"a"}, file_path)

            with patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
                persist_downloaded_ids({"a", "b"}, file_path)

            self.assertEqual(load_downloaded_ids(file_path), {"a"})
            self.assertEqual([p.name for p in Path(tmpdir).iterdir()], ["ids.txt"])


if __name__ == "__main__":
    unittest.main()
