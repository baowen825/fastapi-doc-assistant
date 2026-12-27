# V3.1 本地只读 MCP 工具

客户端用 stdio 启动一个独立的 Python 进程。无需网页、服务端口、数据库、模型密钥或向量索引。服务只读随项目提供的代码与固定文档分块，不写盘、不执行 curl、不复测、不查询个人笔记。默认 Lite、MySQL 与 Web 镜像无需改动。

**先脱敏再交给客户端。** 宿主应用或它使用的模型可能先看到所有工具参数。只给合成或已脱敏样本，删除凭据、Cookie、真实个人信息、业务原值和文档中的私密信息。不要在客户端配置里传密钥。普通结构字段名会返回给客户端。

## 安装和连接

在项目根目录使用 Python 3.13。下面的 PowerShell 命令将可选依赖装进独立环境。安装需要包源，工具运行可断网。

```powershell
py -3.13 -m venv "$env:LOCALAPPDATA\fastapi-422-mcp"
$python = "$env:LOCALAPPDATA\fastapi-422-mcp\Scripts\python.exe"
& $python -m pip install -r requirements.txt -r requirements-mcp.txt
& $python -m pip check
& $python -m pytest -q test_mcp_tools.py test_mcp_stdio.py
```

[Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) 可在 `%APPDATA%\Claude\claude_desktop_config.json` 的 `mcpServers` 下添加这一项。按实际用户名和项目位置替换两个绝对路径，JSON 反斜杠写两次。

```json
{
  "mcpServers": {
    "fastapi-422": {
      "command": "C:\\Users\\1\\AppData\\Local\\fastapi-422-mcp\\Scripts\\python.exe",
      "args": ["-B", "-u", "-X", "utf8", "C:\\dev\\fastapi-doc-assistant\\mcp_server.py"]
    }
  }
}
```

`-B` 禁止生成字节码文件，`-u -X utf8` 启用无缓冲 UTF-8。标准输出只传 JSON-RPC。入口禁用 dotenv、模型下载及遥测，日志仅输出固定错误码。单独运行脚本后等待 stdin 是正常行为。

## 用 Inspector 手验

开发机另行运行 [官方 Inspector](https://modelcontextprotocol.io/docs/tools/inspector)，首次使用 npx 可能下载调试工具。调试界面与代理仅供手验，客户端直接启动服务器时不需要它们。

```powershell
npx @modelcontextprotocol/inspector "$python" -B -u -X utf8 "$PWD\mcp_server.py"
```

若手动填启动项，选择 STDIO，照上方配置填 Command 和逐个 Arguments。点击 Connect → Tools → List Tools，应仅有下列四项。逐项填入合成参数并执行，核对文本 JSON 与 `structuredContent` 相同。

| 工具 | 参数示例 | 应观察到的结果 |
|---|---|---|
| `diagnose_validation_error` | `{"detail":[{"loc":["header","x-region"],"type":"missing"}]}` | 事实保留位置、类型和原序号，规则说明单列为推断 |
| `search_validation_evidence` | `{"question":"我的接口返回了 422 报错，怎么办？"}` | `clarify`，先补脱敏 detail，不读索引 |
| `check_openapi_sample` | `{"contract":{"method":"GET","path":"/x","document":{"openapi":"3.1.0","paths":{"/x":{"get":{"parameters":[{"name":"active","in":"query","schema":{"type":"boolean"}}]}}}}},"request":{"query":{"active":"yes"}}}` | 静态 `invalid`，提示可能的强转差异 |
| `suggest_field_repairs` | `{"detail":[{"loc":["body","amount"],"type":"string_type"}],"body":{"amount":123}}` | 候选来源 `stringify_number`，不返回原值或候选值 |

## 输入与结论边界

- 只接受工具声明的参数。SDK 解析后，按紧凑 UTF-8 JSON 计，参数最多 2 MiB、深度 32，样本最多 256 KiB、深度 12。该限额不限制 SDK 解析前的原始传输行。detail 仅含 1–20 条 loc/type，位置以 path、query、body、header 开头。普通位置保留序号、字段和数组下标，敏感位置只显示区域和 `[hidden]`。header 只支持诊断、通用规则与静态检查，建议中提示 `header_repair`。不要传入敏感请求头，缺失的敏感必填头标为 `sensitive_header` 跳过。
- 取证也可传 `{"location":"body","error_type":"missing"}`。纯规则不读文件。文档只对项目内 `data/chunks.json` 做 BM25，最多读 2 MiB，仅返回已登记的 22 个官方小节对应的固定摘要。不会初始化 Chroma 或 E5。文档路径标 `degraded` 表示未启用向量，缺库或坏库时有规则仍保留，纯文档返回 `unavailable`。可读但没有可返回的证据为 `empty`。`chunks_state` 的 missing/error 表示缺少或不可用，ok 也包含无需查库的情况。
- 契约仅收内联 OpenAPI 3.x、局部路径和本地 `#/components/` 引用，按选定操作检查 JSON 样本，不抓取 URL。`static_status` 仅表示已支持规则的检查结果。`pattern`、`format` 等跳过项看 `skipped`，即使 invalid 也可能有未覆盖项。省略 query 与空对象、缺少 body 与显式 null 含义不同。修复建议可另带同格式 contract 和顶层 query、body。
- 参照[排障纪律](troubleshooting-discipline.md)区分事实、候选、推断、已验证、强转差异。`active=yes`、`size=2.0`、字符串 `"5"` 和布尔值 `true` 在特定目标类型下可能发生强转。严格 JSON 检查与运行期隐式强转可能存在差异，以复测为准。服务不执行请求，**已验证恒为 `verified: []`**。静态通过不代表真实业务通过。
- 正常的追问、静态违规与降级返回 `isError: false`。工具拒收只给 `isError: true` 和固定的 invalid_input、too_large、unsafe_input、unsupported_ref、limit 或 internal。未知工具使用协议错误 -32602。
