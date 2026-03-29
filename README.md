# MongoDB 迁移工具

这个项目提供两套命令行迁移程序：

- MongoDB -> MongoDB
- MongoDB -> PostgreSQL

两套工具都支持：

- 单集合迁移
- 整库迁移
- 集合白名单与黑名单
- 每个集合单独日志
- 基于数量的迁移汇总校验

无论是哪种迁移方式，源 MongoDB 都只会被读取，不会执行插入、更新或删除操作。

## 本地运行

先创建并激活虚拟环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

MongoDB -> MongoDB，单集合迁移：

```bash
python -m mongo_migrator.cli --config config/mongo_to_mongo.sample.json
```

MongoDB -> MongoDB，整库迁移：

```bash
python -m mongo_migrator.cli --config config/mongo_database.sample.json
```

MongoDB -> PostgreSQL，单集合迁移：

```bash
python -m mongo_to_postgres_migrator.cli --config config/mongo_to_postgres.sample.json
```

MongoDB -> PostgreSQL，整库迁移：

```bash
python -m mongo_to_postgres_migrator.cli --config config/mongo_database_to_postgres.sample.json
```

如果希望迁移前先清空目标端，可以在命令后追加 `--drop-target`。

## 配置文件

- [config/mongo_to_mongo.sample.json](/Users/sunyeliang/work_dir/我的目录/wsrc/mongodb_migration/config/mongo_to_mongo.sample.json)
- [config/mongo_database.sample.json](/Users/sunyeliang/work_dir/我的目录/wsrc/mongodb_migration/config/mongo_database.sample.json)
- [config/mongo_to_postgres.sample.json](/Users/sunyeliang/work_dir/我的目录/wsrc/mongodb_migration/config/mongo_to_postgres.sample.json)
- [config/mongo_database_to_postgres.sample.json](/Users/sunyeliang/work_dir/我的目录/wsrc/mongodb_migration/config/mongo_database_to_postgres.sample.json)

`mode` 可选值：

- `collection`：迁移单个集合
- `database`：迁移一个数据库下匹配到的全部集合

说明：

- `include_collections` 作为白名单使用
- `exclude_collections` 作为黑名单使用
- `use_estimated_counts=true` 只影响迁移开始前的数量预估，不影响最终精确校验

## PostgreSQL 落库方式

MongoDB -> PostgreSQL 的迁移程序会把 MongoDB 文档完整保存在 `JSONB` 字段中，尽量保留原始文档结构。

每个 MongoDB 集合会映射成 PostgreSQL 中同一 schema 下的一张表。

当前表结构如下：

- `mongo_id`：MongoDB 原始 `_id`，存为文本
- `document`：完整 MongoDB 文档，存为 `JSONB`
- `source_database`：源数据库名
- `source_collection`：源集合名
- `migrated_at`：迁移写入时间

集合名会自动转换成 PostgreSQL 可接受的表名。例如：

- `htfj.files` -> `htfj_files`

## Docker

构建镜像：

```bash
docker build -t mongo-migrator:latest .
```

容器支持通过第一个位置参数选择迁移模式：

- `mongo-to-mongo`
- `mongo-to-postgres`

MongoDB -> MongoDB：

```bash
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/logs:/app/logs" \
  mongo-migrator:latest \
  mongo-to-mongo \
  --config /app/config/mongo_database.sample.json --drop-target
```

MongoDB -> PostgreSQL：

```bash
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "$(pwd)/config:/app/config" \
  -v "$(pwd)/logs:/app/logs" \
  mongo-migrator:latest \
  mongo-to-postgres \
  --config /app/config/mongo_database_to_postgres.sample.json --drop-target
```

也可以使用包装脚本：

```bash
chmod +x run_docker_migration.sh
./run_docker_migration.sh --config /app/config/mongo_database.sample.json --drop-target
MIGRATOR_MODE=mongo-to-postgres ./run_docker_migration.sh --config /app/config/mongo_database_to_postgres.sample.json --drop-target
```

镜像默认以非 root 用户运行。运行容器时传入 `--user "$(id -u):$(id -g)"`，通常能让挂载目录的权限表现更稳定、更符合宿主机当前用户的预期。
