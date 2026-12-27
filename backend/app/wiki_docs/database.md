<!-- title: 数据库（PostgreSQL） | section: database | summary: Orbit 数据库切换说明：从 SQLite 切换到 PostgreSQL 的步骤、迁移、回退与注意事项 -->
# 数据库（PostgreSQL）

默认继续使用内置 SQLite（`orbit.db`），无需任何配置。需要多实例并发、更大数据量或集中备份时，可切换到 PostgreSQL。切换只影响服务端存储，页面与接口保持不变。

## 1. 切换到 PostgreSQL

**默认仍是 SQLite**：不设置 `ORBIT_DATABASE_URL` 时，Orbit 继续使用 `sqlite:///./orbit.db`，已有部署无需改动。确认切换后，先停止 Orbit 服务并备份 `orbit.db`，再设置环境变量并重启。

```bash
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"
```

仓库根目录提供了 `docker-compose.postgres.yml`（PostgreSQL 18，映射端口 `15433`）：

```bash
docker compose -f docker-compose.postgres.yml up -d
docker compose -f docker-compose.postgres.yml ps
docker compose -f docker-compose.postgres.yml exec <service> pg_isready -U orbit -d orbit
docker compose -f docker-compose.postgres.yml logs -f
docker compose -f docker-compose.postgres.yml stop
```

- **先备份**：停服后复制 `orbit.db` 及同目录的 `orbit.db-wal` / `orbit.db-shm`，确认备份可读再继续。
- **健康检查**：`ps` 中数据库服务显示 `healthy`（或日志出现 `database system is ready to accept connections`）后再启动 Orbit；首次初始化数据目录可能需要几十秒。
- **端口冲突**：`15433` 被占用时修改 compose 的端口映射，并同步修改 `ORBIT_DATABASE_URL` 中的端口。

## 2. 数据迁移

迁移脚本按表读取 SQLite、写入 PostgreSQL，并逐表打印行数。先用 `--dry-run` 演练，确认表清单与行数无误，再执行正式迁移；`--truncate` 会先清空目标库同名表，适合首次切换或重复演练。

- **先演练**：`--dry-run` 只读 SQLite 并输出逐表行数，不会写入 PostgreSQL。
- **清空目标**：`--truncate` 在写入前清空目标表，避免主键冲突；目标库有真实数据时不要加。
- **逐表行数**：脚本对每张表输出 `source` / `target` 行数，两者一致才算完成。
- **序列重置**：迁移后脚本按各表最大 `id` 重置 PostgreSQL 自增序列，避免新写入撞上已有主键；可查 `pg_sequences` 抽查 `last_value`。

迁移完成后重启 Orbit（`ORBIT_DATABASE_URL` 指向同一个 PostgreSQL），再验证逐表行数与 SQLite 一致。

## 3. 回退到 SQLite

回退只需把 `ORBIT_DATABASE_URL` 改回 `sqlite:///./orbit.db`（或直接删除该变量，默认值相同）并重启服务。切换期间 SQLite 文件不会被改写，回退后看到的是切换前的数据；切换后在 PostgreSQL 里新增的数据不会自动回灌，需要保留时请先导出。

```bash
export ORBIT_DATABASE_URL="sqlite:///./orbit.db"
# 或者直接移除该变量
unset ORBIT_DATABASE_URL
```

## 4. 注意事项

- **先备份再操作**：SQLite 停服后复制文件；PostgreSQL 用 `pg_dump` 定期备份，并在迁移前额外打一份快照。
- **停服迁移**：迁移期间停止 Orbit，避免切换过程中新写入只落在 SQLite 而丢失；迁移完成、验证行数后再用 PostgreSQL 启动。
- **连接池**：PostgreSQL 建议开启 `pool_pre_ping`，数据库重启或空闲连接被回收后自动重连；`pool_size` / `max_overflow` / `pool_recycle` 按并发与数据库连接上限调整。
- **长事务与锁**：`--truncate` 会对目标表加锁，迁移期间不要有其他写入；应用侧避免长事务，必要时设置 `statement_timeout` 与 `idle_in_transaction_session_timeout`。
- **备份策略**：至少每日一次全量备份并保留多份，定期做恢复演练；备份文件与数据库不要放在同一块磁盘。

```bash
# 停服后备份 SQLite（含 WAL / SHM）
cp -a orbit.db "orbit.db.bak-$(date +%Y%m%d%H%M%S)"

# PostgreSQL 全量备份（custom 格式，便于 pg_restore）
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \
  -Fc -f "orbit-$(date +%Y%m%d).dump"

# 恢复示例
pg_restore -h 127.0.0.1 -p 15433 -U orbit -d orbit \
  --clean --if-exists "orbit-20261225.dump"
```

当前数据库信息由需登录的 `GET /system/database` 提供，返回 `{ dialect, driver, version, database }`；`version` 获取失败时为 `null`，页面显示「未知」。
