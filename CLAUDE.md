# CLAUDE.md

本文件为 Claude Code（claude.ai/code）在此仓库中工作时提供指引。

## 项目概述

一个用于迁移 MongoDB 数据的 Python 命令行工具，支持两种独立的目标后端：
- **MongoDB → MongoDB**（`mongo_migrator/`）
- **MongoDB → PostgreSQL**（`mongo_to_postgres_migrator/`）

两者均支持单集合迁移和整库迁移，并提供集合白名单/黑名单过滤、每个集合独立日志文件以及迁移后数量校验。源 MongoDB 仅被读取，不会执行任何插入、更新或删除操作。

## 常用命令

```bash
# 环境准备
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# MongoDB → MongoDB（单集合）
python -m mongo_migrator.cli --config config/mongo_to_mongo.sample.json

# MongoDB → MongoDB（整库）
python -m mongo_migrator.cli --config config/mongo_database.sample.json

# MongoDB → PostgreSQL（单集合）
python -m mongo_to_postgres_migrator.cli --config config/mongo_to_postgres.sample.json

# MongoDB → PostgreSQL（整库）
python -m mongo_to_postgres_migrator.cli --config config/mongo_database_to_postgres.sample.json

# 追加 --drop-target 可在迁移前清空目标端
# 追加 --verbose 可启用 DEBUG 级别日志

# Docker
docker build -t mongo-migrator:latest .
docker run --rm -v "$(pwd)/config:/app/config" -v "$(pwd)/logs:/app/logs" \
  mongo-migrator:latest mongo-to-mongo --config /app/config/mongo_database.sample.json
docker run ... mongo-migrator:latest mongo-to-postgres --config /app/config/mongo_database_to_postgres.sample.json
```

## 架构

两个包结构相同但彼此独立，不共享任何代码：

```
mongo_migrator/               mongo_to_postgres_migrator/
  cli.py         argparse        cli.py         argparse
  config.py      dataclass         config.py      dataclass（schema 不同）
  migrator.py    核心逻辑           migrator.py    核心逻辑（PostgreSQL 专用）
  logging_utils.py                logging_utils.py
```

**cli.py** — 解析 `--config`（必填）、`--drop-target`、`--verbose`。加载配置、执行迁移，输出逐集合和整库级别的汇总。退出码：`0` = 全部数量校验通过，`1` = 迁移过程中发生异常，`2` = 一个或多个集合数量校验不一致。

**config.py** — 冻结 dataclass（`EndpointConfig`/`SourceConfig`、`TargetConfig`、`MigrationOptions`、`AppConfig`）。`load_config()` 读取 JSON 文件并进行校验：`batch_size > 0`、`mode` 必须为 `collection` 或 `database`、不同模式对 collection 字段有不同要求。整库模式下，M→M 不允许填写 `target.collection`，M→PG 不允许填写 `source.collection`——集合名由程序从源端推导。

**migrator.py** — 核心迁移流程：
1. 解析集合列表：`collection` 模式使用配置中指定的集合名；`database` 模式列出源库所有集合，再应用白名单/黑名单过滤。
2. 逐集合处理：检查目标是否非空（非空且 `allow_target_non_empty=false` 时拒绝执行，`--drop-target` 时先清空），然后通过服务端游标流式读取（`no_cursor_timeout=True`），按可配置的 `batch_size` 分批写入。
3. 迁移完成后：对目标端执行精确 `count_documents()`，与源端数量对比，输出逐集合和汇总数量。

**logging_utils.py** — 为每个集合创建独立的 FileHandler 日志文件，存放在 `logs/`（或配置的 `log_directory`）下。集合名中的 `/` 会被替换为 `_`。通过已解析路径判断 logger 是否已存在，避免重复调用时添加重复 handler。

### 两个迁移器的关键差异

| 方面 | MongoDB → MongoDB | MongoDB → PostgreSQL |
|---|---|---|
| 目标连接 | `pymongo.MongoClient` | `psycopg.connect()` |
| 目标配置字段 | `target.uri` + `target.database` + `target.collection` | `target.dsn` + `target.schema` |
| Schema 管理 | 无（MongoDB 隐式创建） | `CREATE SCHEMA IF NOT EXISTS`、`CREATE TABLE IF NOT EXISTS` |
| 表命名 | 与源集合名相同 | 集合名清理为 `[a-z0-9_]+`，如 `htfj.files` → `htfj_files` |
| 表结构 | 不适用 | `mongo_id TEXT PK`、`document JSONB`、`source_database`、`source_collection`、`migrated_at TIMESTAMPTZ` |
| 文档转换 | 原样透传 | `bson.json_util.dumps` → `json.loads`，在 JSONB 中保留 BSON 类型信息 |
| 批量写入 | `insert_many(batch, ordered=...)` | `executemany(INSERT INTO ...)` 配合 `Jsonb()` 包装 |
| 清空目标 | `collection.drop()` | `TRUNCATE TABLE` |

### 配置文件详细说明

