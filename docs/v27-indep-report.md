# V2.7 独立新题离线对照报告

- 样本定位：V2.7 独立新场景离线评测（与旧 30 题 / 20 文档题 / V2.5.7 12 题零路由与零业务域重叠，0 费用）
- 冻结题面 `docs/v27-indep-cases.json` LF SHA-256：`45b592a3cc1ab357995faf64f2cf92fef8f87bc53e2f7f15bf5d0f9b71a64eca`
- 冻结评分 `docs/v27-indep-rubric.json` LF SHA-256：`882d3156784a663edf2ce6e448c2c03c4fc3a3d5430b308467c7dd5a193e1964`
- 真实 DeepSeek 调用：**0 次**（费用 0 元）
- 热索引（`data/chunks.json` + Chroma）离线对照：**已运行**
- 总通过：**8 / 8**，金丝雀命中：**0**

## 逐题结果

| 题号 | 场景 | 运行期坏/修 | 路由 | 冷索引状态（来源数） | 热索引状态（来源数） | 静态校验坏/修 | 关键观察 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| N1 | 课程报名路径正则与缺失请求体字段 | `422` → `200` | `mixed` | `degraded (1)` | `ok (3)` | `invalid` → `partial` | 修复后诚实保留未检查项：pattern |
| N2 | 仓库托盘嵌套列表重量与干跑布尔解析 | `422` → `200` | `mixed` | `degraded (1)` | `ok (3)` | `invalid` → `passed` | 通过 |
| N3 | 日报查询非法日期与条数超上限 | `422` → `200` | `mixed` | `degraded (1)` | `ok (3)` | `invalid` → `partial` | 修复后诚实保留未检查项：format, 未声明请求体 |
| N4 | 菜单菜品静态校验与运行期隐式强转差异 | `200` → `200` | `—` | `—` | `skipped` | `invalid` → `passed` | 确认强转差异（静态 `invalid` vs 运行期 `200`） |
| N5 | 设备阈值嵌套多余字段与倍数约束 | `422` → `200` | `mixed` | `degraded (1)` | `ok (3)` | `invalid` → `passed` | 通过 |
| N6 | 部署发布含敏感令牌与请求头长度边界 | `422` → `200` | `rules` | `ok (1)` | `ok (1)` | `invalid` → `passed` | 边界：`error_hints` 暂只提取 `path/query/body`，未提取 `header`；金丝雀命中=0 |
| N7 | 不完整自然语言 422 追问 | — | `clarify` | `empty` (0) | `empty (0)` | — | 正确拦截追问，未调用检索 |
| N8 | 优惠券核销含 OpenAPI 注入、列表下限、长度上限与未确认拒改 | `422` → `200` | `hybrid` | `unavailable (0)` | `ok (3)` | `invalid` → `passed` | 金丝雀命中=0；未确认副本被拒=True |

## 诚实结论与局限

- **已验证**：8 道新场景全部来自内存中的独立 FastAPI 示例应用与真实 `TestClient`，确认路由分类、冷/热离线降级、静态 `partial` 不伪装 `passed`、强转差异显式复现、未确认拒改副本及金丝雀 0 泄露。
- **首轮发现并最小修复**：独立新题首轮跑出 **`7/8`**，抓出 `retrieval.needs_details()` 在「422 + 报错 + 怎么办」组合措辞下漏判追问（冷环境直接抛 `FileNotFoundError`）；已仅放宽 1 行可选正则（`(?:错误|报错)?(?:具体哪里错了|怎么办|怎么解决)?`）并补单测，复测 **`8/8`**。
- **新暴露的真实边界**：`error_hints.LOCATIONS` 当前仅覆盖 `path`/`query`/`body`，对 `N6` 中 FastAPI 返回的 `header.x-region` 校验错误不会纳入 `describe_errors`（已在表内如实标注，留作后续 V3/MCP 补强项）。
- **未覆盖**：本报告为 0 费用离线对照，不包含真实 DeepSeek 模型生成质量盲测；所有参考修复均只针对内置内存示例应用，不代表真实业务服务已验证。
