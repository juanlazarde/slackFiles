import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from slackFiles import app
from slackFiles.logger import logger
from slackFiles.slack_api import SlackAPIError


def file_info(file_id):
    return {"id": file_id, "name": f"{file_id}.txt"}


class AppTestCase(unittest.TestCase):
    """Runs the app in a temporary folder with a fake config, never calling Slack."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.tracker = self.tmp / "ids.txt"
        self.summary = self.tmp / "summary.json"
        self.config = {
            "ID_TRACK_FILE": self.tracker,
            "LEGACY_ID_TRACK_FILE": self.tmp / "old" / "ids.txt",
            "LOG_FILE": self.tmp / "download.log",
            "DOWNLOAD_THROTTLE": 0,
            "DEBUG_MODE": False,
        }
        for target in ("slackFiles.app.get_config", "slackFiles.app.validate_token"):
            patcher = patch(target, return_value=self.config)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.close_log)

    def close_log(self):
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)

    def run_app(self, files, download=None, dry_run=False, debug=False, channels=("general",)):
        """files is a list per channel, or a function of the channel ID."""
        chans = [{"id": name, "name": name} for name in channels]
        fetch = files if callable(files) else lambda channel_id: files
        args = MagicMock(debug=debug, dry_run=dry_run, channel=None, summary_json=str(self.summary))
        with (
            patch("slackFiles.app.get_all_channels", return_value=chans),
            patch("slackFiles.app.fetch_files_from_channel", side_effect=fetch),
            patch("slackFiles.app.download_file", side_effect=download or (lambda *a: True)) as mock_download,
            patch("slackFiles.app.parse_args", return_value=args),
            patch("slackFiles.app.time.sleep"),
        ):
            app.main()
        return mock_download

    def recorded(self):
        return set(self.tracker.read_text(encoding="utf-8").split())

    def counts(self):
        return json.loads(self.summary.read_text())


class TestAppIntegration(AppTestCase):
    def test_main_with_mocked_components(self):
        args = MagicMock(debug=True, dry_run=True, channel=None, summary_json=None)
        with (
            patch("slackFiles.app.get_all_channels", return_value=[{"id": "C1", "name": "general"}]) as mock_channels,
            patch("slackFiles.app.fetch_files_from_channel", return_value=[file_info("F123")]) as mock_fetch,
            patch("slackFiles.app.download_file") as mock_download,
            patch("slackFiles.app.persist_downloaded_ids") as mock_save,
            patch("slackFiles.app.parse_args", return_value=args),
            patch("slackFiles.app.time.sleep"),
        ):
            app.main()

        mock_channels.assert_called_once()
        mock_fetch.assert_called_once_with("C1")
        mock_download.assert_not_called()  # dry-run
        mock_save.assert_not_called()


class TestProgressTracking(AppTestCase):
    def test_dry_run_leaves_tracker_alone(self):
        self.run_app([file_info("F1")], dry_run=True)
        self.assertFalse(self.tracker.exists())

        self.tracker.write_bytes(b"OLD\n")
        mock_download = self.run_app([file_info("F1")], dry_run=True)
        self.assertEqual(self.tracker.read_bytes(), b"OLD\n")
        self.assertEqual(self.counts()["downloaded"], 1)
        mock_download.assert_not_called()

    def test_failed_download_is_not_recorded(self):
        self.run_app([file_info("F1"), file_info("F2")], download=[False, True])
        self.assertEqual(self.recorded(), {"F2"})
        self.assertEqual(self.counts()["downloaded"], 1)
        self.assertEqual(self.counts()["failed"], 1)

    def test_unexpected_error_does_not_abandon_channel(self):
        self.run_app([file_info("F1"), file_info("F2")], download=[ValueError("boom"), True])
        self.assertEqual(self.recorded(), {"F2"})
        self.assertEqual(self.counts()["failed"], 1)

    def test_interrupt_keeps_earlier_files(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_app([file_info("F1"), file_info("F2")], download=[True, KeyboardInterrupt])
        self.assertEqual(self.recorded(), {"F1"})

    def test_unlisted_channel_is_counted(self):
        def fetch(channel_id):
            if channel_id == "bad":
                raise ValueError("boom")
            return [file_info("F1")]

        self.run_app(fetch, channels=("bad", "good"))
        self.assertEqual(self.counts()["channels_failed"], 1)
        self.assertEqual(self.counts()["downloaded"], 1)

    def test_partial_listing_still_downloads_found_files(self):
        def fetch(channel_id):
            error = SlackAPIError("ratelimited")
            error.files = [file_info("F1")]
            raise error

        self.run_app(fetch)
        self.assertEqual(self.recorded(), {"F1"})
        self.assertEqual(self.counts()["channels_failed"], 1)

    def test_channel_list_failure_exits_non_zero(self):
        with (
            patch("slackFiles.app.get_all_channels", side_effect=SlackAPIError("invalid_auth")),
            patch("slackFiles.app.load_downloaded_ids", return_value=set()),
            patch("slackFiles.app.parse_args", return_value=MagicMock(channel=None, debug=False, dry_run=False)),
            self.assertRaises(SystemExit) as caught,
        ):
            app.main()
        self.assertEqual(caught.exception.code, 1)

    def test_same_file_in_two_channels_is_saved_in_both(self):
        mock_download = self.run_app([file_info("F1")], channels=("a", "b"))
        self.assertEqual(mock_download.call_count, 2)


class TestStartup(AppTestCase):
    def test_copies_old_tracker_without_touching_it(self):
        old = self.config["LEGACY_ID_TRACK_FILE"]
        old.parent.mkdir()
        old.write_bytes(b"F1\n")

        mock_download = self.run_app([file_info("F1")])
        mock_download.assert_not_called()
        self.assertEqual(self.recorded(), {"F1"})
        self.assertEqual(old.read_bytes(), b"F1\n")

    def test_dry_run_reads_old_tracker_without_writing(self):
        old = self.config["LEGACY_ID_TRACK_FILE"]
        old.parent.mkdir()
        old.write_bytes(b"F1\n")

        self.run_app([file_info("F1")], dry_run=True)
        self.assertEqual(self.counts()["skipped"], 1)
        self.assertFalse(self.tracker.exists())

    def test_debug_messages(self):
        for debug, debug_mode, level in (
            (False, False, logging.INFO),
            (True, False, logging.DEBUG),
            (False, True, logging.DEBUG),
        ):
            with self.subTest(debug=debug, debug_mode=debug_mode):
                self.config["DEBUG_MODE"] = debug_mode
                mock_download = self.run_app([], debug=debug, channels=("a", "b"))
                self.assertEqual(logger.level, level)
                mock_download.assert_not_called()

    def test_only_debug_flag_limits_channels(self):
        self.config["DEBUG_MODE"] = True
        self.assertEqual(self.run_app([file_info("F1")], channels=("a", "b")).call_count, 2)
        self.tracker.unlink()
        self.assertEqual(self.run_app([file_info("F1")], debug=True, channels=("a", "b")).call_count, 1)


if __name__ == "__main__":
    unittest.main()
