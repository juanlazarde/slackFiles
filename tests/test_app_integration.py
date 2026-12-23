import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import fake_slack  # noqa: F401  (must come before slackFiles)
from slackFiles import app
from slackFiles.slack_api import SlackAPIError


class TestAppIntegration(unittest.TestCase):
    @patch("slackFiles.app.get_all_channels")
    @patch("slackFiles.app.fetch_files_from_channel")
    @patch("slackFiles.app.download_file")
    def test_main_with_mocked_components(self, mock_download, mock_fetch_files, mock_get_channels):
        mock_get_channels.return_value = [
            {"id": "C1", "name": "general"},
        ]
        mock_fetch_files.return_value = [{"id": "F123", "name": "test.txt", "url_private": "https://..."}]

        with (
            patch("slackFiles.app.load_downloaded_ids", return_value=set()),
            patch("slackFiles.app.persist_downloaded_ids") as mock_save,
            patch("slackFiles.app.time.sleep"),
            patch("slackFiles.app.parse_args") as mock_args,
        ):

            mock_args.return_value = MagicMock(debug=True, dry_run=True, channel=None, summary_json=None)
            app.main()

            mock_get_channels.assert_called_once()
            mock_fetch_files.assert_called_once_with("C1")
            mock_download.assert_not_called()  # dry-run
            mock_save.assert_not_called()


def file_info(file_id):
    return {"id": file_id, "name": f"{file_id}.txt"}


class TestProgressTracking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tracker = Path(tmp.name) / "ids.txt"
        self.summary = Path(tmp.name) / "summary.json"

    def run_app(self, files, download=None, dry_run=False, channels=("general",)):
        """files is a list per channel, or a function of the channel ID."""
        chans = [{"id": name, "name": name} for name in channels]
        fetch = files if callable(files) else lambda channel_id: files
        args = MagicMock(debug=False, dry_run=dry_run, channel=None, summary_json=str(self.summary))
        with (
            patch("slackFiles.app.ID_TRACK_FILE", self.tracker),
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
            patch("slackFiles.app.parse_args", return_value=MagicMock(channel=None)),
            self.assertRaises(SystemExit) as caught,
        ):
            app.main()
        self.assertEqual(caught.exception.code, 1)

    def test_same_file_in_two_channels_is_saved_in_both(self):
        mock_download = self.run_app([file_info("F1")], channels=("a", "b"))
        self.assertEqual(mock_download.call_count, 2)


if __name__ == "__main__":
    unittest.main()
