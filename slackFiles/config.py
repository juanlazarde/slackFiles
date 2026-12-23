# config.py

import os
from functools import lru_cache
from pathlib import Path

import requests
from dotenv import load_dotenv

TRACK_FILE_NAME = ".downloaded_file_ids.txt"


@lru_cache()
def get_config():
    """Read the settings. Makes no network call and creates no files."""
    load_dotenv()
    token = os.getenv("SLACK_API_TOKEN")
    download_dir = Path(os.getenv("DOWNLOAD_DIR", "slack_downloads"))

    return {
        "SLACK_TOKEN": token,
        "HEADERS": {"Authorization": f"Bearer {token}"} if token else {},
        "SLACK_API_BASE_URL": os.getenv("SLACK_API_BASE_URL", "https://slack.com/api"),
        "DOWNLOAD_DIR": download_dir,
        "ID_TRACK_FILE": download_dir / TRACK_FILE_NAME,
        "LEGACY_ID_TRACK_FILE": Path("slack_downloads") / TRACK_FILE_NAME,
        "LOG_FILE": download_dir / "download.log",
        "MAX_API_ITERATIONS": 100,
        "DOWNLOAD_THROTTLE": float(os.getenv("DOWNLOAD_THROTTLE", "0.2")),
        "DEBUG_MODE": os.getenv("DEBUG_MODE", "false").lower() == "true",
    }


def validate_token() -> None:
    """Ask Slack whether the token works. Raises EnvironmentError if it does not."""
    config = get_config()
    if not config["SLACK_TOKEN"]:
        raise EnvironmentError("Missing SLACK_API_TOKEN. Set it in the environment or in .env.")

    try:
        url = f"{config['SLACK_API_BASE_URL']}/auth.test"
        resp = requests.get(url, headers=config["HEADERS"], timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        # Only the type: the message of a bad-header error contains the token
        raise EnvironmentError(f"Could not validate SLACK_API_TOKEN ({type(e).__name__})")

    if not data.get("ok"):
        raise EnvironmentError(f"Slack rejected SLACK_API_TOKEN: {data.get('error')}")
