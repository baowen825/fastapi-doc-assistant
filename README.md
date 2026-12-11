# FastAPI 技术文档与故障排查助手

面向 FastAPI 初学者的排障辅助项目，第一阶段聚焦 422 请求校验报错。通过真实开发练习补齐 Python 后端、数据存储、模型 API、异常处理和测试基础。

## 当前进度

核心后端已跑通 SQLite 排障记录的写入与查询、DeepSeek 直接问答，以及从本地官方文档检索后生成带出处的回答。三篇 FastAPI 文档切成 22 个片段，使用本地 E5 生成向量并存入 Chroma。

- `GET /health`、`GET /ping` 检查服务与路由。
- `POST /cases` 保存记录，`GET /cases/{case_id}` 按编号查询。
- `POST /ask` 直接调用 DeepSeek，可作为对照。
- `POST /ask/rag` 检索后再回答，返回文档章节链接。`use_error_hints` 可按错误位置 `loc` 和类型 `type` 补检索词。

核心版可通过 `/docs` 试用。Vue 演示网页、部署与 Agent Skill 属于后续计划。

## 技术栈

Python 3.13、FastAPI、Pydantic、SQLite、Chroma、Sentence Transformers（multilingual-e5-small）、OpenAI 兼容 SDK（调用 DeepSeek）、python-dotenv、pytest、Git。

## 本机运行（Windows / PowerShell）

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

`question` 放问题或错误响应全文。`true` 使用错误位置和类型参与检索，`false` 用原文检索。返回的 `answer` 是模型解释，`sources` 是检索到的候选章节，按 `number` 对照回答中的 `[1]`、`[2]` 等编号。对包含结构化 `loc` 和 `type` 的报错，`diagnostics` 给出后端提取的完整字段位置与错误摘要。输入信息不全时，模型会尝试提示用户补充 `detail`。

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

实测 `10 passed`，覆盖基础接口、输入校验、模型异常、来源返回和错误线索改写。自动化测试用模拟模型验证接口行为，可在没有模型密钥时运行。真实模型的对照另见 [10 道 422 评测报告](docs/422-evaluation.md)、[批量原始回答](docs/422-evaluation-results.json)和[报错复现案例](docs/cases.md)。

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `main.py` | FastAPI 路由、输入校验、SQLite 存取和 DeepSeek 调用 |
| `test_main.py` | 关键接口行为的自动化测试 |
| `init_db.py` | 创建排障记录表 |
| `ask_deepseek.py` | 终端交互式调用模型的练习脚本 |
| `requirements.txt` | 已记录的 Python 依赖版本 |
| `read_sources.py`、`split_document.py` | 获取官方文档、切出带出处的小节 |
| `build_index.py`、`search_docs.py` | 建立本地向量索引、在终端查询片段 |
| `error_hints.py` | 从 FastAPI 错误响应提取检索线索 |
| `docs/cases.md` | 真实练习案例与失败处理记录 |

`.venv/`、缓存、`.env`、本机 `cases.db` 和生成的 `data/chroma/` 已被 Git 忽略。`check_key.py`、`insert_case.py`、`read_case.py` 是可选的本机练习脚本。

## 使用 Docker 启动网页版

在仓库根目录运行以下命令。先在本地 `.env` 文件中配置 `DEEPSEEK_API_KEY`。镜像打包时将 Vue 构建成静态文件，由 FastAPI 同时提供网页和接口。

```powershell
docker compose build
docker compose run --rm app sh -c "python /app/read_sources.py && python /app/split_document.py && python /app/build_index.py"
docker compose up -d
```

首次建库会下载官方文档和 E5 模型。启动后打开 [网页版排障助手](http://127.0.0.1:8000/)，粘贴一条 `422` 报错并点击「开始排查」。如果本机已有 Uvicorn 在使用 `8000` 端口，先在对应终端按 `Ctrl+C` 停止旧服务。

运行 `docker compose down` 可停止容器。文档索引、模型缓存和 SQLite 记录保存在 Docker 的 `app-data` 数据卷中，重新启动可继续使用。
