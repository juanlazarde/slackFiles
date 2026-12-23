import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from slackFiles import app
from slackFiles.config import get_config, validate_token

ROOT = Path(__file__).resolve().parent.parent

# Run in a child process so that modules already imported here do not hide anything
IMPORT_CHECK = """
import requests, dotenv
def fail(*args, **kwargs):
    raise AssertionError("called at import")
requests.get = requests.request = requests.Session.request = dotenv.load_dotenv = fail
import slackFiles.app, slackFiles.config, slackFiles.downloader, slackFiles.logger, slackFiles.slack_api
"""


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        get_config.cache_clear()
        self.addCleanup(get_config.cache_clear)
        patcher = patch("slackFiles.config.load_dotenv")
        patcher.start()
        self.addCleanup(patcher.stop)

    def env(self, **values):
        return patch.dict(os.environ, values, clear=True)


class TestStartup(ConfigTestCase):
    def test_import_needs_no_token_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env = {k: v for k, v in os.environ.items() if k not in ("SLACK_API_TOKEN", "DOWNLOAD_DIR")}
            env["PYTHONPATH"] = str(ROOT)
            for command in (["-c", IMPORT_CHECK], ["-m", "slackFiles.app", "--help"]):
                with self.subTest(command=command[0]):
                    result = subprocess.run(
                        [sys.executable, *command], cwd=tmpdir, env=env, capture_output=True, text=True, timeout=30
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(os.listdir(tmpdir), [])

    def test_tracker_and_log_follow_download_dir(self):
        with self.env(DOWNLOAD_DIR="elsewhere"):
            config = get_config()
        self.assertEqual(config["ID_TRACK_FILE"], Path("elsewhere/.downloaded_file_ids.txt"))
        self.assertEqual(config["LOG_FILE"], Path("elsewhere/download.log"))
        self.assertEqual(config["LEGACY_ID_TRACK_FILE"], Path("slack_downloads/.downloaded_file_ids.txt"))


@patch("slackFiles.config.requests.get")
class TestValidateToken(ConfigTestCase):
    def test_missing_token(self, mock_get):
        with self.env(), self.assertRaisesRegex(EnvironmentError, "Missing SLACK_API_TOKEN"):
            validate_token()
        mock_get.assert_not_called()

    def test_rejected_token(self, mock_get):
        mock_get.return_value.json.return_value = {"ok": False, "error": "invalid_auth"}
        with self.env(SLACK_API_TOKEN="xoxb-test"), self.assertRaisesRegex(EnvironmentError, "invalid_auth"):
            validate_token()

    def test_error_message_hides_token(self, mock_get):
        mock_get.side_effect = requests.exceptions.InvalidHeader("bad header: 'Bearer xoxb-test'")
        with self.env(SLACK_API_TOKEN="xoxb-test"), self.assertRaises(EnvironmentError) as caught:
            validate_token()
        self.assertNotIn("xoxb-test", str(caught.exception))

    def test_app_exits_with_message_and_creates_nothing(self, mock_get):
        with (
            self.env(),
            patch("sys.argv", ["slackfiles", "--dry-run"]),
            patch("slackFiles.app.setup_logger") as mock_setup,
            self.assertRaisesRegex(SystemExit, "Missing SLACK_API_TOKEN"),
        ):
            app.main()
        mock_setup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
