import argparse
import json
import sys
import time
from typing import Any

from .config import get_config, validate_token
from .downloader import download_file
from .logger import logger, setup_logger
from .slack_api import fetch_files_from_channel, get_all_channels
from .tracker import load_downloaded_ids, persist_downloaded_ids


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Slack File Downloader")
    parser.add_argument("--debug", action="store_true", help="Limit to the first channel")
    parser.add_argument("--dry-run", action="store_true", help="Simulate downloads without saving files")
    parser.add_argument("--channel", type=str, help="Download from only one specific channel by name")
    parser.add_argument("--summary-json", type=str, help="Path to write a summary report as JSON")
    return parser.parse_args()


def main() -> None:
    start_time = time.time()
    total_downloaded = 0
    total_skipped = 0
    total_failed = 0
    channels_failed = 0

    args = parse_args()

    try:
        config = get_config()
        validate_token()
    except EnvironmentError as e:
        sys.exit(f"❌ {e}")

    setup_logger(config["LOG_FILE"], debug=args.debug or config["DEBUG_MODE"])
    throttle = config["DOWNLOAD_THROTTLE"]
    track_file = config["ID_TRACK_FILE"]
    legacy_track_file = config["LEGACY_ID_TRACK_FILE"]

    # A custom DOWNLOAD_DIR used to keep its tracker in slack_downloads: copy it over once
    if not track_file.exists() and legacy_track_file.exists():
        downloaded_ids = load_downloaded_ids(legacy_track_file)
        if not args.dry_run:
            persist_downloaded_ids(downloaded_ids, track_file)
    else:
        downloaded_ids = load_downloaded_ids(track_file)
    new_ids: set[str] = set()

    logger.info("Fetching channels...")
    try:
        channels = get_all_channels()
    except Exception as e:
        logger.error(f"❌ Could not list channels: {e}")
        sys.exit(1)

    if args.channel:
        channels = [c for c in channels if c["name"] == args.channel]
        if not channels:
            msg = f"❌ No channel found matching --channel={args.channel}"
            print(msg)
            logger.warning(msg)
            return

    if args.debug:
        channels = channels[:1]
        logger.debug("Debug mode: only first channel used.")

    for ch in channels:
        files: list[dict[str, Any]]
        try:
            logger.info(f"Scanning #{ch['name']} ({ch['id']})...")
            files = fetch_files_from_channel(ch["id"])
        except Exception as e:
            logger.warning(f"⚠️ Could not list all files in #{ch['name']}: {e}")
            channels_failed += 1
            files = getattr(e, "files", [])

        logger.info(f"Found {len(files)} file(s).")

        for i, f in enumerate(files, 1):
            try:
                if f["id"] in downloaded_ids:
                    logger.debug(f"Skipped: {f.get('name', f['id'])} (already downloaded)")
                    total_skipped += 1
                    continue

                logger.info(f"Downloading {i}/{len(files)}: {f.get('name', f['id'])}")
                saved = args.dry_run or download_file(f, ch["name"], logger)
            except Exception as e:
                logger.warning(f"⚠️ Failed to download {f.get('name') or f.get('id')}: {e}")
                saved = False

            if saved:
                total_downloaded += 1
                if not args.dry_run:
                    new_ids.add(f["id"])
                    persist_downloaded_ids(downloaded_ids | new_ids, track_file)
            else:
                total_failed += 1

            logger.debug(f"Sleeping for {throttle:.2f} seconds")
            time.sleep(throttle)

    if args.summary_json:
        summary: dict[str, int | float] = {
            "downloaded": total_downloaded,
            "skipped": total_skipped,
            "duration": round(time.time() - start_time, 2),
            "channels_processed": len(channels),
            "failed": total_failed,
            "channels_failed": channels_failed,
        }
        with open(args.summary_json, "w") as f:
            json.dump(summary, f, indent=2)
        logger.info(f"📄 Summary written to: {args.summary_json}")


if __name__ == "__main__":
    main()
