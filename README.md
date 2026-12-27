# FastAPI 技术文档与故障排查助手

面向 FastAPI 初学者的本机 422 排障工作台：用可复测案例、OpenAPI 静态校验、本地混合检索、可控修复副本与可选 MySQL 存储，把“报错定位 → 依据核对 → 人工确认 → 复测归档”做成可验证的工程闭环。

> 协议：本项目采用 [MIT License](LICENSE)。

## 核心亮点

- **复测闭环与静态校验**：内置进程内订单复测接口（422 → 422 → 200），支持解析 Bash curl 与 OpenAPI 3.x JSON，在本地生成可核对副本并导出 curl / Python httpx 示例。
- **规则路由 + 混合检索**：明确错误码直查本地 Pydantic 规则，自然语言问题合并 BM25 与向量检索（`multilingual-e5-small` + Chroma），信息不足时直接追问，避免无谓调用模型。
- **插件采集与可控修复流程**：本机插件按请求留存脱敏线索与候选来源；支持一键本地排查、只读工具排查、两轮本地预演和可恢复的 LangGraph 工作流。
- **双后端排障记录**：默认零配置 SQLite（`cases.db`），可选切换到 MySQL 8.4（`PyMySQL` 可选依赖 + 单向预检迁移 + 容器持久化）。
- **离线优先与严格隐私边界**：核心演示、静态校验、本地分析与自动化测试均无需密钥和联网；仅在显式授权后才把脱敏结构发送给 DeepSeek。

## 三档启动方式

