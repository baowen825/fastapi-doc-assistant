# 详细使用、接口与迁移手册

本手册承接 [README.md](../README.md) 中精简后的操作细节，涵盖各功能分步玩法、Docker 部署、手动环境准备、可选 MySQL 8.4 迁移、HTTP 接口示例与历史评测摘要。

## 本地演示功能分步说明

**在已配好环境的 Windows 电脑上，双击 [start_demo.cmd](../start_demo.cmd)**，保留启动窗口。启动完成后会自动打开「订单请求复测」。按 `Ctrl+C` 可停止。脚本使用项目下的 `.venv`、已构建的 Vue 网页和本地模型缓存，初始化 SQLite 空表时会保留已有记录。

**电脑重启后请先双击启动入口。** 浏览器里的旧网址无法启动本机服务。启动器优先复用上次的可用端口，首次尝试 `8765`。遇到 Windows 预留或其他程序占用时，它会自动选择可用端口，打开实际地址。需要使用固定地址时，可显式指定 `--port`，无法使用时会报错。

- **V2.5.1 本机插件**：双击 [start_plugin_demo.cmd](../start_plugin_demo.cmd) 进入「最近故障」，点「触发 3 次订单故障」。三次原始 422 正文完全相同，切换记录可以看到未提供编号、候选 `123` 和候选 `456` 的区别。普通「排障问答」仍可单独使用。两个启动入口共用本机服务。[安装、配对、采集范围及验证](plugin.md)
- **V2.5.2 只读工具调用**：在「最近故障」选「查询编号 123」，点「查看实测回放 · 免费」。也可在「请求导入」附上接口定义，用本地规则生成建议后展开实时核对。实时模式需单次授权，最多两次 DeepSeek 请求和一次本地查询。[操作与工具协议](plugin.md) · [脱敏实测记录](../frontend/src/orderToolRun.json)
- **V2.5.3 多工具只读排查**：在「请求导入」用本地规则生成建议，或在「最近故障」选择订单示例，点「订单模拟回放 · 免费」。这是独立的模拟流程。实时模式单独授权，最多 3 次模型请求和 2 次本机查询。模型只能选择查询字段约束、检索规则与文档或结束排查。笔记只供本机手动展开查看。[协议、预算及回退](plugin.md)
- **V2.5.4 本地预演**：在「请求导入」用本地规则生成建议，填写需要修改的草稿，点「预演当前草稿与候选」。有新的校验错误且有不同的安全候选时，最多再试一次。可先点「查看模拟回放」了解两轮差异。预演不调用模型，必须逐项勾选并点击「生成副本并验证」才会生成副本。[预演条件与停止规则](plugin.md)
- **V2.5.5 可恢复工作流**：在「请求导入」填入订单示例、解析并生成本地建议。点「启动工作流」，等到「等待逐项确认」后可取消或勾选要修改的项目。刷新后在同一标签页、地址和端口重新导入等义输入并重新绑定。工作流默认不调用模型，提供暂停、恢复、取消和防重复确认。可选的单次云端授权只用于只读取证。预演选择器仍仅供离线测试。[恢复条件与隐私边界](plugin.md)
- **V2.5.6 一键本地排查**：在「请求导入」填入订单示例，点「一键本地排查」，按序号查看位置、依据和建议。只有 curl 时仅在浏览器解析。也可以在「排障问答」粘贴脱敏 422，或在「最近故障」点击对应行的一键按钮。这一步清除旧授权，费用为零，不调用云端模型、工具、预演或工作流，不读取历史、保存记录或生成副本。需要进一步验证时，在请求导入页点「展开高级排查」。静态检查和内置订单复测均不能证明真实业务已修复。

[两分钟演示流程、结果与边界](lab-demo.md) · [静态与实测的逐例对照](contract-check-final.json)

### V2.4.1　从 curl 读出请求

在已启动的页面选择「请求导入」，点「填入订单示例」和「解析并预览」。对照 `POST /orders/abc` 与查询参数 `order_id=123`，观察为什么报错位置仍是 `path.order_id`。

