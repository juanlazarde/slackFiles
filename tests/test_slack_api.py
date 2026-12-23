import json
import unittest
from unittest.mock import MagicMock, patch

import requests

from slackFiles import slack_api

CONFIG = {
    "HEADERS": {"Authorization": "Bearer xoxb-test"},
    "SLACK_API_BASE_URL": "https://slack.com/api",
    "MAX_API_ITERATIONS": 100,
}
fake_config = patch("slackFiles.slack_api.get_config", return_value=CONFIG)


@fake_config
class TestSlackAPI(unittest.TestCase):
    @patch("slackFiles.slack_api.requests.get")
    def test_get_all_channels_success(self, mock_get, _config):
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {
            "ok": True,
            "channels": [
                {"id": "C1", "name": "general", "is_member": True},
                {"id": "C2", "name": "random", "is_member": False},
            ],
            "response_metadata": {"next_cursor": ""},
        }
        mock_get.return_value = mock_response

        result = slack_api.get_all_channels()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "general")

    @patch("slackFiles.slack_api.requests.get")
    def test_fetch_files_from_channel(self, mock_get, _config):
        mock_response = MagicMock(status_code=200)
        mock_response.json.return_value = {
            "ok": True,
            "messages": [
                {
                    "files": [{"id": "F123", "name": "file.txt", "url_private": "https://..."}],
                    "attachments": [{"title": "external file", "original_url": "https://example.com"}],
                }
            ],
            "response_metadata": {"next_cursor": ""},
        }
        mock_get.return_value = mock_response

        result = slack_api.fetch_files_from_channel("C123")
        self.assertEqual(len(result), 2)
        self.assertTrue(any(f["id"] == "F123" for f in result))
        self.assertTrue(any("external_url" in f for f in result))


def response(status=200, headers=None, **data):
    resp = requests.Response()
    resp.status_code = status
    resp.headers.update(headers or {})
    resp._content = json.dumps(data).encode()
    return resp


def page(*file_ids, cursor=""):
    messages = [{"files": [{"id": file_id}]} for file_id in file_ids]
    return response(ok=True, messages=messages, response_metadata={"next_cursor": cursor})


@fake_config
@patch("slackFiles.downloader.time.sleep")
@patch("slackFiles.slack_api.requests.get")
class TestListingRetries(unittest.TestCase):
    def test_retries_429_after_retry_after(self, mock_get, mock_sleep, _config):
        mock_get.side_effect = [response(429, {"Retry-After": "7"}), page("F1")]
        self.assertEqual([f["id"] for f in slack_api.fetch_files_from_channel("C1")], ["F1"])
        mock_sleep.assert_called_once_with(7)

    def test_retries_server_and_network_errors(self, mock_get, mock_sleep, _config):
        mock_get.side_effect = [response(502), requests.ConnectionError("down"), page("F1")]
        self.assertEqual(len(slack_api.fetch_files_from_channel("C1")), 1)

    def test_final_failure_raises_with_files_found_so_far(self, mock_get, mock_sleep, _config):
        mock_get.side_effect = [page("F1", cursor="next")] + [response(500)] * 3
        with self.assertRaises(slack_api.SlackAPIError) as caught:
            slack_api.fetch_files_from_channel("C1")
        self.assertEqual([f["id"] for f in caught.exception.files], ["F1"])
        self.assertEqual(mock_get.call_count, 4)

    def test_ok_false_raises_at_once(self, mock_get, mock_sleep, _config):
        mock_get.return_value = response(ok=False, error="missing_scope")
        with self.assertRaisesRegex(slack_api.SlackAPIError, "missing_scope"):
            slack_api.get_all_channels()
        mock_get.assert_called_once()


def messages(*items, cursor=""):
    return response(ok=True, messages=list(items), response_metadata={"next_cursor": cursor})


def message(*file_ids, **fields):
    return {"files": [{"id": file_id} for file_id in file_ids], **fields}


@fake_config
@patch("slackFiles.downloader.time.sleep")
@patch("slackFiles.slack_api.requests.get")
class TestThreadFiles(unittest.TestCase):
    PARENT = message("F1", ts="1.0", thread_ts="1.0", reply_count=2)

    def ids(self, files):
        return [f["id"] for f in files]

    def test_collects_every_page_of_replies_once(self, mock_get, mock_sleep, _config):
        link = {"original_url": "https://example.com/doc"}
        mock_get.side_effect = [
            messages(self.PARENT, message("F4", ts="0.5")),
            messages(self.PARENT, message("F2"), cursor="next"),
            messages(self.PARENT, message("F3", attachments=[link])),
        ]
        files = slack_api.fetch_files_from_channel("C1")

        self.assertEqual(self.ids(files), ["F1", "F2", "F3", "https://example.com/doc", "F4"])
        calls = mock_get.call_args_list
        self.assertTrue(calls[1].args[0].endswith("/conversations.replies"))
        self.assertEqual(calls[1].kwargs["params"], {"channel": "C1", "ts": "1.0", "limit": 200})
        self.assertEqual(calls[2].kwargs["params"]["cursor"], "next")
        self.assertEqual(mock_sleep.call_count, 2)

    def test_skips_previews_of_slack_messages(self, mock_get, mock_sleep, _config):
        shared = {"is_msg_unfurl": True, "original_url": "https://team.slack.com/archives/C1/p1"}
        link = {"original_url": "https://example.com/doc"}
        mock_get.return_value = messages(message("F1", attachments=[shared, link]))
        self.assertEqual(self.ids(slack_api.fetch_files_from_channel("C1")), ["F1", "https://example.com/doc"])

    def test_message_without_replies_is_not_looked_up(self, mock_get, mock_sleep, _config):
        mock_get.return_value = messages(message("F1", ts="1.0", reply_count=0))
        slack_api.fetch_files_from_channel("C1")
        mock_get.assert_called_once()

    def test_failed_thread_keeps_the_rest_of_the_channel(self, mock_get, mock_sleep, _config):
        mock_get.side_effect = [
            messages(self.PARENT, cursor="older"),
            response(ok=False, error="thread_not_found"),
            messages(message("F9")),
        ]
        with self.assertRaisesRegex(slack_api.SlackAPIError, "thread_not_found") as caught:
            slack_api.fetch_files_from_channel("C1")
        self.assertEqual(self.ids(caught.exception.files), ["F1", "F9"])

    def test_iteration_limit_applies_per_thread(self, mock_get, mock_sleep, _config):
        mock_get.side_effect = [
            messages(self.PARENT),
            messages(message("F2"), cursor="more"),
            messages(message("F3"), cursor="more"),
        ]
        with (
            patch.dict(CONFIG, {"MAX_API_ITERATIONS": 2}),
            self.assertLogs("slack_downloader", "WARNING") as logs,
        ):
            files = slack_api.fetch_files_from_channel("C1")
        self.assertEqual(self.ids(files), ["F1", "F2", "F3"])
        self.assertIn("iteration limit", logs.output[0])


if __name__ == "__main__":
    unittest.main()
