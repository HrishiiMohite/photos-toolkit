"""Settings: where data lives and how the server behaves.

Every value can be overridden with a PHOTOS_TOOLKIT_* environment variable.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from platformdirs import user_cache_dir, user_data_dir, user_log_dir

from .platform import resolve_user_path

APP_NAME = "photos-toolkit"
ENV_PREFIX = "PHOTOS_TOOLKIT_"


def _env(name: str) -> str | None:
    value = os.environ.get(ENV_PREFIX + name, "").strip()
    return value or None


def _env_path(name: str) -> Path | None:
    value = _env(name)
    return resolve_user_path(value) if value else None


def _env_int(name: str, default: int, minimum: int) -> int:
    value = _env(name)
    if value is None:
        return default
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{ENV_PREFIX}{name} must be a whole number, got {value!r}") from None
    return max(number, minimum)


@dataclass(frozen=True)
class Settings:
    """All folders and tunables, resolved once."""

    data_dir: Path
    cache_dir: Path
    log_dir: Path
    reports_dir: Path
    albums_dir: Path
    crops_dir: Path
    thumb_size: int = 256
    batch_size: int = 200
    log_level: str = "INFO"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "library.sqlite3"

    @property
    def thumbs_dir(self) -> Path:
        return self.cache_dir / "thumbnails"

    @property
    def models_dir(self) -> Path:
        return self.cache_dir / "models"

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from environment variables, falling back to OS-standard folders."""
        base = _env_path("DATA_DIR")
        if base is not None:
            data_dir = base
            default_cache = base / "cache"
            default_log = base / "logs"
        else:
            data_dir = Path(user_data_dir(APP_NAME, appauthor=False))
            default_cache = Path(user_cache_dir(APP_NAME, appauthor=False))
            default_log = Path(user_log_dir(APP_NAME, appauthor=False))

        return cls(
            data_dir=data_dir,
            cache_dir=_env_path("CACHE_DIR") or default_cache,
            log_dir=_env_path("LOG_DIR") or default_log,
            reports_dir=_env_path("REPORTS_DIR") or data_dir / "reports",
            albums_dir=_env_path("ALBUMS_DIR") or data_dir / "albums",
            crops_dir=_env_path("CROPS_DIR") or data_dir / "crops",
            thumb_size=_env_int("THUMB_SIZE", 256, minimum=32),
            batch_size=_env_int("BATCH_SIZE", 200, minimum=1),
            log_level=(_env("LOG_LEVEL") or "INFO").upper(),
        )

    def ensure_dirs(self) -> None:
        """Create the folders we own. (albums_dir is created only when albums are really written.)"""
        for folder in (
            self.data_dir,
            self.cache_dir,
            self.log_dir,
            self.reports_dir,
            self.thumbs_dir,
            self.models_dir,
        ):
            folder.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Settings are read once and cached. Tests call get_settings.cache_clear()."""
    return Settings.from_env()