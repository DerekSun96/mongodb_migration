from __future__ import annotations

import argparse
import logging
import sys

from .config import load_config
from .logging_utils import configure_logging
from .migrator import run_migration


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Full-copy one MongoDB collection or an entire MongoDB database into PostgreSQL JSONB tables."
    )
    parser.add_argument("--config", required=True, help="Path to JSON config file")
    parser.add_argument(
        "--drop-target",
        action="store_true",
        help="Truncate the target PostgreSQL table before writing migrated data",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    configure_logging(verbose=args.verbose)

    try:
        config = load_config(args.config)
        result = run_migration(config, drop_target=args.drop_target)
    except Exception as exc:  # pragma: no cover - CLI guard
        logging.exception("Migration failed: %s", exc)
        return 1

    has_mismatch = False
    # 先逐表输出结果，方便定位某个集合落库后的数量是否异常。
    for item in result.collections:
        logging.info(
            "Table summary: collection=%s table=%s source_count=%s inserted_count=%s target_count=%s",
            item.collection,
            item.table_name,
            item.source_count,
            item.inserted_count,
            item.target_count,
        )
        if item.source_count != item.target_count:
            has_mismatch = True

    logging.info(
        "Database summary: tables=%s source_count=%s inserted_count=%s target_count=%s",
        len(result.collections),
        result.source_count,
        result.inserted_count,
        result.target_count,
    )

    if has_mismatch:
        logging.error("Count validation failed for one or more tables")
        return 2

    logging.info("Count validation passed for all tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
