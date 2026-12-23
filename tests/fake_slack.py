"""Load the config with a fake token so tests never call Slack.

Import this before anything from slackFiles.
"""

import os
from unittest.mock import patch

from slackFiles.config import get_config

with patch.dict(os.environ, {"SLACK_API_TOKEN": "xoxb-test"}), patch("requests.get") as mock_get:
    mock_get.return_value.json.return_value = {"ok": True}
    get_config()
