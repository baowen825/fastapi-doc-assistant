# 422 复现案例与模型调用失败记录

整理日期：2026-12-02。案例来自本项目开发过程中学习者实际操作的记录，覆盖缺少必填字段、字段类型不符两类原因。三个案例条目不代表三种独立根因，也不是模型准确率评测成绩。

## 复现入口与环境

- Python 3.13；当前依赖记录为 FastAPI 0.162.2、Pydantic 2.14.3。
- 按 README 配置环境，在项目根目录执行 `init_db.py`，启动 Uvicorn，打开 `/docs`。
- 三条案例的错误详情均由输入校验产生，发生在对应接口函数体执行之前。
- 2026-12-02，Codex 另用 TestClient、临时 SQLite 数据库核对错误和修复请求。模型正常返回分支使用 mock；未改动已有 `cases.db`，未发出真实模型请求。

## 案例 1：提交排障记录时漏填 error

### 现象与错误输入

接口为 `POST /cases`。学习者曾在请求正文中只填写标题：

```json
{"title": "接口连不上"}
```

实际遇到 HTTP 422；错误详情中的关键信息为：

```json
{"type": "missing", "loc": ["body", "error"], "msg": "Field required"}
```

上面是 `detail` 中首项的关键字段摘要，不是完整响应。

### 原因与修复

`CaseInput` 将 `error` 声明为没有默认值的 `str` 字段，因此该字段必填。向请求正文补充字符串类型的 `error`：

```json
{"title": "接口连不上", "error": "浏览器无法连接到 8000 端口"}
```

这里修复的是“提交记录的请求不合法”。记录里的文字只是描述原故障，成功保存不代表已经修复了原先的浏览器连接问题。

### 验证

- 历史操作：学习者补全字段后实际看到 200 和返回的记录内容。
- 本次核对：使用相同字段结构的样例，错误请求返回 422 / `missing`；修复请求返回 200，包含真实临时记录编号，并成功按编号查询。
- 重做时使用当前响应里的实际 `id`，不要假定总是编号 1 或 2。

### 官方依据

