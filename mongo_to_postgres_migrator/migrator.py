from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from bson import json_util
from pymongo import MongoClient
from pymongo.collection import Collection
from psycopg import connect
from psycopg.rows import dict_row
from psycopg.sql import Identifier, SQL
from psycopg.types.json import Jsonb

from .config import AppConfig
from .logging_utils import build_collection_logger

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CollectionMigrationResult:
    collection: str
    table_name: str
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


def run_migration(config: AppConfig, drop_target: bool = False) -> DatabaseMigrationResult:
    with MongoClient(config.source.uri) as source_client, connect(config.target.dsn, row_factory=dict_row) as pg_conn:
        _ensure_schema(pg_conn, config.target.schema)

        # 先解析出本次实际要迁移的集合，再依次导入 PostgreSQL。
        collections = _resolve_collections(source_client, config)
        results = []
        log_directory = Path(config.migration.log_directory)

        for collection_name in collections:
            collection_logger = build_collection_logger(log_directory, collection_name)
            result = _migrate_single_collection(
                source_client=source_client,
                pg_conn=pg_conn,
                source_database=config.source.database,
                source_collection_name=collection_name,
                target_schema=config.target.schema,
                batch_size=config.migration.batch_size,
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

    # 白名单先决定候选集合，再由黑名单做最终过滤。
    collections = include_collections if include_collections else available_collections
    resolved = [name for name in collections if name in available_collections and name not in exclude_collections]

    LOGGER.info(
        "Resolved %s collections for MongoDB to PostgreSQL migration: %s",
        len(resolved),
        ", ".join(resolved) if resolved else "<none>",
    )
    if not resolved:
        raise RuntimeError("No collections matched the current include/exclude rules")

    return resolved


def _migrate_single_collection(
    source_client: MongoClient,
    pg_conn,
    source_database: str,
    source_collection_name: str,
    target_schema: str,
    batch_size: int,
    allow_target_non_empty: bool,
    progress_log_every: int,
    use_estimated_counts: bool,
    drop_target: bool,
    collection_logger: logging.Logger,
) -> CollectionMigrationResult:
    start_message = f"Starting collection migration for {source_database}.{source_collection_name}"
    LOGGER.info(start_message)
    collection_logger.info(start_message)

    source_collection = source_client[source_database][source_collection_name]
    target_table = _table_name_for_collection(source_collection_name)

    _ensure_table(pg_conn, target_schema, target_table)
    source_count = _get_collection_count(source_collection, use_estimated_counts)
    existing_target_count = _get_table_count(pg_conn, target_schema, target_table)

    message = (
        f"Preparing migration: {source_database}.{source_collection_name} ({source_count} docs) -> "
        f"{target_schema}.{target_table} (current {existing_target_count} rows)"
    )
    LOGGER.info(message)
    collection_logger.info(message)

    if existing_target_count > 0:
        if drop_target:
            warning = f"Truncating target table {target_schema}.{target_table} before migration"
            LOGGER.warning(warning)
            collection_logger.warning(warning)
            _truncate_table(pg_conn, target_schema, target_table)
        elif not allow_target_non_empty:
            raise RuntimeError(
                f"Target table {target_schema}.{target_table} is not empty. "
                "Re-run with --drop-target or set migration.allow_target_non_empty=true in config."
            )

    inserted_count = 0
    batch: list[tuple[str, dict, str, str]] = []
    last_logged_count = 0

    with source_client.start_session() as source_session:
        # 流式读取源集合，避免整个集合一次性加载进内存。
        cursor = source_collection.find({}, no_cursor_timeout=True, session=source_session)
        try:
            for document in cursor:
                batch.append(_convert_document(document, source_database, source_collection_name))
                if len(batch) >= batch_size:
                    inserted_count += _flush_batch(pg_conn, target_schema, target_table, batch)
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
                inserted_count += _flush_batch(pg_conn, target_schema, target_table, batch)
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

    target_count = _get_table_count(pg_conn, target_schema, target_table)
    summary = (
        f"Migration finished for {source_collection_name}: source={source_count} "
        f"inserted={inserted_count} target={target_count}"
    )
    LOGGER.info(summary)
    collection_logger.info(summary)

    return CollectionMigrationResult(
        collection=source_collection_name,
        table_name=target_table,
        source_count=source_count,
        inserted_count=inserted_count,
        target_count=target_count,
    )


def _ensure_schema(pg_conn, schema_name: str) -> None:
    with pg_conn.cursor() as cursor:
        cursor.execute(SQL("CREATE SCHEMA IF NOT EXISTS {}").format(Identifier(schema_name)))
    pg_conn.commit()


def _ensure_table(pg_conn, schema_name: str, table_name: str) -> None:
    with pg_conn.cursor() as cursor:
        cursor.execute(
            SQL(
                """
                CREATE TABLE IF NOT EXISTS {}.{} (
                    mongo_id TEXT PRIMARY KEY,
                    document JSONB NOT NULL,
                    source_database TEXT NOT NULL,
                    source_collection TEXT NOT NULL,
                    migrated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            ).format(Identifier(schema_name), Identifier(table_name))
        )
    pg_conn.commit()


def _truncate_table(pg_conn, schema_name: str, table_name: str) -> None:
    with pg_conn.cursor() as cursor:
        cursor.execute(SQL("TRUNCATE TABLE {}.{}").format(Identifier(schema_name), Identifier(table_name)))
    pg_conn.commit()


def _get_table_count(pg_conn, schema_name: str, table_name: str) -> int:
    with pg_conn.cursor() as cursor:
        cursor.execute(
            SQL("SELECT COUNT(*) AS row_count FROM {}.{}").format(Identifier(schema_name), Identifier(table_name))
        )
        row = cursor.fetchone()
    return int(row["row_count"]) if row else 0


def _maybe_log_progress(
    collection_logger: logging.Logger,
    collection_name: str,
    inserted_count: int,
    source_count: int,
    progress_log_every: int,
    last_logged_count: int,
) -> int:
    # 大集合迁移时按阈值打印进度，避免日志过于密集。
    if inserted_count - last_logged_count < progress_log_every and inserted_count != source_count:
        return last_logged_count

    _log_progress(collection_logger, collection_name, inserted_count, source_count)
    return inserted_count


def _log_progress(collection_logger: logging.Logger, collection_name: str, inserted_count: int, source_count: int) -> None:
    message = f"[{collection_name}] Migrated {inserted_count}/{source_count} documents"
    LOGGER.info(message)
    collection_logger.info(message)


def _get_collection_count(collection: Collection, use_estimated_counts: bool) -> int:
    # 估算数量主要用于迁移前展示规模，不影响最终 PostgreSQL 精确校验。
    if use_estimated_counts:
        return collection.estimated_document_count()

    return collection.count_documents({})


def _flush_batch(pg_conn, schema_name: str, table_name: str, batch: list[tuple[str, dict, str, str]]) -> int:
    with pg_conn.cursor() as cursor:
        cursor.executemany(
            SQL(
                """
                INSERT INTO {}.{} (mongo_id, document, source_database, source_collection)
                VALUES (%s, %s, %s, %s)
                """
            ).format(Identifier(schema_name), Identifier(table_name)),
            [(mongo_id, Jsonb(document), source_db, source_collection) for mongo_id, document, source_db, source_collection in batch],
        )
    pg_conn.commit()
    return len(batch)


def _convert_document(document: dict, source_database: str, source_collection: str) -> tuple[str, dict, str, str]:
    # 通过 Extended JSON 保留 BSON 类型信息，便于后续再还原或排查。
    normalized = json.loads(json_util.dumps(document, ensure_ascii=False))
    mongo_id = str(document["_id"])
    return mongo_id, normalized, source_database, source_collection


def _table_name_for_collection(collection_name: str) -> str:
    normalized = re.sub(r"[^0-9a-zA-Z_]+", "_", collection_name).strip("_").lower()
    return normalized or "mongo_collection"
