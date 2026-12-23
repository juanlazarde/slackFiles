# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [0.3.1] - 2026-12-23

### Changed

- The author's email is no longer in the package metadata

### Fixed

- The license is declared in the current format, since `setuptools` may stop building the old one after 2027-02-18

## [0.3.0] - 2026-12-23

### Added

- Files and links shared in thread replies are downloaded

### Changed

- The tracker and log now live in `DOWNLOAD_DIR`; an existing `slack_downloads` tracker is copied to a custom folder
- The Slack token is checked when a run starts, so `--help` works without one
- Minimum Python is now 3.10; the upper version limit is removed
- Raised dependency minimums and pins to releases with security fixes
- CI tests Python 3.10 to 3.14 and uses `actions/checkout@v7` and `actions/setup-python@v7`
- Removed unused `setuptools`, `slack_sdk` and `wheel` from the runtime dependencies

### Fixed

- Tests no longer need a Slack token or call the Slack API
- Type errors reported by mypy in `slack_api.py`
- Failed downloads are no longer recorded as downloaded, so the next run retries them
- Dry runs no longer change the tracker file
- The tracker is saved atomically after each file, so an interrupted run keeps its progress
- An error on one file no longer skips the rest of the channel
- The JSON summary counts only successful downloads and adds `failed` and `channels_failed`
- `Retry-After` is now honored on rate-limited downloads
- Downloads retry 408, 429, 500, 502, 503, 504 and network errors
- Interrupted or failed downloads no longer leave partial files
- A Slack login page returned instead of a file is reported as a failure
- Slack listing calls are retried, and a failure is reported instead of returning a partial list as complete
- Files with an empty name are saved under their ID
- Links to other Slack messages are skipped instead of being downloaded as files
- Downloads identify the app in the user agent, since some sites refuse the default one
- `DEBUG_MODE=true` and `--debug` now show debug messages

### Security

- The Slack token is now sent only over HTTPS to `slack.com` and its subdomains, not to any URL containing `slack.com`

## [0.2.0] - 2025-05-07

### Added

- CLI support for `--debug`, `--dry-run`, `--channel`, `--summary-json`
- Full logging system with RotatingFileHandler
- File deduplication via `.downloaded_file_ids.txt`
- Filename sanitization with `pathvalidate`
- Exponential retry with `requests` on download errors
- Configurable output directory via `DOWNLOAD_DIR`
- Slack API token validation on startup (`auth.test`)
- Retry-after support for rate-limiting
- API iteration limits to prevent infinite loops
- Unit tests for `slack_api.py`, `downloader.py`, and integration
- Type hints and `py.typed` for type checker compatibility

## [0.1.0] - 2025-05-06

### Added

- Initial Slack file downloader script
- Download from all channels using Slack API
- Basic logging and download logic
- CLI install support via `pyproject.toml`
