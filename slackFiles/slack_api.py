# slack_api.py

import requests

from .config import get_config
from .downloader import MAX_RETRIES, rate_limit_sleep
from .logger import logger


class SlackAPIError(Exception):
    """A listing call failed. `files` holds any files found before the failure."""

    def __init__(self, message: str):
        super().__init__(message)
        self.files: list = []


def _api_get(method: str, params: dict) -> tuple[dict, requests.Response]:
    config = get_config()
    url = f"{config['SLACK_API_BASE_URL']}/{method}"
    for attempt in range(1, MAX_RETRIES + 1):
        resp = None
        try:
            resp = requests.get(url, headers=config["HEADERS"], params=params, timeout=10)
            if resp.status_code != 429 and resp.status_code < 500:
                data = resp.json()
                if not data.get("ok"):
                    raise SlackAPIError(f"{method}: {data.get('error')}")
                return data, resp
            problem = f"HTTP {resp.status_code}"
        except requests.exceptions.RequestException as e:
            problem = str(e)

        if attempt < MAX_RETRIES:
            logger.warning(f"⚠️ {method}: {problem} | Attempt {attempt}/{MAX_RETRIES}, retrying")
            rate_limited = resp is not None and resp.status_code == 429
            rate_limit_sleep(resp if rate_limited else None, 2**attempt)

    raise SlackAPIError(f"{method} failed after {MAX_RETRIES} attempts: {problem}")


def get_all_channels() -> list:
    channels: list[dict] = []
    cursor = None
    iterations = 0
    max_iterations = get_config()["MAX_API_ITERATIONS"]

    while iterations < max_iterations:
        params: dict[str, str | int] = {
            "types": "public_channel,private_channel",
            "limit": 200,
            **({"cursor": cursor} if cursor else {}),
        }
        data, resp = _api_get("conversations.list", params)

        channels.extend(ch for ch in data["channels"] if ch.get("is_member"))
        cursor = data.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

        iterations += 1
        rate_limit_sleep(resp)

    if iterations == max_iterations:
        logger.warning(f"⚠️ Exited channels due to API iteration limit: {iterations}.")

    return channels


def fetch_files_from_channel(channel_id: str) -> list:
    files: list[dict] = []
    seen_ids, cursor = set(), None
    iterations = 0
    max_iterations = get_config()["MAX_API_ITERATIONS"]

    while iterations < max_iterations:
        params: dict[str, str | int] = {"channel": channel_id, "limit": 200, **({"cursor": cursor} if cursor else {})}
        try:
            data, resp = _api_get("conversations.history", params)
        except SlackAPIError as e:
            e.files = files
            raise

        for msg in data.get("messages", []):
            for f in msg.get("files", []):
                if f["id"] not in seen_ids:
                    seen_ids.add(f["id"])
                    files.append(f)
            for a in msg.get("attachments", []):
                url = a.get("original_url") or a.get("title_link")
                if url and url not in seen_ids:
                    seen_ids.add(url)
                    files.append({"id": url, "name": a.get("title", "external_link"), "external_url": url})

        cursor = data.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

        iterations += 1
        rate_limit_sleep(resp)

    if iterations == max_iterations:
        logger.warning(f"⚠️ Exited fetching files in channel {channel_id} due to API iteration limit: {iterations}.")

    return files