- **带入接口校验**会把请求方法、路径和脱敏后的样本填入可编辑表单。内置示例自带订单接口定义。自己的请求需要核对 OpenAPI 定义，再点「本地校验」。遮盖后的字段值无法代表原始值的校验结果。
- **带入排障问答**只在提供 422 正文时出现。页面仅带入 `detail` 里的 `loc` 和 `type`，去掉 `input`、`msg` 和 `ctx`。确认字段名可以分享后再决定是否使用模型。
- **自己的样本**可以从 Swagger UI 的 Curl 区域复制单条 Bash curl，另贴 Response body 的 422 JSON。先移除真实凭据和个人信息。解析器只在浏览器内拆分文本，不执行命令、不访问命令中的地址，也不自动保存。预览按常见字段名遮盖部分敏感值，无法识别所有自定义字段或路径中的隐私信息。
- 支持带引号、反斜杠续行、`-X`、`-H`、`-d` 和 `--data-raw` 的常用写法，选项和值用空格分隔。请求体仅支持 JSON，重复查询参数显示成数组。暂不支持 PowerShell、表单、文件、脚本、重复请求头或多条命令。导入失败时可以到「接口校验」手填请求。
- 前端测试用 `npm.cmd --prefix frontend test` 运行。

### V2.4.2–2.4.4　从建议到可核对的请求副本

1. 选择「请求导入」，依次点「填入订单示例」「解析并预览」「生成修复建议」。系统根据 `path.order_id`、`int_parsing` 和订单接口定义，把查询参数中的 `123` 列为候选，需要用户确认它确实是订单号。
2. 勾选「确认修改 path.order_id」，点「生成副本并验证」。副本的路径变为 `/orders/123`，原查询参数保留。页面对比修改前后的静态校验和本地订单复测，示例预期从 HTTP 422 变为 200。更改新值会取消该项确认。「丢弃副本」清除结果并取消所有勾选。
3. 展开「导出请求示例」查看 Bash curl 和 Python httpx 文本。两者读取同一份副本。浏览器把原地址和允许保留的请求头拼回示例，省略认证头和已遮盖的请求头。请求体及查询参数中可能仍有脱敏占位符。执行前需自行核对地址、数据、权限和写入风险。

| 输入或操作 | 实际范围 |
| --- | --- |
| 只贴 422 响应正文 | 按 `loc` 和 `type` 给字段建议，无法生成请求副本。 |
| 自己的 curl 和 422 | 路径字段需附上 OpenAPI 定义。若缺少 `body.error`，用户需自行填写脱敏的报错内容。只支持可定位的单值修改，不补造父对象，不编辑主机、方法、认证信息或数组结构。 |
| `POST /ask/repair` | 点击后将路径、方法、脱敏查询参数及请求体、报错位置和类型、选填的 OpenAPI 定义交给后端。默认使用本地规则。主动勾选 DeepSeek 后，仅发送位置类别、已识别的错误类型、状态、约束摘要、规则和允许的操作供模型选择。模型超时或输出无效时保留本地结果。 |
| `POST /ask/repair/preview` | 需完整脱敏请求与匹配的 OpenAPI。只在内存中检查，返回每轮状态、操作和新增规则码。未检查项（包括跳过的请求头）会停止预演。 |
| `POST /ask/repair/copy` | 后端重新核对位置、原值、类型和逐项确认，生成独立副本。提供 OpenAPI 时检查声明的约束，请求头不参与本步骤。无定义时跳过静态校验。只有内置订单额外在进程内复测。 |

上述操作不执行导入的命令，不向目标网站发请求，不自动保存排障记录。静态校验只覆盖已支持的接口约束，无法证明真实业务调用成功。

### 用一次订单复测试试历史记录

1. 在「故障复测」选「02 误改查询参数」，点「分析报错」和「本地分析」。检查保存预览，确认后再写入本机。
2. 返回订单页，把路径中的订单编号改为 `123`，清空附加编号并复测。确认这次模拟订单请求通过后，到「排障记录」选刚保存的条目。
3. 在「修复方法」中记录自己改了什么，勾选「我已复测」并保存。点「重新分析」再点「本地分析」，在右侧点击「查看本机已复测记录」。
4. 把输入中的 `"path"` 改成 `"query"` 再分析。虽然字段同名，位置已经改变，刚才的方法不会出现。

- 笔记存放在所选记录库的 `case_resolutions` 表中，默认使用本机 SQLite。网页仅在你点击保存后写入。更改笔记会取消复测勾选，保存未确认的笔记会停止推荐该条。尚未保存的草稿仅在当前网页切换标签时保留，刷新后丢失。
- 系统按整组 `loc` 和 `type` 精确匹配。报错顺序可以不同，数组下标和字段层级必须一致。纯文本记录只供查阅。不同接口可能有相同的报错，请先对照当前接口再决定是否采用。这里的复测由用户确认，系统不替用户执行修复。
- 推荐独立于模型调用，修复笔记不会拼进提示词。不要填写凭据和个人信息。当前版本面向个人本机使用，没有账号隔离。

