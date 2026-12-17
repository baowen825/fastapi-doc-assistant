# FastAPI 技术文档与故障排查助手

面向 FastAPI 初学者的排障辅助项目，第一阶段聚焦 422 请求校验报错。通过真实开发练习补齐 Python 后端、数据存储、模型 API、异常处理和测试基础。

## V2 检索优化

网页已使用多错误检索。后端按位置和错误类型分组，用 11 条 [Pydantic 校验规则摘要](https://docs.pydantic.dev/latest/errors/validation_errors/) 匹配错误码，结合原有 FastAPI 向量库，去重后最多提供 3 个来源。已有本地索引可以复用。旧 Docker 镜像需要重新执行 `docker compose build app` 和 `docker compose up -d --wait app` 才能使用新代码。

2026-12-17 统一提示复测 10 题，直接问模型、旧检索和新检索都正确定位 8/8，信息不足时均正确追问 2/2。两组检索回答引用的章节覆盖全部所需规则的题数由 5/8 增至 8/8。扩充到 30 题的本地检索对照中，单用多错误码词表和 V2 均覆盖 24/26 道可判题。当前证据支持规则覆盖改善，尚未证明回答定位优于直接提问。

[对照报告、失败案例和复现步骤](docs/422-v2.md) · [真实模型原答](docs/422-v2-live.json) · [离线逐题结果](docs/422-v2-retrieval.json)

## 第一版已完成

- **网页版排障。** 在 Vue 页面粘贴 FastAPI 的 422 响应体，或点击「填入示例」，即可查看字段诊断、修复建议和官方文档链接。页面显示排查中的状态和请求失败提示。
- **带出处的 RAG。** 将三篇 FastAPI 官方文档切成 22 个片段，用 `multilingual-e5-small` 生成 384 维向量并存入 Chroma。后端从错误 JSON 提取 `loc` 和 `type`，可用它们改写检索词，再把检索到的片段交给 DeepSeek 生成回答。
- **后端接口和存储。** `POST /ask` 提供直接问模型的对照，`POST /ask/rag` 提供检索问答。通过 `POST /cases` 和 `GET /cases/{case_id}` 可以写入和查询 SQLite 排障记录。模型连接失败、超时和文档索引缺失各有对应的接口提示。
- **本地 Docker 交付。** 镜像构建 Vue 网页，FastAPI 在同一个地址提供网页和 API。已在 Docker Desktop 的 Linux 容器中建库，并实测一条 422 报错取得字段诊断、DeepSeek 回答和三个官方文档链接。

当前交付形式是本地 Docker 演示。公网部署、网页端确认保存排障卡和 Agent Skill 是后续扩展。

## 技术栈

Vue 3、Vite、Python 3.13、FastAPI、Pydantic、SQLite、Chroma、Sentence Transformers（multilingual-e5-small）、OpenAI 兼容 SDK（调用 DeepSeek）、pytest 和 Docker Compose。

## 使用 Docker 启动网页版

先启动 Docker Desktop 或 Docker Engine，在项目根目录打开终端。首次运行前，在根目录创建 `.env` 并配置 [DeepSeek 密钥](#2-配置-deepseek-密钥)。

**首次启动时**，依次构建镜像、初始化检索索引、启动服务。建库会下载官方文档及公开的 E5 模型，并将结果保存到数据卷。

```powershell
docker compose build app
docker compose run --rm -T app sh -c "python /app/read_sources.py && python /app/split_document.py && python /app/build_index.py"
docker compose up -d --wait app
```

启动后打开 [网页版排障助手](http://127.0.0.1:8000/)，点击「填入示例」，再点「开始排查」。预期结果包含请求体字段 `body.error` 缺失的诊断、修复建议和官方文档出处。[接口测试页](http://127.0.0.1:8000/docs) 可以单独试用 API。

**再次启动时**，已有镜像和数据卷只需运行 `docker compose up -d --wait app`。可以访问 [健康检查](http://127.0.0.1:8000/health) 确认是否返回 `{"status":"ok"}`。如本机开发用的 Uvicorn 占用了 8000 端口，可以先到对应的终端按 `Ctrl+C` 停止它。

运行 `docker compose down` 停止容器。文档索引、模型缓存和 SQLite 记录保存在 Docker 的 `app-data` 数据卷中，重新启动可继续使用。Compose 当前把端口绑定在 `127.0.0.1`，用于本机演示。

## 手动运行后端（Windows / PowerShell）

以下命令在项目根目录执行。克隆后先进入 `fastapi-doc-assistant` 文件夹；继续已有项目时，直接使用现有目录。

### 1. 首次准备环境

确认使用 Python 3.13，创建虚拟环境并安装已记录的依赖：

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

已有 `.venv` 时可直接使用，无需每次重建。

使用文档检索时，继续安装下面的 CPU 版依赖。版本已在 Windows / Python 3.13 上验证。

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.15.0+cpu"
.\.venv\Scripts\python.exe -m pip install -c requirements.txt "sentence-transformers==6.3.0" "chromadb==1.5.9"
```

### 2. 配置 DeepSeek 密钥

在项目根目录手动创建 `.env`，填入自己账户的密钥：

```dotenv
DEEPSEEK_API_KEY=replace_with_your_key
```

示例文字需要替换成真实密钥。后端通过 `load_dotenv()` 读取该文件，再使用 `os.getenv("DEEPSEEK_API_KEY")` 获取密钥。不要把密钥放进前端或提交到 Git；当前 `.gitignore` 已忽略 `.env`。

当前代码的模型地址为 `https://api.deepseek.com`，模型名称为 `deepseek-flash`。实际调用需要有效密钥、网络和相应账户额度。

### 3. 初始化数据库

首次运行或还没有 `cases` 表时执行：

```powershell
.\.venv\Scripts\python.exe init_db.py
```

该脚本使用 `CREATE TABLE IF NOT EXISTS`，重复执行不会清空已有表。排障记录保存到项目根目录的 `cases.db`。

### 4. 构建本地文档索引

初次使用 RAG 或更新资料后，在项目根目录执行：

```powershell
.\.venv\Scripts\python.exe read_sources.py
.\.venv\Scripts\python.exe split_document.py
.\.venv\Scripts\python.exe build_index.py
```

这三步分别下载官方 Markdown、按小节切分、计算向量并保存到本地 `data/chroma/`。第一次建库需要下载公开模型 `intfloat/multilingual-e5-small`。当前资料应写入 22 个片段，后续启动后端可以直接读取已有索引。

### 5. 启动后端

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

保持这个终端运行，在浏览器打开 [接口测试页](http://127.0.0.1:8000/docs)。服务终端按 `Ctrl+C` 可以停止；执行 Git 命令时可另开终端。`--reload` 用于本机开发。

`127.0.0.1` 指当前电脑；目前没有可对外访问的部署演示。

## 接口示例

在 `/docs` 展开对应接口，点 `Try it out`，填写请求正文后点 `Execute`。

### 提问：POST /ask

```json
{"question": "请用一句话解释 HTTP。"}
```

成功时返回 `{"answer": "模型回答文字"}`；回答内容随生成变化。

### 带出处排障：POST /ask/rag

```json
{
  "question": "{\"detail\":[{\"type\":\"missing\",\"loc\":[\"body\",\"error\"],\"msg\":\"Field required\"}]}",
  "use_error_hints": true
}
```

`question` 放问题或错误响应全文。`true` 使用多组错误位置和类型参与检索，`false` 用原文检索。返回的 `answer` 是模型解释，`sources` 是检索到的候选章节，按 `number` 对照回答中的 `[1]`、`[2]` 等编号。对包含结构化 `loc` 和 `type` 的报错，`diagnostics` 给出后端提取的完整字段位置与错误摘要。输入信息不全时，模型会尝试提示用户补充 `detail`。两种问答接口在模型提供结束原因时会返回 `finish_reason`，值为 `length` 时回答末尾附截断提示。

### 保存排障记录：POST /cases

```json
{"title": "漏填报错内容", "error": "POST /cases 返回 422"}
```

成功时返回 `id`、`title`、`error`。记下实际编号，再用 `GET /cases/{case_id}` 查询。

### 错误响应

| 情况 | HTTP 状态码 | 提示 |
| --- | --- | --- |
| 缺少必填字段或字段类型不符 | 422 | `detail` 中包含错误位置与类型 |
| 排障记录不存在 | 404 | 排障记录不存在 |
| 调用模型连接失败 | 502 | 暂时无法连接模型服务，请稍后重试 |
| 找不到 RAG 文档索引 | 503 | 提示先运行建库脚本 |
| 调用模型超时 | 504 | 模型响应超时，请稍后重试 |

502、504 是本项目后端根据 SDK 异常返回的状态码，不代表 DeepSeek 一定返回了同样的状态码。当前设置超时为 30 秒、SDK 自动重试次数为 0；密钥错误、账户余额等其他异常尚未单独处理。

## 自动化测试与复现记录

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

V2 测试覆盖新增的多错误检索、回答截断和评测数据检查，以及基础接口、输入校验、模型异常、来源返回和错误线索改写。自动化测试用模拟模型验证接口行为，可在没有模型密钥时运行。[报错复现案例](docs/cases.md)

## 第一版真实模型对照评测

2026-12-09，用同一批 10 道 422 案例对比三种方式，均使用真实 `deepseek-flash`。其中 8 道题有明确的出错位置，另 2 道信息不足。平均耗时仅统计各组的 8 次自动化请求，合计 24 次请求均返回 HTTP 200。

| 方式 | 定位正确 | 信息不足时处理合适 | 自动化请求平均耗时 |
| --- | ---: | ---: | ---: |
| 直接问 DeepSeek | 8/8 | 1/2 | 3.57 秒 |
| 用原始报错检索的 RAG | 7/8 | 2/2 | 3.42 秒 |
| 用错误线索改写检索词的 RAG | 7/8 | 2/2 | 3.75 秒 |

请求体缺 `error` 的案例中，加入错误线索后，解释必填字段的官方小节从前三之外升到第 2 名。首轮总体定位成绩见上表。修复完整路径提取后，用同一条 `body.customer.email` 缺失的报错分别复测两种 RAG，两次都正确定位到嵌套字段，并解释了局部 `input: {}` 的范围。修复后的复测覆盖这一道错例。

[完整评测报告](docs/422-evaluation.md) · [原始请求、回答与复测数据](docs/422-evaluation-results.json)

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `main.py` | FastAPI 路由、输入校验、SQLite 存取、DeepSeek 调用和网页托管 |
| `frontend/` | Vue 排障页面与 Vite 开发配置 |
| `Dockerfile`、`compose.yaml` | 构建镜像、启动服务和挂载持久化数据卷 |
| `test_main.py` | 关键接口行为的自动化测试 |
| `init_db.py` | 创建排障记录表 |
| `ask_deepseek.py` | 终端交互式调用模型的练习脚本 |
| `requirements.txt` | 已记录的 Python 依赖版本 |
| `read_sources.py`、`split_document.py` | 获取官方文档、切出带出处的小节 |
| `build_index.py`、`search_docs.py` | 建立本地向量索引、在终端查询片段 |
| `error_hints.py` | 从 FastAPI 错误响应提取检索线索 |
| `docs/cases.md` | 真实练习案例与失败处理记录 |

`.venv/`、缓存、`.env`、本机 `cases.db` 和生成的 `data/chroma/` 已被 Git 忽略。`check_key.py`、`insert_case.py`、`read_case.py` 是可选的本机练习脚本。
