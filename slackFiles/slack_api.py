# slack_api.py

from typing import Any

import requests

from .config import get_config
from .downloader import MAX_RETRIES, rate_limit_sleep
from .logger import logger


class SlackAPIError(Exception):
    """A listing call failed. `files` holds any files found before the failure."""

    def __init__(self, message: str):
        super().__init__(message)
        self.files: list[dict[str, Any]] = []


def _api_get(method: str, params: dict[str, str | int]) -> tuple[dict[str, Any], requests.Response]:
    config = get_config()
    url = f"{config['SLACK_API_BASE_URL']}/{method}"
    problem = ""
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


def get_all_channels() -> list[dict[str, Any]]:
    channels: list[dict[str, Any]] = []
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


def _collect_files(msg: dict[str, Any], files: list[dict[str, Any]], seen_ids: set[str]) -> None:
    for f in msg.get("files", []):
        if f["id"] not in seen_ids:
            seen_ids.add(f["id"])
            files.append(f)
    for a in msg.get("attachments", []):
        if a.get("is_msg_unfurl"):  # preview of a link to another Slack message, not a file
            continue
        url = a.get("original_url") or a.get("title_link")
        if url and url not in seen_ids:
            seen_ids.add(url)
            files.append({"id": url, "name": a.get("title", "external_link"), "external_url": url})


def _collect_thread_files(channel_id: str, thread_ts: str, files: list[dict[str, Any]], seen_ids: set[str]) -> None:
    cursor = None
    iterations = 0
    max_iterations = get_config()["MAX_API_ITERATIONS"]

    while iterations < max_iterations:
        params: dict[str, str | int] = {
            "channel": channel_id,
            "ts": thread_ts,
            "limit": 200,
            **({"cursor": cursor} if cursor else {}),
        }
        data, resp = _api_get("conversations.replies", params)

        for msg in data.get("messages", []):
            _collect_files(msg, files, seen_ids)

        cursor = data.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

        iterations += 1
        rate_limit_sleep(resp)

    if iterations == max_iterations:
        logger.warning(f"⚠️ Exited thread {thread_ts} in {channel_id} due to API iteration limit: {iterations}.")


def fetch_files_from_channel(channel_id: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    cursor = None
    thread_error = None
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
            _collect_files(msg, files, seen_ids)
            if msg.get("reply_count", 0) > 0:
                rate_limit_sleep(resp)
                try:
                    _collect_thread_files(channel_id, msg.get("thread_ts") or msg["ts"], files, seen_ids)
                except SlackAPIError as e:
                    # Carry on, so that one bad thread does not hide older messages
                    logger.warning(f"⚠️ {e}")
                    thread_error = e

        cursor = data.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

        iterations += 1
        rate_limit_sleep(resp)

    if iterations == max_iterations:
        logger.warning(f"⚠️ Exited fetching files in channel {channel_id} due to API iteration limit: {iterations}.")

    if thread_error:
        thread_error.files = files
        raise thread_error

    return files