## 使用 Docker 启动网页版

先启动 Docker Desktop 或 Docker Engine，在项目根目录打开终端。仅在需要使用在线生成时配置 [DeepSeek 密钥](#2-配置-deepseek-密钥)。

镜像支持两个独立构建开关（默认值均为 `0`，保持默认镜像轻巧）：
- **`WITH_RAG=0`（简便版 Lite，默认）**：不安装 `libgomp1`、`torch`、`sentence-transformers` 和 `chromadb`，适合订单复测、导入排查、OpenAPI 校验、规则路由、工作流与记录库。
- **`WITH_RAG=1`（完整版 Full）**：加装 CPU 版向量检索依赖，支持跨文档 BM25 + E5 混合检索。
- **`WITH_MYSQL=0/1`**：按需加装 `requirements-mysql.txt`（详见下文 MySQL 章节）。

> 一键双击启动脚本（`start_demo.cmd` / `start_plugin_demo.cmd`）目前面向 **Windows** 用户；Mac / Linux 可直接运行 `python start_demo.py` 或使用 Docker，后续会补 `.sh` 脚本（见 [roadmap.md](roadmap.md)）。

**简便版（Lite，默认）**直接构建启动并用 `--skip-index` 验收：

```powershell
docker compose build app
docker compose up -d --wait app
Get-Content -Raw -Encoding UTF8 .\check_deployment.py | docker compose exec -T app python - --skip-index
```

**完整检索版（Full）**构建时开启 `WITH_RAG=1`，首次额外联网预取公开 E5 模型并建库（数据卷已有缓存时可跳过预取）。建库和检索只从本机加载模型。

```powershell
docker compose build --build-arg WITH_RAG=1 app
docker compose run --rm -T app python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')"
docker compose run --rm -T app sh -c "python /app/read_sources.py && python /app/split_document.py && python /app/build_index.py"
docker compose up -d --wait app
```

启动后打开 [网页版排障助手](http://127.0.0.1:8000/)，点击「原始请求」「误改查询参数」「修正路径」，预期本地示例依次返回 422、422 和 200。[接口测试页](http://127.0.0.1:8000/docs) 可以单独试用 API。

**验收当前容器**。在 PowerShell 里执行以下命令。脚本使用容器内的 Python，访问容器自己的 8000 端口，无需在 Windows 安装 Python 依赖。

```powershell
Get-Content -Raw -Encoding UTF8 .\check_deployment.py | docker compose exec -T app python -
```

[检查脚本](../check_deployment.py) 验证首页、Vue 静态资源、三次订单复测、OpenAPI 校验和本地混合检索。它检查返回的排名里是否同时有 BM25 和向量结果。即使关键词检索还能返回资料，缺少向量结果也会报错。检查不会写入排障记录或调用 DeepSeek。

只体验订单复测（Lite）时可以跳过预取和建库，直接构建并启动服务，检查命令末尾改为 `python - --skip-index`。完整混合检索需要先建库。若迁移时丢失了模型缓存，重新执行预取命令后重启服务。

**从旧版本更新时**，请执行 `docker compose build app` 和 `docker compose up -d --wait app`，已有的文档片段和向量索引可以复用。

**再次启动时**，已有镜像和数据卷只需运行 `docker compose up -d --wait app`。可以访问 [健康检查](http://127.0.0.1:8000/health) 确认是否返回 `{"status":"ok"}`。如本机开发用的 Uvicorn 占用了 8000 端口，可以先到对应的终端按 `Ctrl+C` 停止它。

运行 `docker compose down` 停止容器。文档索引、模型缓存和 SQLite 记录保存在 Docker 的 `app-data` 数据卷中，重新启动可继续使用。Compose 当前把端口绑定在 `127.0.0.1`，用于本机演示。

容器默认关闭工作流访问。仅在本机可信环境下按实际浏览器地址设置 `$env:WORKFLOW_ORIGIN='http://127.0.0.1:8000'` 后执行 `docker compose up -d --wait app`。工作流独用 `/app/data/workflows/workflows.sqlite3`，目录须允许 UID 10001 写入。每个库只启动一个服务进程。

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

使用文档检索（Full）时，继续安装下面的 CPU 版依赖。版本已在 Windows / Python 3.13 上验证。

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.15.0+cpu"
.\.venv\Scripts\python.exe -m pip install -c requirements.txt "sentence-transformers==6.3.0" "chromadb==1.5.9"
```

### 2. 配置 DeepSeek 密钥

在项目根目录将 [.env.example](../.env.example) 复制为 `.env`（Windows PowerShell：`copy .env.example .env`；Mac / Linux：`cp .env.example .env`），填入自己账户的密钥：

```dotenv
DEEPSEEK_API_KEY=replace_with_your_key
```

示例文字需要替换成真实密钥。后端通过 `load_dotenv()` 读取该文件，再使用 `os.getenv("DEEPSEEK_API_KEY")` 获取密钥。不要把密钥放进前端或提交到 Git；当前 `.gitignore` 已忽略 `.env`。

当前代码的模型地址为 `https://api.deepseek.com`，模型名称为 `deepseek-flash`。实际调用需要有效密钥、网络和相应账户额度。

### 3. 初始化数据库

首次使用或从只有 `cases` 表的旧版升级时，运行以下命令。桌面启动器与 Docker 容器的 `--auto` 只自动初始化 SQLite。

```powershell
.\.venv\Scripts\python.exe init_db.py
```

该脚本使用 `CREATE TABLE IF NOT EXISTS`，重复执行不会清空已有表。默认记录库为当前工作目录的 `cases.db`（本机从项目根目录运行，容器在 `/app/data`）。未设置 `CASES_BACKEND` 时默认 `sqlite`。显式空值、未知后端、缺驱动、缺表或连接失败时，记录接口返回脱敏 503，不自动切库。`/health` 只反映 Web 服务存活。

#### 2.6.3 可选 MySQL 8.4

> **SQLite 与 MySQL 为二选一后端，不会自动同步；正式启用 MySQL 并写入新数据后，切回 SQLite 只会看到旧快照，请勿来回切换。**

仅切换 `cases` 和 `case_resolutions`。笔记不会进入文档检索或模型提示词。Chroma 和 LangGraph 的 `workflows.sqlite3` 保持独立。驱动显式关闭 TLS（`ssl_disabled=True`），仅限本机或可信私网。请保护数据库、备份和容器管理权限。

1. **先停写并备份**。停止本机启动器或执行 `docker compose stop app`，确认源 SQLite 已干净关闭，保留原库和备份。只用 SQLite 时可跳过本节。
2. 在项目根目录现有 `.env` 里加入下列配置。两个密码必须替换为各自的强密码，勿提交或输出 `.env`。现有进程环境变量优先。应用拒绝 root、空账号和空白密码。Compose 仅映射 `127.0.0.1:3306`，app 通过服务名 `mysql:3306` 连接。数据库账户和密码只在首次创建空数据卷时由镜像配置。

```dotenv
WITH_MYSQL=1
CASES_BACKEND=mysql
CASES_MYSQL_DATABASE=assistant_cases
CASES_MYSQL_HOST=127.0.0.1
CASES_MYSQL_PORT=3306
CASES_MYSQL_USER=cases_app
CASES_MYSQL_PASSWORD=
MYSQL_ROOT_PASSWORD=
```

3. 启动数据库并等待健康检查。**按原库所在位置选择下列一条路径**。空库首次使用只需初始化，已有数据才需要迁移。

```powershell
docker compose --profile mysql up -d --wait mysql
```

**宿主机项目目录的 `cases.db`** 使用 Python 3.13，在项目根目录逐条执行。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-mysql.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe init_db.py
.\.venv\Scripts\python.exe migrate_cases_to_mysql.py --source .\cases.db --dry-run
```

**Docker 的 `app-data` 卷内的 `cases.db`** 使用带驱动的镜像。不要把宿主机与容器里的两份 SQLite 当成同一份数据。

```powershell
docker compose build --build-arg WITH_MYSQL=1 app
docker compose run --rm -T app python -m pip check
docker compose run --rm -T app python /app/init_db.py
docker compose run --rm -T app python /app/migrate_cases_to_mysql.py --source /app/data/cases.db --dry-run
```

4. **只读预检成功、计数正确后**，把所选路径最后一条命令中的 `--dry-run` 改为 `--apply` 执行一次。迁移要求预先建表、目标两表为空且双方停写。脚本会将记录载入内存，核对源哈希、时间、孤儿记录、单行包大小及所有原字段和匹配键的前三条结果。遇到 `-wal`、`-shm`、`-journal` 请先干净关闭源进程，不要手删旁文件。提交前核对失败会回滚，提交后复核失败或断连应保持停写并先查目标状态，避免重复导入。
5. 重启本机服务或执行 `docker compose up -d --wait app`。先只读核对 `GET /cases`、详情和匹配笔记。停写验收期如需回切，将 `CASES_BACKEND` 改为 `sqlite` 并重启同一目录的服务或执行 `docker compose up -d --wait --force-recreate app`。然后可用 `docker compose --profile mysql stop mysql` 停库。保留 `cases-mysql-data` 卷，勿用 `down -v`。开始向 MySQL 写入后，本版没有反向迁移工具。

**可选最小权限练习**。用管理员初始化后，给另建的运行账号授予 `GRANT SELECT, INSERT, UPDATE ON assistant_cases.* TO 'cases_runtime'@'%';`，再仅在 app 侧切换到该账号。按部署收窄允许的来源。对已有高权限账号追加 GRANT 不会移除原权限。

**双后端验收**。为测试另建一个名称以 `cases_test_` 开头的专用空库，给测试账号建表、删表及读写权限。在测试进程设置 `CASES_TEST_MYSQL_DSN=mysql://用户:经URL编码的密码@127.0.0.1:3306/cases_test_263`，运行 `python -m pytest -q -rs test_case_store.py`。未配置时跳过真实 MySQL 用例，配置错误、连接失败或库非空时测试失败。测试会清理自己建的两张表，绝不能指向业务库。持久化另用演练库写入一条记录和确认笔记，执行 `docker compose --profile mysql restart mysql` 后再执行 `docker compose --profile mysql up -d --wait mysql`，核对原编号、笔记、确认时间和匹配顺序。

### 4. 构建本地文档索引

初次使用 RAG 前，若本机没有 E5 缓存，先单独运行以下联网预取命令。已有本地模型时跳过此步。

```powershell
.\.venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')"
```

在项目根目录下载文档并建库。

```powershell
.\.venv\Scripts\python.exe read_sources.py
.\.venv\Scripts\python.exe split_document.py
.\.venv\Scripts\python.exe build_index.py
```

这三步分别下载官方 Markdown、按小节切分、读取本机 E5 计算向量并保存到 `data/chroma/`。当前资料应写入 22 个片段，后续启动后端可以直接读取已有索引。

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

`question` 放问题或错误响应全文。网页发送 `true` 开启 V2.1 路由，省略开关或填写 `false` 沿用原文向量检索。`answer` 是展示给用户的回答，`sources` 是检索到的候选章节，按 `number` 对照回答中的 `[1]`、`[2]` 等编号。对包含结构化 `loc` 和 `type` 的报错，`diagnostics` 给出后端提取的完整字段位置与错误摘要。开启路由时返回 `route`，含义见[路由表](422-v21.md#路由与资料来源)。`clarify` 在本地生成追问，`sources` 为空。两种问答接口在模型提供结束原因时会返回 `finish_reason`，值为 `length` 时回答末尾附截断提示。

本地分析时设置 `"local_only": true`，此时自动开启路由且不调用生成模型。旧 API 调用仍默认发往模型。预算字段 `budget` 默认 3000，范围 600～12000，限制本地估算的输入长度。实际 Token 以模型返回的 `usage` 为准。超过预算时先精简原始报错，保留字段信息和关键规则，文档去重并按剩余空间截取。必要信息放不下时返回 422。

### 保存排障记录：POST /cases

```json
{"title": "漏填报错内容", "error": "POST /cases 返回 422"}
```

成功时返回 `id`、`title`、`error`。记下实际编号，再用 `GET /cases/{case_id}` 查询。

### 本机修复笔记

- `GET /cases?limit=20` 按编号倒序列出摘要，用 `next_before` 作为下一页的 `before`，或用 `case_id` 精确查找。列表不返回原始报错内容。
- `PUT /cases/{case_id}/resolution` 保存笔记，例如 `{"note":"改正路径中的订单编号后复测通过","verified":true}`。将 `verified` 设为 `false` 可保留笔记并撤回复测确认。
- `POST /cases/matches` 只接收位置和错误类型，例如 `{"detail":[{"loc":["path","order_id"],"type":"int_parsing"}]}`。最多返回最近确认的三条匹配笔记。

### 错误响应

| 情况 | HTTP 状态码 | 提示 |
| --- | --- | --- |
| 缺少必填字段或字段类型不符 | 422 | `detail` 中包含错误位置与类型 |
| 排障记录不存在 | 404 | 排障记录不存在 |
| 调用模型连接失败 | 502 | 暂时无法连接模型服务，请稍后重试 |
| 需要文档、找不到向量索引且无可用的替代依据 | 503 | 提示先运行建库脚本 |
| 调用模型超时 | 504 | 模型响应超时，请稍后重试 |

502、504 是本项目后端根据 SDK 异常返回的状态码，不代表 DeepSeek 一定返回了同样的状态码。当前设置超时为 30 秒、SDK 自动重试次数为 0；其他模型 SDK 异常经统一处理后提示改用本地分析。

## 历史版本与评测记录

### V2.1 混合检索与路由

网页会按输入内容选择查找方式。明确的错误码可以直接查 12 条本地规则。需要文档时，BM25 查关键词，E5 和 Chroma 查语义，按两个结果列表中的名次合并、去重。遇到只有 `422` 等信息不足的输入，后端直接请用户补充错误详情，省去一次模型调用。

- **30 个旧案例**中，26 个有明确目标。只看前三条依据，覆盖全部目标的题数从 24 道增至 25 道。保留第 27 题所需的第 4 条规则后，完整结果覆盖 26 道。另外 4 道都触发了追问。
- **20 道中英文文档题**中，BM25、向量检索、合并检索分别有 17、17、18 道在前三条找到目标章节。题库较小，这一题的差距仍需新样本验证。
- 可在准备好本地索引后运行 `.\.venv\Scripts\python.exe eval_retrieval.py --check-api`，用模拟回答顺带检查网页后端。

[结果、错例与复现方法](422-v21.md) · [50 题逐题结果](422-v21-final.json) · [上一版 90 次真实模型回答对照](422-v2-full.md)

### V2.0 历史基线

这一版引入了多错误检索。后端按位置和错误类型分组，用 11 条 [Pydantic 校验规则摘要](https://docs.pydantic.dev/latest/errors/validation_errors/) 匹配错误码，结合原有 FastAPI 向量库，去重后最多提供 3 个来源。

2026-12-17 统一提示复测 10 题，直接问模型、旧检索和新检索都正确定位 8/8，信息不足时均正确追问 2/2。两组检索回答引用的章节覆盖全部所需规则的题数由 5/8 增至 8/8。扩充到 30 题的本地检索对照中，单用多错误码词表和 V2 均覆盖 24/26 道可判题。

[对照报告、失败案例和复现步骤](422-v2.md) · [真实模型原答](422-v2-live.json) · [离线逐题结果](422-v2-retrieval.json)

### 第一版真实模型对照评测

2026-12-09，用同一批 10 道 422 案例对比三种方式，均使用真实 `deepseek-flash`。其中 8 道题有明确的出错位置，另 2 道信息不足。平均耗时仅统计各组的 8 次自动化请求，合计 24 次请求均返回 HTTP 200。

| 方式 | 定位正确 | 信息不足时处理合适 | 自动化请求平均耗时 |
| --- | ---: | ---: | ---: |
| 直接问 DeepSeek | 8/8 | 1/2 | 3.57 秒 |
| 用原始报错检索的 RAG | 7/8 | 2/2 | 3.42 秒 |
| 用错误线索改写检索词的 RAG | 7/8 | 2/2 | 3.75 秒 |

[完整评测报告](422-evaluation.md) · [原始请求、回答与复测数据](422-evaluation-results.json)

### 2026-12-20 / 2026-12-27 容器验收摘记

- **2026-12-20**：新版使用独立空数据卷构建并启动，在浏览器验证订单复测、本地混合检索及重启读回，并在禁网容器中用已有缓存和索引副本验证两路检索（0 次模型调用）。
- **2026-12-27（V2.5.7）**：隔离重建并验证 `check_deployment.py --skip-index`、非 root `uid=10001`、未配 `WORKFLOW_ORIGIN` 返回 403、真 LangGraph 持久化闭环，以及经审批的 22 次 DeepSeek 冒烟与复测（详见 [v257-live-smoke-report.md](v257-live-smoke-report.md)）。
- **2026-12-27（2.6.3）**：隔离 `mysql:8.4` 验收通过，健康检查无明文密码泄露，双镜像 `pip check` 零冲突，全量双后端 `pytest` 通过（含 9 项真库用例），重启与保卷重建持久化一致（0 次模型调用）。

## 补充说明

`.venv/`、缓存、`.env`、本机 `cases.db` 和生成的 `data/chroma/` 已被 Git 忽略。`check_key.py`、`insert_case.py`、`read_case.py` 是可选的本机练习脚本。
