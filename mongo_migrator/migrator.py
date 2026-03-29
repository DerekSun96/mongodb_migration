from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from pymongo import MongoClient
from pymongo.collection import Collection

from .config import AppConfig
from .logging_utils import build_collection_logger

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CollectionMigrationResult:
    collection: str
    source_count: int
    inserted_count: int
    target_count: int


@dataclass(frozen=True)
class DatabaseMigrationResult:
    collections: list[CollectionMigrationResult]

    @property
    def source_count(self) -> int:
        return sum(item.source_count for item in self.collections)

    @property
    def inserted_count(self) -> int:
        return sum(item.inserted_count for item in self.collections)

    @property
    def target_count(self) -> int:
        return sum(item.target_count for item in self.collections)


def _get_collection(client: MongoClient, database: str, collection: str) -> Collection:
    return client[database][collection]


def run_migration(config: AppConfig, drop_target: bool = False) -> DatabaseMigrationResult:
    with MongoClient(config.source.uri) as source_client, MongoClient(config.target.uri) as target_client:
        # 先解析出本次真正要迁移的集合列表，后续统一复用同一组连接逐个迁移。
        collections = _resolve_collections(source_client, config)
        results = []
        log_directory = Path(config.migration.log_directory)

        for collection_name in collections:
            target_collection_name = config.target.collection or collection_name
            collection_logger = build_collection_logger(log_directory, collection_name)
            result = _migrate_single_collection(
                source_client=source_client,
                target_client=target_client,
                source_database=config.source.database,
                source_collection_name=collection_name,
                target_database=config.target.database,
                target_collection_name=target_collection_name,
                batch_size=config.migration.batch_size,
                ordered=config.migration.ordered,
                allow_target_non_empty=config.migration.allow_target_non_empty,
                progress_log_every=config.migration.progress_log_every,
                use_estimated_counts=config.migration.use_estimated_counts,
                drop_target=drop_target,
                collection_logger=collection_logger,
            )
            results.append(result)

        return DatabaseMigrationResult(collections=results)


def _resolve_collections(source_client: MongoClient, config: AppConfig) -> list[str]:
    if config.migration.mode == "collection":
        return [config.source.collection or ""]

    available_collections = source_client[config.source.database].list_collection_names()
    include_collections = config.migration.include_collections or []
    exclude_collections = set(config.migration.exclude_collections or [])

    # 白名单优先决定候选集合，再由黑名单做最终过滤。
    collections = include_collections if include_collections else available_collections
    resolved = [name for name in collections if name in available_collections and name not in exclude_collections]

    LOGGER.info(
        "Resolved %s collections for database migration: %s",
        len(resolved),
        ", ".join(resolved) if resolved else "<none>",
    )
    if not resolved:
        raise RuntimeError("No collections matched the current include/exclude rules")

    return resolved


def _migrate_single_collection(
    source_client: MongoClient,
    target_client: MongoClient,
    source_database: str,
    source_collection_name: str,
    target_database: str,
    target_collection_name: str,
    batch_size: int,
    ordered: bool,
    allow_target_non_empty: bool,
    progress_log_every: int,
    use_estimated_counts: bool,
    drop_target: bool,
    collection_logger: logging.Logger,
) -> CollectionMigrationResult:
    start_message = f"Starting collection migration for {source_database}.{source_collection_name}"
    LOGGER.info(start_message)
    collection_logger.info(start_message)

    source_collection = _get_collection(source_client, source_database, source_collection_name)
    target_collection = _get_collection(target_client, target_database, target_collection_name)

    # 迁移前先记录源/目标的大致规模，便于观察进度，也能在必要时做安全拦截。
    source_count = _get_collection_count(source_collection, use_estimated_counts)
    existing_target_count = _get_collection_count(target_collection, use_estimated_counts)

    message = (
        f"Preparing migration: {source_database}.{source_collection_name} ({source_count} docs) -> "
        f"{target_database}.{target_collection_name} (current {existing_target_count} docs)"
    )
    LOGGER.info(message)
    collection_logger.info(message)

    if existing_target_count > 0:
        if drop_target:
            warning = f"Dropping target collection {target_database}.{target_collection_name} before migration"
            LOGGER.warning(warning)
            collection_logger.warning(warning)
            target_collection.drop()
            target_collection = _get_collection(target_client, target_database, target_collection_name)
        elif not allow_target_non_empty:
            raise RuntimeError(
                f"Target collection {target_database}.{target_collection_name} is not empty. "
                "Re-run with --drop-target or set migration.allow_target_non_empty=true in config."
            )

    inserted_count = 0
    batch: list[dict] = []
    last_logged_count = 0

    with source_client.start_session() as source_session:
        # 使用游标流式读取，避免一次性把整个集合载入内存。
        cursor = source_collection.find({}, no_cursor_timeout=True, session=source_session)
        try:
            for document in cursor:
                batch.append(document)
                if len(batch) >= batch_size:
                    inserted_count += _flush_batch(
                        target_collection=target_collection,
                        batch=batch,
                        ordered=ordered,
                    )
                    last_logged_count = _maybe_log_progress(
                        collection_logger=collection_logger,
                        collection_name=source_collection_name,
                        inserted_count=inserted_count,
                        source_count=source_count,
                        progress_log_every=progress_log_every,
                        last_logged_count=last_logged_count,
                    )
                    batch = []

            if batch:
                inserted_count += _flush_batch(
                    target_collection=target_collection,
                    batch=batch,
                    ordered=ordered,
                )
                last_logged_count = _maybe_log_progress(
                    collection_logger=collection_logger,
                    collection_name=source_collection_name,
                    inserted_count=inserted_count,
                    source_count=source_count,
                    progress_log_every=progress_log_every,
                    last_logged_count=last_logged_count,
                )
        finally:
            cursor.close()

    if inserted_count != last_logged_count:
        _log_progress(collection_logger, source_collection_name, inserted_count, source_count)

    target_count = target_collection.count_documents({})
    summary = f"Migration finished for {source_collection_name}: source={source_count} inserted={inserted_count} target={target_count}"
    LOGGER.info(summary)
    collection_logger.info(summary)

    return CollectionMigrationResult(
        collection=source_collection_name,
        source_count=source_count,
        inserted_count=inserted_count,
        target_count=target_count,
    )


def _maybe_log_progress(
    collection_logger: logging.Logger,
    collection_name: str,
    inserted_count: int,
    source_count: int,
    progress_log_every: int,
    last_logged_count: int,
) -> int:
    # 进度日志按阈值输出，避免大集合迁移时日志过于密集。
    if inserted_count - last_logged_count < progress_log_every and inserted_count != source_count:
        return last_logged_count

    _log_progress(collection_logger, collection_name, inserted_count, source_count)
    return inserted_count


def _log_progress(collection_logger: logging.Logger, collection_name: str, inserted_count: int, source_count: int) -> None:
    message = f"[{collection_name}] Migrated {inserted_count}/{source_count} documents"
    LOGGER.info(message)
    collection_logger.info(message)


def _get_collection_count(collection: Collection, use_estimated_counts: bool) -> int:
    # 大集合场景下优先使用估算值，能减少迁移启动前的等待时间。
    if use_estimated_counts:
        return collection.estimated_document_count()

    return collection.count_documents({})


def _flush_batch(
    target_collection: Collection,
    batch: list[dict],
    ordered: bool,
) -> int:
    if not batch:
        return 0

    # 单批次统一写入，既保留批量插入性能，也便于按批次统计迁移进度。
    result = target_collection.insert_many(batch, ordered=ordered)
    return len(result.inserted_ids)
