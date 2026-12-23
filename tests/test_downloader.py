# tests/test_downloader.py
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fake_slack  # noqa: F401  (must come before slackFiles)
from slackFiles.downloader import HEADERS, download_file, get_unique_filename


class TestDownloader(unittest.TestCase):
    def test_returns_new_filename_if_not_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            result = get_unique_filename("example.txt", tmp_path)
            self.assertEqual(result.name, "example.txt")

    def test_appends_increment_if_file_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            (tmp_path / "example.txt").touch()
            (tmp_path / "example_1.txt").touch()
            result = get_unique_filename("example.txt", tmp_path)
            self.assertEqual(result.name, "example_2.txt")

    def test_raises_error_if_too_many_versions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            for i in range(10000):
                name = f"example_{i}.txt" if i else "example.txt"
                (tmp_path / name).touch()
            with self.assertRaises(RuntimeError):
                get_unique_filename("example.txt", tmp_path)


class TestDownloadFileToken(unittest.TestCase):
    def sent_headers(self, url):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("slackFiles.downloader.DOWNLOAD_DIR", Path(tmpdir)):
                with patch("slackFiles.downloader.requests.get") as mock_get:
                    mock_get.return_value.status_code = 200
                    mock_get.return_value.iter_content.return_value = [b"data"]
                    download_file({"id": "F1", "name": "f", "url_private": url}, "general", logging.getLogger("test"))
        mock_get.assert_called_once()
        self.assertEqual(mock_get.call_args.args, (url,))
        return mock_get.call_args.kwargs["headers"]

    def test_sends_token_to_slack_over_https(self):
        for url in (
            "https://files.slack.com/f",
            "https://slack.com/f",
            "https://FILES.SLACK.COM/f",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.sent_headers(url), HEADERS)

    def test_downloads_other_urls_without_token(self):
        for url in (
            "https://evil.example/x?slack.com",
            "https://evil.example/slack.com/f",
            "https://slack.com.evil.example/f",
            "https://evilslack.com/f",
            "https://files.slack.com@evil.example/f",
            "http://files.slack.com/f",
            "https://evil.example\\@files.slack.com/f",
            "https://evil.example\\.slack.com/f",
            "https://[slack.com/f",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.sent_headers(url), {})


class TestDownloadFileResult(unittest.TestCase):
    def download(self, status):
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch("slackFiles.downloader.DOWNLOAD_DIR", Path(tmpdir)),
                patch("slackFiles.downloader.requests.get") as mock_get,
                patch("slackFiles.downloader.time.sleep"),
            ):
                mock_get.return_value.status_code = status
                mock_get.return_value.headers = {}
                mock_get.return_value.iter_content.return_value = [b"data"]
                info = {"id": "F1", "name": "f", "url_private": "https://files.slack.com/f"}
                return download_file(info, "general", logging.getLogger("test"))

    def test_true_only_when_saved(self):
        self.assertIs(self.download(200), True)
        for status in (404, 500):
            with self.subTest(status=status):
                self.assertIs(self.download(status), False)


if __name__ == "__main__":
    unittest.main()
