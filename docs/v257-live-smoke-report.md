# V2.5.7 实测与验收汇总报告

本报告汇总 V2.5.7 在 `master` 完整环境下的热索引离线对照、Docker 隔离重建验收、以及经批准的 **22 次** 真实 DeepSeek API 冒烟与复测结果。报告仅含脱敏元数据与统计，不包含业务数据、密钥、路径原值或金丝雀原文。

- 离线评测基线：`ecf4f9e`（Phase 1 落盘提交 `0483d7e`）
- 协议提示加固与细分码提交：`67ef81d`
- 冻结输入 LF SHA-256：
  - `docs/v257-cases.json`：`cd66ce8aafa018a14fd587a958a1a7103783f3370e01afb2e37181b21b4a263c`
  - `docs/v257-rubric.json`：`8ebb183e1c6cdae2039b76613ce6d723c91c19ecc3d8fab32ce6da107692bfc5`
- 定位声明：12 题为预注册内部留出，非独立盲测；其中 `05`/`10`/`11` 存在结构性部分重叠（详见 [v257-offline-report.md](v257-offline-report.md)）。

## 1. 主线热索引离线对照（`master` 环境）

与 `encantado` 无索引环境（`docs/v257-offline-report.md`）不同，`master` 具备 `data/chunks.json` 与 Chroma 向量索引，本次另行运行热索引离线评测（`HF_HUB_OFFLINE=1`）：

| 检查项 | 结果 |
| --- | --- |
| 旧 30 题回归 | Top3 覆盖 **25/26**，全部返回项 **26/26**，追问 **4/4**，降级 **0 题**，未通过 **0 项** |
| 文档 20 题混合检索 Top3 | **18/20**（`chunks.json` 与 Chroma 均已运行） |
| Node 三路投影卡片 | **34 张**（导入 11 / 插件 11 / 问答 12；`02` 返回 200，无 503） |
| 金丝雀泄露扫描 | **0 命中**（cards 34、db 4、direct 13、events 54、logs 176、node_stderr 1、node_stdout 1、outbound 60、wal 4） |
| 后端全量 `pytest` | Phase 1（`0483d7e`）**494 passed**；加固后（`67ef81d`）**508 passed in 32.62s** |

## 2. Docker 隔离重建验收（`ecf4f9e`）

使用独立 Compose 项目 `fastapi-doc-v25check-1227` 与空数据卷重建验证，旧卷未动，验证完毕已 `down --remove-orphans` 清理临时容器与网络。

- 环境与依赖：Docker Desktop `29.10.1`，`python:3.13-slim-bookworm` + `node:24-bookworm-slim`；前端构建 **50 模块**；Linux 容器内 `pip check` 零冲突（`langgraph` + `torch` + `chromadb` + `sentence-transformers`）。
- `check_deployment.py --skip-index`：健康检查、首页、2 个静态资源、订单复测（422→422→200，错误数 4→1→0）、OpenAPI（size 101/100）及修复副本（422→200）全部通过。
- 运行权限与接口隔离：`uid=10001 gid=10001`，`/app/data/workflows` 权限 `0o700`；未配 `WORKFLOW_ORIGIN` 时 `POST /ask/repair/workflows/` 返回 **403**；`/ask/repair/tools` 本地 200；`/ask/repair/preview` 本地 200 且拒收 `confirm_cloud=true`（422）；`/ask/rag` 离线 `local_only` 200（`route=mixed`）。
- 真 LangGraph 持久化闭环（`WORKFLOW_ORIGIN=http://127.0.0.1:8000`）：暂停 `awaiting_confirmation (v2)` → 恢复 `completed (v4)` 返回 `copy_result` → 重复恢复仅返回回执（无 `copy_result`）；`workflows.sqlite3` 归属 `10001:10001`（57,344 字节），二进制扫描无 `/orders/123` 泄露。
- 边界说明：本次使用空卷 `--skip-index`；离线缓存 BM25 + 向量检索已在 2026-12-20 独立容器验证通过。

## 3. 真实 DeepSeek API 预算总账

经审批累计上限 **22 次**（0 重试、无业务数据），实际消耗 **22 / 22**：

| 阶段 | 代码版本 | 请求数 | 输入 Tokens | 输出 Tokens | 小计 Tokens | 金丝雀命中 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1. `auto` 裸 JSON 探针 | `ecf4f9e` | 1 | 362 | 15 | 377 | 0 |
| 2. 冒烟 `01` / `05` / `11`（D/F/A） | `ecf4f9e` | 13 | 5,164 | 1,184 | 6,348 | 0 |
| 3. 首轮诊断（`11`、`01`） | `ecf4f9e` | 2 | 1,297 | 112 | 1,409 | 0 |
| 4. 复测 `01` / `11`（仅 A 组） | `67ef81d` | 6 | 3,778 | 191 | 3,969 | 0 |
| **合计** | — | **22** | **10,601** | **1,502** | **12,103** | **0** |

## 4. 冒烟结果与问题定位

### 4.1 探针（第 1 次）

`eval_v257.py --live --max-requests 1` 返回合法裸 JSON `{"route":"clarify","error_index":1,"need":"detail"}`，确认 DeepSeek `tool_choice="auto"` 场景下支持受控 JSON 输出。

### 4.2 初始冒烟（第 2–14 次，基线 `ecf4f9e`）

