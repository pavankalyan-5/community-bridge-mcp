"""Environment configuration, logging and time helpers."""

import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_DB_PATH = Path("data/community_bridge.db")
STAFF_ID_ENV = "COMMUNITY_BRIDGE_STAFF_ID"
DB_ENV = "COMMUNITY_BRIDGE_DB"
LOG_LEVEL_ENV = "COMMUNITY_BRIDGE_LOG_LEVEL"


def db_path() -> Path:
    value = os.environ.get(DB_ENV, "").strip()
    return Path(value) if value else DEFAULT_DB_PATH


def staff_id_from_env() -> str | None:
    value = os.environ.get(STAFF_ID_ENV, "").strip()
    return value or None


def configure_logging() -> None:
    """Send all application logs to stderr; stdout is reserved for MCP protocol frames (NFR-3)."""
    level = os.environ.get(LOG_LEVEL_ENV, "INFO").upper()
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        force=True,
    )


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
