from __future__ import annotations

import argparse
import logging
import sys

from .config import load_config
from .logging_utils import configure_logging
from .migrator import run_migration


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Full-copy one MongoDB collection or an entire MongoDB database into another MongoDB database."
    )
    parser.add_argument("--config", required=True, help="Path to JSON config file")
    parser.add_argument(
        "--drop-target",
        action="store_true",
        help="Drop the target collection before writing migrated data",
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
    # 先逐集合输出结果，方便定位是哪一个集合出现数量不一致。
    for item in result.collections:
        logging.info(
            "Collection summary: collection=%s source_count=%s inserted_count=%s target_count=%s",
            item.collection,
            item.source_count,
            item.inserted_count,
            item.target_count,
        )
        if item.source_count != item.target_count:
            has_mismatch = True

    # 最后再给出整库汇总，便于快速确认整体迁移结果。
    logging.info(
        "Database summary: collections=%s source_count=%s inserted_count=%s target_count=%s",
        len(result.collections),
        result.source_count,
        result.inserted_count,
        result.target_count,
    )

    if has_mismatch:
        logging.error("Count validation failed for one or more collections")
        return 2

    logging.info("Count validation passed for all collections")
    return 0


if __name__ == "__main__":
    sys.exit(main())