| 题号 | 组别 | 终态 / 原因 | 请求 / 工具 | Tokens（入/出） | 耗时 ms | 关键观察 |
| --- | --- | --- | --- | ---: | ---: | --- |
| `01` | D | `length`（截断） | 1 / 0 | 53 / 256 | 1,586 | 达 256 输出上限被截断 |
| `01` | F | `completed`（`C1`） | 2 / 1 | 763 / 94 | 1,422 | **幻觉**：将第 2 项（`unknown`）误称为“未知字段，建议删除或改名” |
| `01` | A | `fallback`（`protocol`） | 1 / 0 | 645 / 71 | 590 | 首轮被协议门禁拒收，0 执行 0 重试 |
| `05` | F | `completed`（`C1`） | 2 / 1 | 775 / 77 | 1,083 | 正确提示类型不符并有格式转换候选 |
| `05` | A | `completed`（`explain`，`C1`） | 2 / 1 | 1,379 / 50 | 1,006 | 首轮查 `C1` 后合法早停，零幻觉 |
| `05` | D | `length`（截断） | 1 / 0 | 55 / 256 | 1,357 | 达 256 输出上限被截断 |
| `11` | A | `fallback`（`protocol`） | 1 / 0 | 652 / 71 | 502 | 首轮被协议门禁拒收，0 执行 0 重试 |
| `11` | D | `stop` | 1 / 0 | 57 / 212 | 1,173 | 仅凭匿名码解释两项错误，未推断业务值 |
| `11` | F | `completed`（`C1`） | 2 / 1 | 785 / 97 | 1,129 | 正确指出路径需 40–49 整数且同名查询不能替代 |

保留 `F` 组在 `01` 的幻觉和 `D` 组的 `length` 截断作为真实基线记录，未修改 `F`/`D` 实现掩盖现象。

### 4.3 首轮诊断（第 15–16 次）

不改生产代码直接检查首轮原始结构：
- `11` 返回 **2 个合法并行调用**（`read_field_constraints(1)` + `search_validation_evidence(2)`，`completion=72`），直接证实 `len(calls) != 1` 触发 `fallback/protocol`。
- `01` 本次返回 **1 个合法调用**（`read_field_constraints(1)`，`completion=40`），证实 `tool_choice="auto"` 下模型会在单调用与并行 2 调用之间随机切换（`40×2≈71`，与冒烟阶段两次 `71` 一致）。

## 5. 最小修复与 A 组复测（`67ef81d`）

因 DeepSeek 官方 Chat Completions 文档未列出 `parallel_tool_calls`，本次不盲目添加可能触发 HTTP 400 的参数，仅在 3 个文件做最小修改（`multi_tools.py`、`tool_protocol.py`、`test_multi_tools.py`，`+97/-31`）：
1. 强化 `SYSTEM` 提示词：明确每次 `tool_calls` 必须恰好 1 个调用、禁止并行申请、收到结果后再决定下一步、第 0 步不得输出 `explain`，并移除易误导照抄的 `"need":"contract"` 字面示例。
2. 保留 `tool.reason="protocol"` 兼容旧口径，新增 9 种白名单脱敏 `tool.detail_code`（`protocol_finish` / `protocol_batch` / `protocol_id` / `protocol_args` / `protocol_scope` / `protocol_terminal` / `protocol_need` / `protocol_ref` / `protocol_shape`）。
3. 补齐 14 项单元测试，`master\.venv` 全量 **508 passed**。

### 复测结果（第 17–22 次，仅 `01` / `11` 的 A 组）

| 题号 | 终态 / 路线 | `detail_code` | 请求 / 工具 | 实际步骤（均 `paired=true, status=ok`） | Tokens（入/出） | 耗时 ms |
| --- | --- | --- | --- | --- | ---: | ---: |
| `01` | `completed` / `explain` | `null` | 3 / 2 | `C1` → `C2` | 1,870 / 92 | 1,579 |
| `11` | `completed` / `explain` | `null` | 3 / 2 | `C1` → `S1` | 1,908 / 99 | 1,465 |

本机中文模板最终渲染摘要：
- **`01`**：准确输出第 1 项请求体 `{"type":"string"}`、第 2 项请求体 `{"type":"integer","exclusiveMinimum":0.0}`，提示自行核对实际值，**完全消除 `F` 组在 `01` 上的幻觉**；不足是未顺带调用可选的 `S1`（必填规则文档）。
- **`11`**：准确输出第 1 项路径约束 `{"type":"integer","maximum":49,"minimum":40}`（说明同名查询参数不能代替路径值）并引用 `[2.1]` 整数解析规则；不足是 2 步上限用完，未再核对第 2 项。

## 6. 诚实结论与后续建议

- **已证明**：双工具受控协议在真实 DeepSeek 上能够完整跑通；本机中文模板渲染与脱敏门禁有效避免了 `F` 组自由短答幻觉（`01` 题）；强化单调用提示后，`01`、`11` 均从并行拒收转为合法串行完成，累计 22 次调用金丝雀泄露 **0**。
- **未证明 / 局限**：样本量小（3 道冒烟题、1 轮复测），不能宣称统计胜率，也不能保证模型未来永不再发并行调用（若再发生，`detail_code="protocol_batch"` 会直接定位）；其余 5 道计划题目未在本次 22 次额度内实测。
- **后续方向**：若后续扩大线上验证，可再评估是否支持受控双调用串行批处理，或单独实测供应商 API 兼容参数；V2.5.4 的 `/ask/repair/preview` 线上 `selector` 开关（`repair_preview.py:146` + `repairPreview.js:74`）仍待后续版本接回。