| 档位 | 适用场景 | 额外依赖 / 服务 | 启动入口 | 费用与联网 |
| --- | --- | --- | --- | --- |
| **Lite（默认）** | 订单复测、curl/422 导入、OpenAPI 校验、规则排查、修复副本、SQLite 记录 | 仅需 [requirements.txt](requirements.txt) 与已构建前端（无需向量库、密钥或 MySQL） | Windows 双击 [start_demo.cmd](start_demo.cmd)（插件入口：[start_plugin_demo.cmd](start_plugin_demo.cmd)）；或 `docker compose up -d --wait app` | **0 费用**，纯本机 |
| **Full（含文档检索）** | Lite 全部功能 + 跨文档 BM25 / E5 向量混合检索（`POST /ask/rag` 文档问答） | 加装 CPU 版 `torch`、`sentence-transformers`、`chromadb`，预取 E5 缓存并建库 | 建库后沿用 Lite 启动入口（详见 [手动环境与建库](docs/usage.md#手动运行后端windows--powershell)） | 首次预取模型与下载文档需联网，建库后可离线 |
| **可选 MySQL 8.4** | 将 `cases` 与 `case_resolutions` 切到独立 MySQL 服务（单向迁移、容器持久化） | 加装 [requirements-mysql.txt](requirements-mysql.txt)，配置 `.env`，启用 `--profile mysql`（镜像构建加 `WITH_MYSQL=1`） | `docker compose --profile mysql up -d --wait mysql` + 迁移/启服务（详见 [MySQL 8.4 接入与迁移](docs/usage.md#263-可选-mysql-84)） | **0 费用**，仅限本机或可信私网 |

> **SQLite 与 MySQL 为二选一后端，不会自动同步；正式启用 MySQL 并写入新数据后，切回 SQLite 只会看到旧快照，请勿来回切换。**

### Windows 快速开始（新克隆仓库）

确认已安装 Python 3.13 与 Node.js 24，在项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\start_demo.cmd
```

启动器优先复用上次可用端口（首次尝试 `8765`），被占用或遭系统保留时自动换用空闲端口；需固定端口时可传 `--port`。使用本机插件采集请双击 [start_plugin_demo.cmd](start_plugin_demo.cmd)。完整手动命令、Full 检索建库与 MySQL 迁移步骤见 [docs/usage.md](docs/usage.md)。

### Docker 快速开始

```powershell
# Lite：跳过模型预取与建库，直接构建启动
docker compose build app
docker compose up -d --wait app
Get-Content -Raw -Encoding UTF8 .\check_deployment.py | docker compose exec -T app python - --skip-index
```

如需完整混合检索（Full），首次额外执行模型预取与建库脚本；如需 MySQL 驱动，构建时传 `--build-arg WITH_MYSQL=1`。完整命令与 `WORKFLOW_ORIGIN` 说明见 [Docker 章节](docs/usage.md#使用-docker-启动网页版)。

## 隐私边界与安全默认值

- **默认不调用云端模型**：订单复测、curl 解析、OpenAPI 校验、一键本地排查和预演均在本机运行，零外部请求。
- **仅传脱敏结构**：手动勾选 DeepSeek 后，只发送脱敏字段位置、错误类型、约束摘要及检索资料；不会自动发送凭据、Cookie 或业务原值。请勿粘贴真实密钥或个人信息。
- **记录与提示词隔离**：修复笔记（`case_resolutions`）仅在点击「查看本机已复测记录」时查询，**永不拼入模型提示词**；工作流与向量库各自独立存放。
- **失败关闭（fail-closed）**：`CASES_BACKEND` 配置异常、缺驱动、缺表或连接失败时返回脱敏 `503`，绝不静默新建或切回其他数据库。
- **本机监听与权限**：默认绑定 `127.0.0.1`；Docker 容器默认关闭工作流接口访问，MySQL 驱动关闭 TLS（`ssl_disabled=True`），仅用于本机或可信私网演示。

## 网页 6 个页面一览

| 页面 | 实际行为 |
| --- | --- |
| 故障复测 | `GET /ask/demo` / `POST /ask/demo` 在进程内执行三条订单示例（422 → 422 → 200），支持改参复测 |
| 请求导入 | 浏览器内解析 Bash curl 或 422 JSON，遮盖常见敏感值，生成确认后副本并导出 curl / httpx |
| 排障问答 | `POST /ask/rag` 按错误码路由规则或混合检索文档，支持纯本地模式与确认后保存记录 |
| 接口校验 | `POST /ask/check` 只读解析本地 OpenAPI 3.x JSON，静态核对脱敏请求，不连接目标地址 |
| 排障记录 | 手动记录修复方法并确认复测状态，按整组 `loc` 与 `type` 精确匹配推荐 |
| 最近故障 | 通过本机插件查看同一次请求的字段、约束与候选来源（仅本机启动器挂载） |

## 测试、评测与 CI

项目已配置 GitHub Actions CI（[.github/workflows/ci.yml](.github/workflows/ci.yml)），在每次推送到 `master` 或提交 PR 时自动离线运行：

- 后端（Python 3.13）：安装 `requirements.txt` → `pip check` → `python -m pytest -q --tb=short -rs`
- 前端（Node 24）：`npm --prefix frontend ci` → `npm --prefix frontend test` → `npm --prefix frontend run build`

本机复跑命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q --tb=short -rs
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

真实 MySQL 8.4 契约测试需在专用空库 `cases_test_*` 上配置 `CASES_TEST_MYSQL_DSN` 后执行（见 [docs/usage.md](docs/usage.md#263-可选-mysql-84)）。

## 架构与模块速览

| 模块 | 职责 |
| --- | --- |
| `main.py`、`start_demo.py` | FastAPI 路由、DeepSeek 调用、网页托管与本机单入口启动 |
| `frontend/` | Vue 3 + Vite 调试工作台与前端单元测试（`node --test`） |
| `case_store.py`、`case_history.py`、`init_db.py`、`migrate_cases_to_mysql.py` | SQLite / MySQL 双后端记录、笔记、架构校验与单向迁移 |
| `error_hints.py`、`evidence.py`、`ranking.py`、`retrieval.py`、`context_budget.py` | 422 线索提取、统一证据、BM25 + RRF 融合、输入预算控制 |
| `contracts.py`、`order_example.py`、`order_demo.py` | OpenAPI 3.x 局部静态检查与进程内订单复测接口 |
| `repair.py`、`repair_copy.py`、`repair_preview.py`、`preview_*.py` | 字段修复建议、确认校验、副本生成与两轮本地预演 |
| `tool_calling.py`、`multi_tools.py`、`tool_protocol.py` | 受限只读工具调用与协议校验回退 |
| `workflow_api.py`、`workflow_engine.py`、`workflow_store.py`、`workflow_protocol.py` | 可恢复 LangGraph 工作流与独立 `workflows.sqlite3` |
| `fastapi_assistant/`、`plugin_inbox.py` | 可选本机校验异常采集插件与临时收件箱 |
| `Dockerfile`、`compose.yaml`、`check_deployment.py` | 多阶段构建、`WITH_MYSQL=0/1` 开关、可选 `mysql` profile 与容器验收 |

## 文档索引

- **操作与接口手册**：[docs/usage.md](docs/usage.md)（V2.4/V2.5 分步玩法、Docker、手动安装与建库、MySQL 8.4 迁移、API 示例、错误码与历史评测）
- **本机插件与高级排查**：[docs/plugin.md](docs/plugin.md)（配对、只读工具、多工具、两轮预演与工作流）
- **两分钟演示与静态对照**：[docs/lab-demo.md](docs/lab-demo.md) · [docs/contract-check-final.json](docs/contract-check-final.json)
- **排障纪律草案（V3 衔接）**：[docs/troubleshooting-discipline.md](docs/troubleshooting-discipline.md)（不绑工具名的通用排障准则）
- **评测与实测报告**：[V2.5.7 实测汇总](docs/v257-live-smoke-report.md) · [V2.5.7 离线对照](docs/v257-offline-report.md) · [V2.1 混合检索](docs/422-v21.md) · [V2.0 基线](docs/422-v2.md) · [第一版评测](docs/422-evaluation.md) · [报错案例集](docs/cases.md)

## 技术栈与许可证

Vue 3、Vite、Python 3.13、FastAPI、Pydantic、LangGraph、SQLite、可选 MySQL 8.4（PyMySQL）、Chroma、Sentence Transformers（`multilingual-e5-small`）、OpenAI 兼容 SDK（DeepSeek）、pytest、Docker Compose 与 GitHub Actions。

源代码按 [MIT License](LICENSE) 发布。
