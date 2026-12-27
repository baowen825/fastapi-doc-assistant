# `fastapi-422` MCP 工具契约速查

对应只读 stdio MCP 服务：`fastapi-422`（版本 `3.1`）。四项工具均声明 `readOnlyHint: true`、`openWorldHint: false`、`destructiveHint: false`、`idempotentHint: true`。不写盘、不联网、不读取历史笔记、不调用模型、不执行请求，因此 `verified` 恒为 `[]`。

## 1. 四个工具总览

| 工具名 | 核心入参（仅收声明字段） | 主要回包字段 | 用途边界 |
|---|---|---|---|
| `diagnose_validation_error` | `detail`（1–20 条 `{loc, type}`） | `facts`（含 `index`/`loc`/`hidden`/`code`）、`inferences`（规则摘要） | 事实与规则推断分离；不读文件 |
| `search_validation_evidence` | 二选一：`{question}` 或 `{location, error_type}` | `route`、`chunks_state`、`inferences`（最多 3 条 `ref`/`kind`/`code`/`summary`）、`skipped` | 纯规则不读文件；文档仅对 `data/chunks.json` 做 BM25，禁向量库 |
| `check_openapi_sample` | `contract`（`document`/`method`/`path`）、`request`（`query`/`body`/`headers`） | `static_status`、`issues`、`coercion`、`notice`、`skipped` | 仅内联 OpenAPI 3.x 与本地 `#/components/`；不抓 URL |
| `suggest_field_repairs` | `detail`（1–20 条），可选 `query`、`body`、`contract` | `suggestions`（`state`/`action`/`limits`）、`candidates`（`index`/`kind`）、`skipped` | 仅列候选来源，不返回原值或候选值；不生成/执行请求 |

## 2. 枚举与状态语义

- **位置区域（Area）**：`path`、`query`、`body`、`header`（`header` 的 `loc` 必须恰好为 `["header", "<name>"]`）。
- **HTTP 方法（Method）**：`GET`、`POST`、`PUT`、`PATCH`、`DELETE`、`HEAD`、`OPTIONS`。
- **通用状态（`status`）**：`ok`、`partial`、`degraded`、`empty`、`unavailable`、`clarify`。
- **静态校验状态（`static_status`）**：`invalid`、`partial`、`passed`。
- **文档库状态（`chunks_state`）**：`ok`（可读或无需查库）、`missing`（缺少 `data/chunks.json`）、`error`（不可读/损坏/越界）。
- **检索路由（`route`）**：`rules`、`mixed`、`hybrid`、`clarify`。
- **修复建议动作（`action`）**：`ask_user`、`confirm_candidate`、`check_request`。
- **建议字段状态（`state`）**：`found`、`hidden`、`unknown`、`compound`、`absent`。
- **候选来源类型（`candidates[].kind`）**：`same_name_query`、`stringify_number`。
- **内置规则代码（12 条）**：`bool_parsing`、`extra_forbidden`、`float_parsing`、`greater_than_equal`、`int_parsing`、`int_type`、`less_than_equal`、`list_type`、`literal_error`、`missing`、`string_too_short`、`string_type`。
- **官方文档白名单**：仅返回已登记的 `22` 个官方小节对应的固定中文短摘要（`body` 11 个、`query-params` 6 个、`handling-errors` 5 个），不透传索引正文、标题或元数据。

## 3. 跳过项与降级规则

- `search_validation_evidence`：
  - `question` 为模糊问法（如只问 422 怎么办）时返回 `route: "clarify"`、`status: "clarify"`。
  - 文档路径固定禁用向量，出现 `skipped: ["vectors"]` 与 `status: "degraded"`；缺库/坏库时若有规则仍保留并标 `degraded`，纯文档查库返 `unavailable`。
  - 可读但无匹配证据返 `status: "empty"`。
  - `location: "header"` 只走通用规则，不检索 `body`/`query` 文档。
- `check_openapi_sample`：
  - `skipped` 规范化为 `pattern`、`format`、`unsupported_rule`、`sensitive_header`（不回显未知关键词或自定义参数名）。
  - 必填敏感请求头未传时转为 `skipped: ["sensitive_header"]`、`static_status: "partial"`；实传敏感头名或头值含 `Bearer`/`Basic` 认证特征时直接拒收 `unsafe_input`。
  - 省略 `query` 与 `{}`、缺少 `body` 与显式 `null` 含义不同。
- `suggest_field_repairs`：
  - `header` 项不送入修复逻辑，标 `skipped: ["header_repair"]`，但保留原 1 起始序号并恢复合并。

## 4. 强转差异判定范围

仅在字段未隐藏、规则为 `type` 且值满足保守判定时输出 `coercion: [{index, loc, code: "possible", retest_required: true}]`，并附固定提示：

> 严格 JSON 检查与运行期隐式强转可能存在差异，以复测为准

- 目标 `boolean`：字符串（忽略大小写）为 `true/false/1/0/yes/no/y/n/t/f/on/off`，或整数 `0`/`1`。
- 目标 `integer`：布尔值、有限整值浮点数（如 `2.0`），或匹配 `^[+-]?[0-9]+(?:\.0+)?$` 的字符串（如 `"5"`）。
- 目标 `number`：布尔值，或可解析为有限数的字符串。

## 5. 隐私保护、限额与错误码

- **脱敏位置**：非敏感段仅允许 `[\w+-]{1,64}`；命中敏感键名、异常字符或值已隐藏时，整项改为 `loc: [area, "[hidden]"]`、`hidden: true`、`limits: {}`，且不报 `coercion`。
- **大小与深度**：SDK 解析后按紧凑 UTF-8 JSON 计算，总参数 `≤ 2 MiB`、深度 `≤ 32`；样本 `≤ 256 KiB`、深度 `≤ 12`；单键 `≤ 64` 字符；样本字符串 `≤ 4000` 字符；`detail` 为 1–20 条、`loc` 最多 16 段；`data/chunks.json` 最多读取 `2 MiB`。该限额不限制 SDK 解析前的原始传输行。
- **正常 vs 拒收**：追问、静态违规、缺库降级与跳过项均返回 `isError: false`。
- **工具拒收（`isError: true`，仅返固定 `{"code": ...}`）**：`invalid_input`、`too_large`、`unsafe_input`、`unsupported_ref`、`limit`、`internal`。
- **未知工具**：协议层返回 `-32602`（`unknown_tool`）。