- [FastAPI：请求体数据模型和必填字段](https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model)：没有默认值的字段为必填。
- [Pydantic：missing](https://docs.pydantic.dev/latest/errors/validation_errors/#missing)：输入缺少必填字段时出现此错误类型。

## 案例 2：把字符串字段 error 写成数字

### 现象与错误输入

接口为 `POST /cases`。提交下面的字段结构：

```json
{"title": "接口连不上", "error": 8000}
```

学习者实际遇到 HTTP 422，关键错误详情为：

```json
{"type": "string_type", "loc": ["body", "error"], "msg": "Input should be a valid string", "input": 8000}
```

### 原因与修复

当前 `error: str` 要求字符串。JSON 中 `8000` 是数字，`"8000"` 才是字符串；当前模型配置没有把这个数字自动转换为字符串。

用于验证类型修复的最小请求：

```json
{"title": "接口连不上", "error": "8000"}
```

真实使用时最好填写完整报错文本；单独的 `"8000"` 虽能通过类型检查，但不足以判断故障原因。

### 验证

- 历史操作：学习者将数字改成字符串后实际报告返回 200。
- 本次核对：数字输入返回 422 / `string_type`；字符串输入返回 200，且临时数据库中可查询到对应记录。

### 官方依据

- [Pydantic：string_type](https://docs.pydantic.dev/latest/errors/validation_errors/#string_type)：输入类型不符合字符串字段要求时出现此错误类型。

## 案例 3：把问答字段 question 误写成 title

### 现象与错误输入

接口为 `POST /ask`。学习者在 2026-11-25 实际提交过：

```json
{"title": "FastAPI 的 422 是什么意思？"}
```

实际返回 HTTP 422；关键错误详情为：

```json
{"type": "missing", "loc": ["body", "question"], "msg": "Field required"}
```

### 原因与修复

问答接口使用 `QuestionInput`，要求的是 `question: str`。`title` 虽然有文字内容，也不能替代字段名 `question`。当前报错明确指出缺少 `question`，不应把原因写成“禁止所有额外字段”。

修复请求：

```json
{"question": "请用一句话解释 HTTP。"}
```

### 验证

- 历史操作：学习者改回 `question` 后获得了真实 DeepSeek 回答，内容为 HTTP 的简要解释；当轮未另贴成功状态码。
- 本次核对：错误请求返回 422 / `missing`，且 SDK 未被调用；修复请求返回 200 和 `answer`。本次成功分支的回答来自 mock，不是新增的一次真实 DeepSeek 调用。
- 当前 `/ask` 尚未加入 RAG，拿到模型回答不等于回答已通过官方文档核验。

### 官方依据

- [FastAPI：请求体模型参数](https://fastapi.tiangolo.com/tutorial/body/#declare-it-as-a-parameter)：用数据模型声明请求体并进行解析和校验。
- [Pydantic：missing](https://docs.pydantic.dev/latest/errors/validation_errors/#missing)：解释缺少必填字段的错误类型。

## 模型调用失败：从未处理异常到明确提示

### 要处理的情况

有效的 `/ask` 请求通过了输入校验，但后端调用模型时发生超时或连接失败。

### 实现与验证记录

| 场景 | 异常 | 本项目返回 | 验证方式 |
| --- | --- | --- | --- |
| 模型调用超时 | `APITimeoutError` | 504，`模型响应超时，请稍后重试` | SDK 异常模拟测试 |
| 模型连接失败 | `APIConnectionError` | 502，`暂时无法连接模型服务，请稍后重试` | 先失败、后通过的 SDK 异常模拟测试 |

2026-12-02，先添加连接失败测试，实际报 `openai.APIConnectionError: Connection error.`，表明该异常没有被处理。随后在 `main.py` 导入并捕获 `APIConnectionError`，转换为约定的 HTTP 502 和中文提示。学习者再次运行全部测试，实际结果为 `4 passed in 1.01s`。

代码保留先捕获 `APITimeoutError`、后捕获 `APIConnectionError` 的顺序，因为前者属于后者的子类。该处理不能证明密钥错误、账户余额等所有模型调用失败都已覆盖。

复跑命令：

```powershell
.\.venv\Scripts\python.exe -m pytest test_main.py -q
```

测试不需要启动 Uvicorn，也不需要通过断网制造真实故障。本记录说明的是模拟条件下的错误处理行为，尚未实际验证模型服务发生网络故障时的完整外部链路。

官方依据：[OpenAI Python SDK：错误处理](https://github.com/openai/openai-python#handling-errors)。本项目使用该 SDK 的兼容接口访问 DeepSeek。

## 后续怎样用于 RAG 与评测

将案例中的错误位置 `loc`、错误类型 `type` 和问题描述作为检索线索，寻找官方文档。未来比较直接模型问答、原始报错检索和加入错误线索的检索，保留实际回答和判分依据。

当前三条记录是早期开发案例，已用于讲解和设计，适合作为开发集；后续需要另外保留未用于调参的最终检查案例。当前没有准确率提升、耗时下降或用户规模等量化效果结论。

## 2026-12-07：请求体缺字段的检索改进

复用案例 1 中与定位相关的三个错误字段，保持 Chroma 中的 22 个片段、Embedding 模型和返回的前三条结果一致。

```json
{"detail":[{"type":"missing","loc":["body","error"],"msg":"Field required"}]}
```

| 检索方式 | 真实本地索引结果 |
| --- | --- |
| 直接检索原始 JSON | 首位是 `Required query parameters`。解释请求体必填字段的 `Create your data model` 没有进入前三条。 |
| 从 `loc` 和 `type` 提取线索后检索 | `Create your data model` 排到第 2 位，返回 [官方对应小节](https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model)。 |

学习者随后在 `/docs` 用同一条 JSON 和 `use_error_hints: true` 进行了实测。真实 DeepSeek 回答指出请求体缺少 `error`，引用 `[2]` 解释必填字段，并建议补字段后重发。`sources` 中的 `[2]` 由实际检索片段生成，跳转到上述官方小节。

这次问答只给了错误详情，所以回答中的 JSON 是补字段示意。针对本项目 `/cases`，实际复测要保留原来的 `title`，在原请求正文里补上字符串 `error`。若要让一个字符串字段既能省略又接受 `null`，示例应写成 `str | None = None`。不要为了消除 422 擅自改变业务上真正必填的字段。

### 2026-12-09：同输入的三次真实回答

保留同一条原始报错 JSON，用 `/ask/rag` 在 `use_error_hints: false` 下取得真实回答，与 `true` 和直接 `/ask` 的实测一起核对。

| 模式 | 字段和位置 | 引用是否直接支持判断 |
| --- | --- | --- |
| 关闭错误线索 | 识别出请求体缺少 `error`。回答还提出核对嵌套位置，但输入的 `loc` 只列出 `body` 和 `error`。具体字段类型仍需查看接口声明。 | 引用了通用校验错误和必填查询参数，能解释报错结构并作类比。前三条未找到请求体必填字段小节。 |
| 开启错误线索 | 同样识别出请求体缺少 `error`，并解释无默认值的字段为何必填。 | 引用 [Create your data model](https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model)，直接支持请求体模型的必填字段规则。 |
| 直接问 DeepSeek（`/ask`） | 正确指出请求体漏传 `error`，给出了补字段的请求示例，也列出了尚未核实的其他可能原因。 | 返回英文解释和修复示例，没有引用来源。 |

三种方式在这条开发案例中都定位正确。开启错误线索后的主要改进是出处更直接，不能据此称定位准确率提升。三次实际耗时未记录。`/ask` 与 `/ask/rag` 的提示设置不同，尤其 RAG 要求用中文并给出引用，因此本次展示用于比较接口输出，不用于单独归因语言、写作风格或回答长度。

## 2026-12-09：查询参数 limit 不能转换成整数

复现时用最小 FastAPI 路由声明 `GET /items` 接收 `limit: int`。测试客户端发出 `/items?limit=abc`，实际返回 422；改为 `/items?limit=10`，实际返回 200 和 `{"limit":10}`。

```json
{"detail":[{"type":"int_parsing","loc":["query","limit"],"msg":"Input should be a valid integer, unable to parse string as an integer","input":"abc"}]}
```

期望回答应指出出错位置是 URL 的查询参数 `limit`，实际值 `abc` 无法转换为整数，复测时把参数改为 `?limit=10`。状态码 200 已在上述最小路由中验证。

| 模式 | 真实回答与引用 |
| --- | --- |
| 开启错误线索的 `/ask/rag` | 正确定位 `query.limit`，解释整数转换失败并建议用 `?limit=10` 复测。首条引用是 FastAPI 的 Query parameter type conversion 小节，该小节示例主要讲布尔值。第二条讲通用错误处理，二者属于间接依据。回答末尾中断，结束原因未核对。 |
| 关闭错误线索的 `/ask/rag` | 正确指出 `limit` 在 URL 查询参数中，`abc` 无法解析成整数，并建议改成 `?limit=10`。前三条章节链接及顺序与开启模式相同。回答末尾中断，结束原因未核对。 |
| 直接 `/ask` | 正确定位 URL 查询参数 `limit`，解释 `abc` 无法转换为整数，并建议使用 `?limit=10`。没有返回引用。回答提到默认值可能作为非法输入的回退，下面的本地复测可明确区分两者。 |

三种方式都能定位和给出正确的重试输入。两个 RAG 模式返回了完全相同的前三条文档，错误线索对本例的排序没有实测收益。用带默认值 `10` 的最小路由复测：省略 `limit` 返回 200 和 `{ "limit": 10 }`，显式传入 `limit=abc` 仍返回 422 / `int_parsing`。

人工核对的更直接依据是 [Pydantic 的 int_parsing 小节](https://docs.pydantic.dev/latest/errors/validation_errors/#int_parsing) 和 [FastAPI 查询参数章节的整数转换示例](https://fastapi.tiangolo.com/tutorial/query-params/#query-parameters)。Pydantic 错误文档当前未纳入三篇 FastAPI 文档构成的索引。保留原索引完成对照，随后可评估是否将该小节加入文档库。