所有配置均为 JSON 格式，包含 `source`、`target` 和可选的 `migration` 三个顶层块。配置文件名无固定要求，通过 `--config` 参数指定路径即可。仓库提供了 4 个示例文件作为模板，位于 `config/` 目录下。

---

#### 顶层结构

```json
{
  "source": { ... },     // 必填 — 源 MongoDB 连接信息
  "target": { ... },     // 必填 — 目标端连接信息（MongoDB 或 PostgreSQL）
  "migration": { ... }   // 可选 — 迁移行为控制，不填则全部使用默认值
}
```

---

#### 一、`source` 块（两种迁移器通用）

源端永远是 MongoDB，字段完全相同：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `uri` | `string` | **是** | MongoDB 连接 URI，含用户名、密码、主机、端口及认证参数。示例：`mongodb://user:pass@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl` |
| `database` | `string` | **是** | 源数据库名称 |
| `collection` | `string` | 视模式 | 源集合名称。**单集合模式必填**，整库模式**必须省略**（程序自动枚举源库所有集合） |

**单集合模式示例：**
```json
"source": {
  "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
  "database": "htgl",
  "collection": "htfj.files"
}
```

**整库模式示例：**
```json
"source": {
  "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
  "database": "htgl"
}
```

---

#### 二、`target` 块 — MongoDB 目标（M→M 迁移器）

`mongo_migrator` 使用 `EndpointConfig` dataclass：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `uri` | `string` | **是** | 目标 MongoDB 连接 URI。示例：`mongodb://admin:pass@10.82.193.4:27017/` |
| `database` | `string` | **是** | 目标数据库名称 |
| `collection` | `string` | 视模式 | 目标集合名称。**单集合模式必填**，**整库模式必须省略**（程序按源集合名逐个推导） |

**校验规则：**
- 整库模式下填写 `target.collection` 会直接抛出 `ValueError`——整库模式的目标集合名由程序从源端自动推导，不应手工写死。

**单集合模式示例：**
```json
"target": {
  "uri": "mongodb://admin:adminStrongPassW0rD123!@10.82.193.4:27017/",
  "database": "htgl",
  "collection": "htfj.files"
}
```

**整库模式示例：**
```json
"target": {
  "uri": "mongodb://admin:adminStrongPassW0rD123!@10.82.193.4:27017/",
  "database": "htgl"
}
```

---

#### 三、`target` 块 — PostgreSQL 目标（M→PG 迁移器）

`mongo_to_postgres_migrator` 使用 `TargetConfig` dataclass，字段与 M→M 完全不同：

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `dsn` | `string` | **是** | — | PostgreSQL 连接字符串（DSN 格式）。示例：`postgresql://postgres:pass@10.82.193.4:5432/htgl` |
| `schema` | `string` | **是** | `"mongo_import"` | 目标 PostgreSQL schema 名称。迁移前自动执行 `CREATE SCHEMA IF NOT EXISTS`。所有集合对应的表都创建在此 schema 下 |

**注意：** M→PG 迁移器的 `target` 块没有 `database` 和 `collection` 字段——数据库名已包含在 DSN 中，集合名由程序从源端推导并清理为合法的 PostgreSQL 表名（如 `htfj.files` → `htfj_files`）。

**示例：**
```json
"target": {
  "dsn": "postgresql://postgres:postgresStrongPassW0rD123!@10.82.193.4:5432/htgl",
  "schema": "mongo_import"
}
```

---

#### 四、`migration` 块（可选，两种迁移器共用大部分字段）

所有 `migration` 字段均可选，不填则使用默认值。字段在两个迁移器中的差异见标注。

| 字段 | 类型 | 默认值 | 适用 | 说明 |
|---|---|---|---|---|
| `mode` | `"collection"` 或 `"database"` | `"collection"` | 两者 | 迁移模式。`collection` = 单集合；`database` = 整库（自动枚举源库所有集合） |
| `batch_size` | `int` | `1000` | 两者 | 每批读写的文档数量。必须 `> 0`，否则抛 `ValueError`。值越小内存占用越低但网络往返越多 |
| `ordered` | `bool` | `true` | **仅 M→M** | 是否有序批量插入。`true` 时遇到错误立即停止当前批次；`false` 时跳过失败文档继续插入其余文档。对应 pymongo `insert_many(ordered=...)` 参数 |
| `allow_target_non_empty` | `bool` | `false` | 两者 | 是否允许目标集合/表非空时继续迁移。默认 `false`：目标非空则拒绝执行（保护数据）。传 `--drop-target` CLI 参数可强制清空目标后迁移 |
| `include_collections` | `list[str]` | `[]` | 两者 | **整库模式专用**。集合白名单。非空时仅迁移列表中的集合；空列表表示不过滤（即包含所有集合）。单集合模式下无意义 |
| `exclude_collections` | `list[str]` | `[]` | 两者 | **整库模式专用**。集合黑名单。列表中的集合不迁移。与白名单可同时使用：先取白名单（空则全量），再排除黑名单 |
| `log_directory` | `string` | `"logs"`（M→M）或 `"logs/postgres"`（M→PG） | 两者 | 日志输出目录。每个集合的日志文件独立存放于此目录下，文件名格式为 `{集合名}.log`（`/` 替换为 `_`） |
| `progress_log_every` | `int` | `1000` | 两者 | 每迁移多少条文档输出一次进度日志。必须 `> 0`，否则抛 `ValueError`。设为 `1` 则每条都打日志（仅调试时推荐） |
| `use_estimated_counts` | `bool` | `true` | 两者 | 是否使用 MongoDB `estimated_document_count()` 做迁移前的数量预估。`true` 时速度快但数值近似；`false` 时使用精确 `count_documents()`。**不影响迁移后的最终精确校验**——最终校验始终使用精确计数 |

