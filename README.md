# Orbit · 自主研究平台（全栈重构版）

将原单文件原型 `reference/Orbit-Control.html` 重构为 **Python FastAPI + SQLAlchemy 后端** 与 **Vue 3 + Vite + TypeScript 前端** 的可运行全栈应用。项目、目标、实验、知识库、存储、租户与 Prompt 配置均由数据库持久化；实验推进与 Agent 行为由后端确定性模拟引擎驱动（真实 LLM / SSH / GPU 执行通过 Provider 层预留，不在本轮范围）。

## 目录结构

```text
autoresearch/
├── reference/Orbit-Control.html   # 原静态原型（保留对照）
├── backend/                       # FastAPI + SQLAlchemy 2.0
│   ├── app/
│   │   ├── main.py                # 应用工厂、lifespan 调度器、静态前端托管
│   │   ├── core/                  # 配置、JWT/加密、依赖、SSE 事件总线
│   │   ├── db/                    # Base/Session/种子数据
│   │   ├── models/                # 全部 ORM 表
│   │   ├── api/v1/routes.py       # REST + SSE 接口
│   │   └── services/              # sim / projects / goals / reports / storage / prompts / locks
│   └── tests/                     # pytest：认证、项目对话、调度、干预、报告、图谱、审阅、存储、管理
├── frontend/                      # Vue 3 + Vite + TS
│   ├── src/api/                   # fetch 客户端、SSE、类型
│   ├── src/stores/                # Pinia：auth / settings / ui
│   ├── src/components/            # GraphView(d3-zoom)、ReportDrawer、ReviewDialog、TargetDialog 等
│   ├── src/views/                 # 登录、总览、项目、档案、对话、研究、存储、账号
│   └── tests/                     # Vitest 单元测试
└── e2e/                           # Playwright 端到端测试（本机 Chrome）
```

## 快速开始

要求：Python 3.11+、Node 20+、本机 Chrome/Chromium（E2E 使用）。

```powershell
# 后端
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

# 前端构建（由后端托管 dist）
cd ..\frontend
npm install
npm run build

# 启动（在 backend 目录）
cd ..\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开 http://127.0.0.1:8000 。演示账号密码均为 `orbit123`：

| 企业 | 用户 | 角色 |
|---|---|---|
| 星河智能 | 林澈 `lin@xinghe.example` | 企业管理员（拥有 CNN、实时语音降噪） |
| 星河智能 | 宋宁 `song@xinghe.example` | 成员（拥有远场语音增强，可见共享项目） |
| 云川声学 | 沈言 `shen@yunchuan.example` | 企业管理员（车内降噪，跨企业不可见） |
| 平台 | 平台管理员 `admin@orbit.example` | 平台管理员（企业与成员管理） |

常用环境变量（前缀 `ORBIT_`）：`DATABASE_URL`（默认 `sqlite:///./orbit.db`）、`SIM_TICK_SECONDS`（默认 1.0）、`SIM_AUTOSTART`、`SEED_DEMO`、`JWT_SECRET`、`FERNET_SECRET`、`FRONTEND_DIST`。

## 测试

```powershell
# 后端（含覆盖率）
cd backend
.\.venv\Scripts\python.exe -m pytest --cov=app --cov-report=term-missing
.\.venv\Scripts\ruff.exe check app tests

# 前端
cd ..\frontend
npm run typecheck
npm run test:unit
npm run build

# 端到端（自动启动后端并托管 dist，使用本机 Chrome）
cd ..\e2e
..\backend\.venv\Scripts\python.exe -m pytest -q test_fullstack.py
```

可通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定浏览器路径。E2E 截图输出到 `e2e/test-results/`。

## 已实现功能

- **多租户与认证**：JWT 登录、企业/成员/平台管理员角色、跨企业 404 隔离、企业共享项目只读、审计日志。
- **个人 Agent 配置**：Base URL / 模型 / API Key（Fernet 加密存储、脱敏返回）/ 公共 System Prompt；四套场景 Prompt（新建项目、修改项目、新建目标、协调者派发）支持编辑、重置、拼装预览。
- **项目与对话**：新建/修改项目草稿、多轮消息、多目录训练数据源（名称/类别/目录/权重/来源）、独立测试集追加、配置版本与 D 版本快照（只影响后续派发的实验）、共享。
- **目标与资源**：指标阈值、测试集锁定、CPU 并发或 GPU 每卡槽位（如 GPU 0×2 + GPU 2×3）、开始/暂停/恢复/终止、并发调整。
- **模拟调度引擎**：异步补位、按槽位/设备派发、每 1 秒 tick 推进、完成即总结写入知识库、Checkpoint 保护、任务书 Prompt 快照。
- **人工干预**：方向指导、停止选中实验并冻结槽位（其余继续补位）、全部停止并锁定、增补数据后恢复派发（新实验使用最新 D 版本）、修订目标（关联新目标，原目标保留）。
- **实验图谱**：聚焦/最佳路径/最近模式、窗口外历史来源、运行中进度环、d3-zoom 自由拖拽（可拖出画布）与滚轮缩放、适配找回、点击节点打开报告。
- **实验报告**：协调者 + 实验 Agent 七章节结构化报告（背景、借鉴成果、目标假设、方案改动与 diff、运行信息与数据快照、训练曲线与结果、复核结论与经验）、来源/下游跳转、声学波形与试听。
- **变更审阅**：按文件/变更块查看、左右对照与统一视图、折叠、换行、搜索、分页、40 文件 / 9,600 行大型样例。
- **存储与管理**：磁盘水位、Checkpoint 引用保护、锁定与自动清理模拟、企业/成员管理。

## 说明

- 训练指标、路径、日志、Checkpoint 与资源消耗为后端确定性模拟数据。
- 单进程内使用全局写锁串行化目标变更与后台 tick，避免“全部停止”与自动补位交错；SQLite 开发/测试，模型保持 PostgreSQL 兼容。
