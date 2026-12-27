# 产品边界与后续路线图（Roadmap）

本文档记录项目当前定位（个人本机 422 排障辅助工具）以及后续优化方向，避免在当前阶段过度工程化。

## 版本与形态分档

| 形态 | 说明 | 依赖 / 构建开关 |
| --- | --- | --- |
| **简便版（Lite，默认）** | 订单复测、curl/422 导入、OpenAPI 静态校验、本地规则排查、修复副本、工作流、SQLite 记录 | `requirements.txt`；Docker 默认 `WITH_RAG=0`、`WITH_MYSQL=0`（不装 PyTorch/Chroma/PyMySQL） |
| **完整版（Full）** | 包含 Lite 全部能力 + 跨文档 BM25 / E5 向量混合检索（`POST /ask/rag` 文档问答） | 额外安装 CPU 版 `torch`、`sentence-transformers`、`chromadb` 并预取 E5 缓存；Docker 传 `--build-arg WITH_RAG=1` |
| **可选存储扩展（MySQL 8.4）** | 将 `cases` 与 `case_resolutions` 切到独立 MySQL 服务（与 SQLite 二选一，不可来回切换） | 额外安装 `requirements-mysql.txt`；Docker 传 `--build-arg WITH_MYSQL=1` 并启用 `--profile mysql` |

## 平台兼容

- **当前**：桌面一键启动脚本（`start_demo.cmd`、`start_plugin_demo.cmd`）面向 **Windows** 用户；底层 `start_demo.py` 与 Docker Compose 本身跨平台。
- **后续方向**：补充 Mac / Linux 一键启动脚本 `start_demo.sh`（及插件入口脚本）。

## 当前个人版边界与优化方向

以下边界均为当前个人本机版刻意保留的安全取舍：

1. **curl 导入写法限制**
   - 当前：仅解析单条常见 Bash `curl`（`-X`、`-H`、`-d`、`--data-raw` 与 JSON 请求体），不支持 PowerShell、表单、文件上传、变量、管道或多条命令。
   - 后续方向：补充 PowerShell `Invoke-RestMethod` 解析，以及表单/文件请求的友好转换提示。
2. **静态校验与运行期隐式强转差异**
   - 当前：静态 OpenAPI/JSON 检查按字面类型校验，与 FastAPI 运行期强转存在 4/30 差异（如 `active=yes`、`size=2.0`、`"5"`、`true`），以实际复测为准。
   - 后续方向：网页增加显眼提示，并评估提供「严格 JSON 模式 / 模拟 FastAPI 强转模式」可选开关。
3. **插件采集范围与离线策略**
   - 当前：仅监听 `RequestValidationError`（422）；后台队列满或工作台离线时直接丢弃不重试，避免拖慢或影响宿主服务。
   - 后续方向：增加丢包计数提示（提醒未启动工作台）或可选轻量缓冲；后续按需评估 500 未捕获异常的脱敏采集。
4. **单机配对与本地端口**
   - 当前：配对文件 `pairings-v1.json` 仅存本机当前用户目录，绑定 `127.0.0.1`（适合个人本机使用）。
   - 后续方向：如未来演进为团队共享版，再升级为带账号/令牌与 HTTPS 的独立收集端。
5. **多模型 API 兼容（OpenAI 兼容接口）**
   - 当前：代码默认固定调用 DeepSeek（`https://api.deepseek.com`、`deepseek-flash`，读取本机 `.env` 的 `DEEPSEEK_API_KEY`）；已提供 `.env.example` 模板。
   - 后续方向：增加可选环境变量（如 `LLM_BASE_URL`、`LLM_MODEL`，默认仍为 DeepSeek），支持通义千问、智谱、硅基流动、OpenAI、Ollama 本地模型等 OpenAI 兼容服务；普通问答即插即用，工具调用（`tool_calls`）需按厂商逐一实测后再宣称兼容。

## 总体推进顺序

1. **V2 后端收尾**：`Dockerfile` 拆分 `WITH_RAG=0/1` 简便版/完整版镜像、记录本路线图、核对 GitHub Actions 离线 CI（已完成首次绿勾）。
2. **V2 独立新题评测**：冻结全新场景题并运行 0 费用离线对照报告（`docs/v27-indep-report.md`）。
3. **V3.0 对外生态接入**：先实现轻量只读 `stdio MCP Server`（精简 schema、单一事实源、Inspector 自检、防 SSRF/泄密），工具名定型后基于 [troubleshooting-discipline.md](troubleshooting-discipline.md) 正式打包 Skill；按需接回 `repair_preview.py:146` 的线上 `selector` 开关。
4. **集中优化网页前端 + 正式开源发布**：简化「请求导入」操作路径、去除 `CASE 27` 等内部术语、补齐强转差异提醒；同步将 `README.md` 首页替换为简洁的 6 页使用表格与实拍截图、按需补 `start_demo.sh` 与演示视频，再打正式 Release 标签发布。
