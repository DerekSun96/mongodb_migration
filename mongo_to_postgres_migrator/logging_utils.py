from __future__ import annotations

import logging
from pathlib import Path


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )


def build_collection_logger(log_directory: str | Path, collection_name: str) -> logging.Logger:
    safe_name = collection_name.replace("/", "_")
    directory = Path(log_directory)
    directory.mkdir(parents=True, exist_ok=True)

    logger_name = f"mongo_to_postgres.collection.{safe_name}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    log_path = directory / f"{safe_name}.log"
    resolved_log_path = str(log_path.resolve())
    for handler in logger.handlers:
        if getattr(handler, "baseFilename", None) == resolved_log_path:
            return logger

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger
