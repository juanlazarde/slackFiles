import logging
import os
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import uuid4

import requests
import requests.exceptions
from pathvalidate import sanitize_filename

from .config import get_config

MAX_RETRIES = 3
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
USER_AGENT = "slack-file-downloader"  # some sites, such as Wikipedia, refuse the requests default


def rate_limit_sleep(response: Optional[requests.Response] = None, default: float = 1.0) -> None:
    delay = default
    if response is not None:  # a 4xx or 5xx Response is falsy
        try:
            seconds = int(response.headers.get("Retry-After", ""))
            delay = seconds if seconds >= 0 else default
        except (TypeError, ValueError):
            pass
    time.sleep(delay)


def get_unique_filename(base: str, directory: Path) -> Path:
    stem, ext = os.path.splitext(base)
    for i in range(10000):
        filename = f"{stem}_{i}{ext}" if i else base
        filepath = directory / filename
        if not filepath.exists():
            return filepath
    raise RuntimeError(f"Too many versions of '{base}' in {directory}")


def is_slack_url(url: str) -> bool:
    if "\\" in url:  # urlparse and requests disagree on the host when there is a backslash
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
    except ValueError:
        return False
    return parsed.scheme == "https" and (host == "slack.com" or host.endswith(".slack.com"))


def download_file(file_info: dict[str, Any], channel_name: str, logger: logging.Logger) -> bool:
    url = file_info.get("url_private_download") or file_info.get("url_private") or file_info.get("external_url")
    if not url:
        logger.warning(f"⚠️  No downloadable URL for file {file_info.get('id')}")
        return False

    base = sanitize_filename(file_info.get("name") or "", replacement_text="_")
    if not base:  # for links the ID is a URL, so it needs sanitizing too
        base = sanitize_filename(file_info["id"], replacement_text="_")
    config = get_config()
    channel_dir = config["DOWNLOAD_DIR"] / channel_name
    channel_dir.mkdir(parents=True, exist_ok=True)

    try:
        filepath = get_unique_filename(base, channel_dir)
    except RuntimeError as e:
        logger.warning(f"⚠️ {e}")
        return False
    filename = filepath.name

    partial = channel_dir / f".{uuid4().hex}.part"
    expects_html = file_info.get("mimetype") == "text/html" or file_info.get("filetype") == "html"

    problem = ""
    for attempt in range(1, MAX_RETRIES + 1):
        resp = None
        try:
            headers = {"User-Agent": USER_AGENT, **(config["HEADERS"] if is_slack_url(url) else {})}
            resp = requests.get(url, headers=headers, stream=True, timeout=10)
            if resp.status_code == 200:
                content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if content_type == "text/html" and is_slack_url(url) and not expects_html:
                    logger.error(
                        f"❌ Failed to download {filename}: Slack returned an HTML page instead of the file. "
                        "Check that the token has access to it (files:read scope)."
                    )
                    return False
                with open(partial, "xb") as f:
                    for chunk in resp.iter_content(1024):
                        f.write(chunk)
                os.replace(partial, filepath)
                logger.info(f"⬇️ {filename} | #{channel_name} | ID: {file_info.get('id')} | URL: {url}")
                return True
            problem = f"HTTP {resp.status_code}"
            if resp.status_code not in RETRY_STATUSES:
                logger.error(f"❌ Failed to download {filename}: {problem}")
                return False
        except requests.exceptions.RequestException as e:
            problem = str(e)
        finally:
            partial.unlink(missing_ok=True)

        if attempt < MAX_RETRIES:
            logger.warning(f"⚠️ {filename}: {problem} | Attempt {attempt}/{MAX_RETRIES}, retrying")
            honor = resp is not None and resp.status_code in (429, 503)
            rate_limit_sleep(resp if honor else None, 2**attempt)  # Exponential backoff

    logger.error(f"❌ Failed to download {filename} after {MAX_RETRIES} attempts: {problem}")
    return False
