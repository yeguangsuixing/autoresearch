<!-- title: 环境升级指南 | section: upgrade | summary: Orbit 环境升级指南：升级前准备、拉取代码、更新依赖、SQLite/PostgreSQL 升级步骤、回退、检查清单与跨平台注意 -->
# 环境升级指南

适用于已在本机或服务器跑起来的 Orbit：把代码与依赖升级到当前 `main`，再按需决定继续使用 SQLite 还是切换到 PostgreSQL。全程不需要重新构建前端——`frontend/dist` 是随仓库提交的产物，拉取代码后即更新。

## 升级前

- **备份数据库**：停止 Orbit 后备份 `backend/orbit.db`，连同同目录的 `orbit.db-wal` / `orbit.db-shm` 一起复制；确认备份可读再继续。
- **记录当前版本**：在仓库根目录执行 `git rev-parse --short HEAD`，出问题时便于对照与回退。
- **确认没有正在运行的关键实验**：升级需要重启服务，运行中的实验会中断；等实验结束或先暂停调度。

```bash
python -c "import sqlite3, datetime; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.bak-' + datetime.datetime.now().strftime('%Y%m%d%H%M%S')); s.backup(d); d.close(); s.close()"
git rev-parse --short HEAD
```

## 第 1 步：拉取代码

在仓库根目录执行 `git pull --ff-only origin main`。若提示本地有未提交改动，先提交、暂存或还原后再拉取，不要强行覆盖。拉取完成后 `frontend/dist` 已随代码更新，**无需执行 `npm run build`**。

```bash
git status --short
git pull --ff-only origin main
git status --short frontend/dist
```

## 第 2 步：更新后端依赖

本次新增了 PostgreSQL 驱动 `psycopg[binary]>=3.2`（声明在 `backend/pyproject.toml`）。在仓库根目录用后端虚拟环境的 Python 安装一次即可，之后升级不必重复。

```bash
backend\.venv\Scripts\python.exe -m pip install -e backend    # Windows
backend/.venv/bin/python -m pip install -e backend             # macOS / Linux

# 或只补装 PostgreSQL 驱动（backend 目录执行）
python -m pip install "psycopg[binary]>=3.2"
```

## 第 3 步 A：继续用 SQLite（最小升级）

不做任何数据库配置时，Orbit 仍使用 `sqlite:///./orbit.db`（位于 `backend` 目录），数据与升级前完全一致。直接用原来的方式重启服务，然后确认 `/healthz` 与页面正常即可。

## 第 3 步 B：切换到 PostgreSQL

需要多实例并发、更大数据量或集中备份时再切换。切换只影响服务端存储，页面与接口保持不变；确认迁移成功前不要删除 SQLite 文件。

### B-1. 启动 PostgreSQL

先安装 Docker（如未安装）。仓库根目录提供了 `docker-compose.postgres.yml`：项目名 `orbit`、容器 `orbit-postgres`、数据卷 `orbit_pg_data`、端口 `15433`，用户 / 密码 / 库名均为 `orbit`。

```bash
docker compose -f docker-compose.postgres.yml up -d
docker ps --filter name=orbit-postgres
docker compose -f docker-compose.postgres.yml logs -f
```

### B-2. 停止 Orbit 服务

迁移期间必须停服，避免新写入只落在 SQLite 而在切换后丢失。

### B-3. 备份并复制 SQLite

在 `backend` 目录执行下面的 Python backup 一行命令，生成一份一致的副本供迁移使用（Windows / macOS / Linux 通用，无需安装 `sqlite3` 命令行工具）。

```bash
python -c "import sqlite3; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.pgcopy'); s.backup(d); d.close(); s.close()"
```

### B-4. 初始化目标表结构

目标表需先建好，迁移脚本只负责写数据。在 `backend` 目录执行：

```bash
python -c "from app.db.session import make_engine, init_schema; init_schema(make_engine('postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'))"
```

### B-5. 迁移数据

先 `--dry-run` 演练，确认表清单与行数无误；再执行正式迁移，`--truncate` 会先清空目标库同名表，避免主键冲突。脚本逐表输出 `source` / `target` 行数，完成后按各表最大 `id` 重置 PostgreSQL 自增序列。

```bash
python -m scripts.migrate_sqlite_to_pg \
  --sqlite ./orbit.db.pgcopy \
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \
  --dry-run

python -m scripts.migrate_sqlite_to_pg \
  --sqlite ./orbit.db.pgcopy \
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \
  --truncate
```

直接迁移 `./orbit.db` 也可以；使用副本可避免迁移期间的文件锁冲突。

### B-6. 设置环境变量并重启

把 `ORBIT_DATABASE_URL` 指向同一个 PostgreSQL，再用原来的方式启动服务。Windows 的计划任务 / 启动脚本、macOS/Linux 的 systemd 或 shell 都要写到实际启动进程的那一层。

```bash
$env:ORBIT_DATABASE_URL = 'postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'   # Windows 计划任务启动脚本
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"   # macOS / Linux systemd 或 shell
```

### B-7. 验证

登录后请求 `GET /api/v1/system/database`，返回 `dialect` 为 `postgresql` 即切换成功；也可以直接刷新本页上方「数据库」卡片查看。最后对比迁移输出的逐表行数，确认与 SQLite 一致。

```bash
curl -s -H "Authorization: Bearer <token>" \
  http://127.0.0.1:8000/api/v1/system/database
# 期望 dialect 为 postgresql，例如：
# {"dialect":"postgresql","driver":"psycopg","version":"PostgreSQL 18.x","database":"orbit"}
```

## 回退

回退只需删掉 `ORBIT_DATABASE_URL`（或改回 `sqlite:///./orbit.db`）并重启服务，SQLite 文件仍保留切换前的数据。注意：**切换后写入 PostgreSQL 的新数据不会自动回到 SQLite**，需要保留时先导出。

```bash
Remove-Item Env:ORBIT_DATABASE_URL   # Windows
unset ORBIT_DATABASE_URL             # macOS / Linux

# 回退前如需保留 PostgreSQL 中的新数据，先导出
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \
  -Fc -f "orbit-before-rollback.dump"
```

## 升级后检查清单

| 检查项 | 预期 |
|--------|------|
| 版本页与通知铃铛 | 能正常打开，版本号与 `git rev-parse --short HEAD` 一致，未读徽标正常。 |
| 数据库卡片 | 本页「数据库」卡片显示 SQLite 或 PostgreSQL，与当前配置一致。 |
| `/healthz` | 返回 200 与健康状态。 |
| 最近实验与对话 | 列表、详情与历史消息均可打开，数据没有缺失。 |
| 通知 Webhook | 原已启用的 Webhook 仍为「已启用」，可点「发送测试通知」确认外发链路。 |

## 跨平台注意

- **Windows**：环境变量要写在计划任务实际执行的启动脚本里（`$env:ORBIT_DATABASE_URL = ...`），在交互式 PowerShell 里临时设置不会传递到已注册的计划任务。
- **macOS / Linux**：systemd 服务用 `Environment=ORBIT_DATABASE_URL=...`；也可以写进项目根目录的 `.env`，但**不要提交**（已被 `.gitignore` 忽略）。
- **Docker 不可用**：也可以连接已有的 PostgreSQL，只需把 `ORBIT_DATABASE_URL` 指向对应实例，并同样先建表、再迁移。
- **端口冲突**：`15433` 被占用时修改 compose 的端口映射，并同步修改 `ORBIT_DATABASE_URL` 中的端口。
