import os
from pathlib import Path


def load_downloaded_ids(path: Path) -> set[str]:
    return set(path.read_text(encoding="utf-8").splitlines()) if path.exists() else set()


def persist_downloaded_ids(ids: set[str], path: Path) -> None:
    """Write atomically, so an interruption leaves the old tracker or the new one."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.writelines(f"{fid}\n" for fid in sorted(ids))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