---

#### 五、两种模式的校验规则

**单集合模式（`mode: "collection"`）校验：**
- `source.collection` **必填**
- M→M 迁移器：`target.collection` **必填**
- M→PG 迁移器：`source.collection` 必填，`target` 无 collection 字段（集合名从 `source.collection` 推导）

**整库模式（`mode: "database"`）校验：**
- `source.collection` **必须省略**——否则抛 `ValueError`
- M→M 迁移器：`target.collection` **必须省略**——否则抛 `ValueError`
- M→PG 迁移器：`source.collection` 必须省略
- 集合列表由程序自动枚举源库所有集合，再经 `include_collections` / `exclude_collections` 过滤

---

#### 六、完整配置示例

**MongoDB → MongoDB，单集合：**（`config/mongo_to_mongo.sample.json`）
```json
{
  "source": {
    "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
    "database": "htgl",
    "collection": "htfj.files"
  },
  "target": {
    "uri": "mongodb://admin:adminStrongPassW0rD123!@10.82.193.4:27017/",
    "database": "htgl",
    "collection": "htfj.files"
  },
  "migration": {
    "mode": "collection",
    "batch_size": 10,
    "ordered": true,
    "allow_target_non_empty": false,
    "include_collections": [],
    "exclude_collections": [],
    "log_directory": "logs",
    "progress_log_every": 100,
    "use_estimated_counts": true
  }
}
```

**MongoDB → PostgreSQL，单集合：**（`config/mongo_to_postgres.sample.json`）
```json
{
  "source": {
    "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
    "database": "htgl",
    "collection": "users"
  },
  "target": {
    "dsn": "postgresql://postgres:postgresStrongPassW0rD123!@10.82.193.4:5432/htgl",
    "schema": "mongo_import"
  },
  "migration": {
    "mode": "collection",
    "batch_size": 1000,
    "allow_target_non_empty": false,
    "include_collections": [],
    "exclude_collections": [],
    "log_directory": "logs/postgres",
    "progress_log_every": 1000,
    "use_estimated_counts": true
  }
}
```
> 注意：M→PG 单集合模式下，`migration` 块**没有** `ordered` 字段（该字段仅 M→M 有效）。

**MongoDB → MongoDB，整库：**（`config/mongo_database.sample.json`）
```json
{
  "source": {
    "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
    "database": "htgl"
  },
  "target": {
    "uri": "mongodb://admin:adminStrongPassW0rD123!@10.82.193.4:27017/",
    "database": "htgl"
  },
  "migration": {
    "mode": "database",
    "batch_size": 1000,
    "ordered": true,
    "allow_target_non_empty": false,
    "include_collections": [],
    "exclude_collections": [],
    "log_directory": "logs",
    "progress_log_every": 1000,
    "use_estimated_counts": true
  }
}
```
> 注意：source 和 target 中**均无** `collection` 字段。

**MongoDB → PostgreSQL，整库：**（`config/mongo_database_to_postgres.sample.json`）
```json
{
  "source": {
    "uri": "mongodb://htread:xxbhtshmture@10.81.70.27:27017/htgl?authMechanism=DEFAULT&authSource=htgl",
    "database": "htgl"
  },
  "target": {
    "dsn": "postgresql://postgres:postgresStrongPassW0rD123!@10.82.193.4:5432/htgl",
    "schema": "mongo_import"
  },
  "migration": {
    "mode": "database",
    "batch_size": 1000,
    "allow_target_non_empty": false,
    "include_collections": [],
    "exclude_collections": [],
    "log_directory": "logs/postgres",
    "progress_log_every": 1000,
    "use_estimated_counts": true
  }
}
```
> 注意：此模式下 source 无 `collection` 字段；`migration` 块没有 `ordered` 字段。

### Docker 入口路由

`docker-entrypoint.sh` 接受 `mongo-to-mongo` 或 `mongo-to-postgres` 作为第一个位置参数（也可通过 `MIGRATOR_MODE` 环境变量设置），并路由到对应的 Python 模块。默认回退为 `mongo-to-mongo`。

## 依赖

- **pymongo 4.12.0** — MongoDB 驱动（两个迁移器共用）
- **psycopg[binary] 3.2.9** — PostgreSQL 驱动（仅 M→PG 迁移器使用）
- **bson** — 随 pymongo 捆绑提供，M→PG 迁移器用于 `json_util`
