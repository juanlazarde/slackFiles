# tests/test_downloader.py
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from slackFiles.downloader import USER_AGENT, download_file, get_unique_filename

HEADERS = {"Authorization": "Bearer xoxb-test"}


def fake_config(download_dir):
    config = {"DOWNLOAD_DIR": Path(download_dir), "HEADERS": HEADERS}
    return patch("slackFiles.downloader.get_config", return_value=config)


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
            with fake_config(tmpdir):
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
                self.assertEqual(self.sent_headers(url), {"User-Agent": USER_AGENT, **HEADERS})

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
                self.assertEqual(self.sent_headers(url), {"User-Agent": USER_AGENT})


class TestDownloadFileResult(unittest.TestCase):
    def download(self, status):
        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                fake_config(tmpdir),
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


def response(status=200, headers=None, chunks=(b"data",)):
    resp = requests.Response()
    resp.status_code = status
    resp.headers.update(headers or {})
    resp.iter_content = lambda size: iter_chunks(chunks)
    return resp


def iter_chunks(chunks):
    for chunk in chunks:
        if isinstance(chunk, BaseException):
            raise chunk
        yield chunk


class TestReliableDownloads(unittest.TestCase):
    SLACK_URL = "https://files.slack.com/f"

    def download(self, *responses, **info):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "general"
        info = {"id": "F1", "name": "f.txt", "url_private": self.SLACK_URL, **info}
        with (
            fake_config(tmp.name),
            patch("slackFiles.downloader.requests.get", side_effect=list(responses)) as self.mock_get,
            patch("slackFiles.downloader.time.sleep") as self.mock_sleep,
        ):
            return download_file(info, "general", logging.getLogger("test"))

    def saved(self):
        return sorted(p.name for p in self.folder.iterdir())

    def sleeps(self):
        return [c.args[0] for c in self.mock_sleep.call_args_list]

    def test_honors_retry_after(self):
        for status in (429, 503):
            with self.subTest(status=status):
                self.assertTrue(self.download(response(status, {"Retry-After": "9"}), response()))
                self.assertEqual(self.sleeps(), [9])

    def test_non_integer_retry_after_uses_default(self):
        self.assertTrue(self.download(response(429, {"Retry-After": "soon"}), response()))
        self.assertEqual(self.sleeps(), [2])

    def test_retries_temporary_statuses(self):
        for status in (408, 429, 500, 502, 503, 504):
            with self.subTest(status=status):
                self.assertTrue(self.download(response(status), response()))

    def test_stops_after_max_retries_without_final_sleep(self):
        with self.assertLogs("test", "ERROR") as logs:
            self.assertFalse(self.download(*[response(500)] * 3))
        self.assertEqual(self.sleeps(), [2, 4])
        self.assertEqual(len(logs.records), 1)

    def test_other_status_fails_at_once(self):
        self.assertFalse(self.download(response(410)))
        self.assertEqual(self.sleeps(), [])

    def test_broken_stream_leaves_no_file(self):
        broken = response(chunks=(b"half", requests.ConnectionError("cut")))
        self.assertFalse(self.download(broken, broken, broken))
        self.assertEqual(self.saved(), [])

    def test_interrupt_leaves_no_file(self):
        with self.assertRaises(KeyboardInterrupt):
            self.download(response(chunks=(b"half", KeyboardInterrupt())))
        self.assertEqual(self.saved(), [])

    def test_slack_html_page_is_a_failure(self):
        html = {"Content-Type": "text/html; charset=utf-8"}
        with self.assertLogs("test", "ERROR") as logs:
            self.assertFalse(self.download(response(headers=html)))
        self.assertIn("files:read", logs.output[0])
        self.assertEqual(self.saved(), [])

    def test_expected_html_is_saved(self):
        html = {"Content-Type": "text/html"}
        for info in ({"mimetype": "text/html"}, {"filetype": "html"}, {"url_private": "https://example.com/"}):
            with self.subTest(info=info):
                self.assertTrue(self.download(response(headers=html), **info))
                self.assertEqual(self.saved(), ["f.txt"])

    def test_empty_name_falls_back_to_id(self):
        for name in (None, ""):
            with self.subTest(name=name):
                self.assertTrue(self.download(response(), name=name))
                self.assertEqual(self.saved(), ["F1"])


class TestLinkFileName(unittest.TestCase):
    def test_unusable_title_falls_back_to_sanitized_url(self):
        url = "https://example.com/a"
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("slackFiles.downloader.get_config", return_value={"DOWNLOAD_DIR": Path(tmpdir), "HEADERS": {}}):
                with patch("slackFiles.downloader.requests.get") as mock_get:
                    mock_get.return_value.status_code = 200
                    mock_get.return_value.headers = {}
                    mock_get.return_value.iter_content.return_value = [b"data"]
                    info = {"id": url, "name": "...", "external_url": url}
                    self.assertTrue(download_file(info, "general", logging.getLogger("test")))
            self.assertEqual([p.name for p in Path(tmpdir, "general").iterdir()], ["https___example.com_a"])


if __name__ == "__main__":
    unittest.main()
