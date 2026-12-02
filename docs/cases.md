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
