# FastAPI 技术文档与故障排查助手

面向 FastAPI 初学者的排障辅助项目，第一阶段聚焦 422 请求校验报错。通过真实开发练习补齐 Python 后端、数据存储、模型 API、异常处理和测试基础。

## 当前进度

当前是后端原型，已实现：

- `GET /health`、`GET /ping`：检查服务和练习路由。
- `POST /cases`：校验并保存排障记录。
- `GET /cases/{case_id}`：按编号查询记录，不存在时返回 404。
- `POST /ask`：接收问题并调用 DeepSeek，返回模型回答。
- 模型超时返回 504，模型连接失败返回 502。
- 四条自动化测试，以及三条带来源的 422 复现案例。

计划实现：官方文档 RAG、错误线索辅助检索、来源引用、基础多轮对话、用户确认后的排障卡工具调用、Vue 页面与 Docker 部署。现有 `/ask` 尚未检索官方文档；当前回答是直接模型生成的结果。

## 技术栈

Python 3.13、FastAPI、Pydantic、SQLite、OpenAI 兼容 SDK（调用 DeepSeek）、python-dotenv、pytest、Git。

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

### 4. 启动后端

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
| 调用模型超时 | 504 | 模型响应超时，请稍后重试 |

502、504 是本项目后端根据 SDK 异常返回的状态码，不代表 DeepSeek 一定返回了同样的状态码。当前设置超时为 30 秒、SDK 自动重试次数为 0；密钥错误、账户余额等其他异常尚未单独处理。

## 自动化测试与复现记录

```powershell
.\.venv\Scripts\python.exe -m pytest test_main.py -q
```

当前四条测试覆盖：健康检查、保存记录时缺少 `error`、模型超时、模型连接失败。模型失败通过 mock 模拟，不调用付费 API；无需启动 Uvicorn。模拟测试的通过不等同于已经验证真实外部服务故障。

2026-12-02，学习者实际运行结果：`4 passed in 1.01s`。这是该次运行记录，其他电脑耗时可能不同。

三条 422 案例、错误与修复请求、官方依据及验证范围见 [复现案例](docs/cases.md)。

## 文件说明

| 文件 | 用途 |
| --- | --- |
| `main.py` | FastAPI 路由、输入校验、SQLite 存取和 DeepSeek 调用 |
| `test_main.py` | 关键接口行为的自动化测试 |
| `init_db.py` | 创建排障记录表 |
| `ask_deepseek.py` | 终端交互式调用模型的练习脚本 |
| `requirements.txt` | 已记录的 Python 依赖版本 |
| `docs/cases.md` | 真实练习案例与失败处理记录 |

`.venv/`、缓存、`.env` 和本机 `cases.db` 已被 Git 忽略。`check_key.py`、`insert_case.py`、`read_case.py` 是当前本机未跟踪的练习脚本，不是启动本项目的必需文件。
