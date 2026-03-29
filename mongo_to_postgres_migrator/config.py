from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class SourceConfig:
    uri: str
    database: str
    collection: str | None = None


@dataclass(frozen=True)
class TargetConfig:
    dsn: str
    schema: str = "mongo_import"


@dataclass(frozen=True)
class MigrationOptions:
    mode: Literal["collection", "database"] = "collection"
    batch_size: int = 1000
    allow_target_non_empty: bool = False
    include_collections: list[str] | None = None
    exclude_collections: list[str] | None = None
    log_directory: str = "logs/postgres"
    progress_log_every: int = 1000
    use_estimated_counts: bool = True


@dataclass(frozen=True)
class AppConfig:
    source: SourceConfig
    target: TargetConfig
    migration: MigrationOptions


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    raw = json.loads(config_path.read_text(encoding="utf-8"))

    source = SourceConfig(**raw["source"])
    target = TargetConfig(**raw["target"])
    migration = MigrationOptions(**raw.get("migration", {}))

    # 先做基础校验，避免真正开始迁移后才发现配置明显有误。
    if migration.batch_size <= 0:
        raise ValueError("migration.batch_size must be greater than 0")

    if migration.progress_log_every <= 0:
        raise ValueError("migration.progress_log_every must be greater than 0")

    if migration.mode not in {"collection", "database"}:
        raise ValueError("migration.mode must be either 'collection' or 'database'")

    if migration.mode == "collection" and not source.collection:
        raise ValueError("source.collection is required when migration.mode is 'collection'")

    if migration.mode == "database" and source.collection:
        raise ValueError("source.collection must be omitted when migration.mode is 'database'")

    return AppConfig(source=source, target=target, migration=migration)
