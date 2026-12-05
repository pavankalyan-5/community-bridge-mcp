"""Command line entry point: reset | serve | demo."""

import argparse
import logging
import sys

from .config import configure_logging, db_path, staff_id_from_env
from .seed import reset_database


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="community-bridge", description="Community Bridge MCP server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("reset", help="Drop and recreate the database with synthetic seed data")
    sub.add_parser("serve", help="Run the MCP server over stdio")
    sub.add_parser("demo", help="Run the scripted MCP client demonstration")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    configure_logging()
    if args.command == "reset":
        reset_database(db_path())
        return 0
    if args.command == "serve":
        return _serve()
    return _demo()


def _is_known_staff(path, staff_id: str) -> bool:
    from contextlib import closing

    from .db import connect

    with closing(connect(path)) as conn:
        return conn.execute("SELECT 1 FROM staff WHERE id = ?", (staff_id,)).fetchone() is not None


def _demo() -> int:
    import asyncio

    from .demo import run_demo

    path = db_path()
    if not path.exists():
        print(f"Database not found at {path}. Run: community-bridge reset", file=sys.stderr)
        return 2
    asyncio.run(run_demo(path.resolve()))
    return 0


def _serve() -> int:
    path = db_path()
    if not path.exists():
        print(f"Database not found at {path}. Run: community-bridge reset", file=sys.stderr)
        return 2
    staff_id = staff_id_from_env()
    log = logging.getLogger(__name__)
    if staff_id is None:
        log.warning("COMMUNITY_BRIDGE_STAFF_ID is not set; every tool call will return UNAUTHENTICATED.")
    elif not _is_known_staff(path, staff_id):
        log.warning(
            "COMMUNITY_BRIDGE_STAFF_ID is not a known staff member; every tool call will return UNAUTHENTICATED."
        )
    from .server import build_server

    build_server(path, staff_id).run("stdio")
    return 0
