from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class EndpointConfig:
    uri: str
    database: str
    collection: str | None = None


@dataclass(frozen=True)
class MigrationOptions:
    mode: Literal["collection", "database"] = "collection"
    batch_size: int = 1000
    ordered: bool = True
    allow_target_non_empty: bool = False
    include_collections: list[str] | None = None
    exclude_collections: list[str] | None = None
    log_directory: str = "logs"
    progress_log_every: int = 1000
    use_estimated_counts: bool = True


@dataclass(frozen=True)
class AppConfig:
    source: EndpointConfig
    target: EndpointConfig
    migration: MigrationOptions


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    raw = json.loads(config_path.read_text(encoding="utf-8"))

    source = EndpointConfig(**raw["source"])
    target = EndpointConfig(**raw["target"])
    migration = MigrationOptions(**raw.get("migration", {}))

    # 这里先做最基础的配置兜底，尽量在真正连接 MongoDB 之前把明显错误拦下来。
    if migration.batch_size <= 0:
        raise ValueError("migration.batch_size must be greater than 0")

    if migration.progress_log_every <= 0:
        raise ValueError("migration.progress_log_every must be greater than 0")

    if migration.mode not in {"collection", "database"}:
        raise ValueError("migration.mode must be either 'collection' or 'database'")

    if migration.mode == "collection":
        if not source.collection:
            raise ValueError("source.collection is required when migration.mode is 'collection'")
        if not target.collection:
            raise ValueError("target.collection is required when migration.mode is 'collection'")

    # 整库模式下目标集合名应由程序按源集合名逐个推导，不应该手工写死。
    if migration.mode == "database" and target.collection:
        raise ValueError("target.collection must be omitted when migration.mode is 'database'")

    return AppConfig(source=source, target=target, migration=migration)
