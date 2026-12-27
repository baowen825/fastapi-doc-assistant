# V3.2 排障 Skill 使用与校验说明

仓库在 [skills/fastapi-422-troubleshooter/](../skills/fastapi-422-troubleshooter/) 提供一个可独立复制安装的 Skill，把 [排障纪律](troubleshooting-discipline.md) 与 [V3.1 本地只读 MCP 工具](mcp.md) 串成固定流程。

## 目录结构

```text
skills/fastapi-422-troubleshooter/
├── SKILL.md                    # 触发说明、双模运行、五步闭环、输出模板与红线
├── references/
│   ├── discipline.md           # 随包自包含的 7 条纪律与五类证据标签速查
│   └── tool-contracts.md       # 4 个 MCP 工具契约、状态、强转表、限额与错误码
└── evals/
    ├── evals.json              # 8 个代表性行为用例（含无 MCP 兜底、注入与强转场景）
    └── trigger_evals.json      # 20 条正例 + 近邻反例触发测试集（离线备存）
```

复制出仓库单独安装时，`SKILL.md` 与 `references/` 之间全部使用随包相对路径，不会断链。

## 安装方式

将 `skills/fastapi-422-troubleshooter` 整个文件夹复制到宿主工具的技能目录（按你的客户端文档替换 `<目标技能目录>`，并建议搭配 [docs/mcp.md](mcp.md) 挂载只读 MCP 服务 `fastapi-422`）：

```powershell
Copy-Item -Recurse -Force `
  "<项目目录>\skills\fastapi-422-troubleshooter" `
  "<目标技能目录>\fastapi-422-troubleshooter"
```

- **已连接 `fastapi-422` MCP**：按 `diagnose_validation_error` → `search_validation_evidence` → `check_openapi_sample` → `suggest_field_repairs` 顺序只读调用。
- **未连接 MCP**：自动退回引导模式，明确说明未连接本地 MCP 与 `verified: []`，仍按五步闭环和五类证据标签分析。

## 离线一致性校验

[test_skill.py](../test_skill.py) 只使用标准库和项目核心模块（无需联网、无需密钥、无需 `data/chunks.json`），自动校验 frontmatter、行数上限、随包链接完整性、22 个官方小节计数、4 个工具名、6 个错误码、状态枚举、12 条规则代码、强转提示语、评测 JSON 格式，以及无本机路径/密钥泄露。

```powershell
python -m pytest -q --tb=short -rs test_skill.py
```

如需在本地临时目录验证 `.skill` 压缩包构建（不会把二进制包提交进仓库），可使用官方 `skill-creator` 的 `package_skill.py` 并指定隔离输出目录；打包时会自动排除 `evals/`。

## 费用与手验边界

- 本轮仅提供 Skill 本体、离线一致性测试与评测用例集，**0 费用、不联网自动运行付费模型评测**。
- `evals/evals.json` 与 `evals/trigger_evals.json` 可在你后续显式授权时，配合 `skill-creator` 做端到端对比或触发率优化。
- 实际排障时仍须**先脱敏再交给客户端**，静态校验通过不代表运行期业务调用成功，**`verified` 恒为空**，只有人工复测通过才算已验证。
