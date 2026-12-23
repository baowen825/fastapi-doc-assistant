# V2.5.1 本机故障采集插件

## 用 1 分钟试一次

在已按 [README](../README.md) 安装依赖并构建网页的助手目录，双击 [start_plugin_demo.cmd](../start_plugin_demo.cmd)，自动打开「最近故障」。不需要接自己的服务、粘贴 curl 或提供 DeepSeek 密钥。

点「触发 3 次订单故障」。演示会在独立的 FastAPI 应用中实际发送三次无写入的订单请求。发生校验失败的字段都是 `path.order_id`，原始 422 正文完全相同。列表按收到的先后倒序显示，默认打开中间一条。可随意切换并按故障编号筛选。

| 失败的请求路径和查询参数 | 该条记录应显示的结果 |
| --- | --- |
| `/orders/abc?page=1` | 没有编号可用，追问真实订单号 |
| `/orders/abc?page=1&order_id=123` | 提示核对来自 `query.order_id` 的候选 `123` |
| `/orders/abc?page=1&order_id=456` | 只提示本次请求的候选 `456` |

点「带入排障问答」，核对输入框中只有报错位置和类型，再点「本地分析」。这时普通模式只能从错误判断整数解析失败。插件模式额外看到了同一次请求的允许字段和接口约束。**候选值需要人确认**，插件没有修改项目代码、重发用户请求或验证业务结果。

两个入口使用同一个本机服务。双击 [start_demo.cmd](../start_demo.cmd) 打开原来的订单复测。若只需要普通网页版，可执行 `.\start_demo.cmd --no-plugin`，启动器会选择空闲端口。直接启动 `main:app` 和默认 Docker 服务也只提供普通接口。插件版仅支持本机脚本启动的单进程助手。

## 配对自己的 FastAPI 开发项目

1. 在「最近故障」点「接入项目」，输入项目代号，例如 `shop`，点击「确认配对」。项目代号应当是非敏感的短名称。项目配对与端口关联。启动器会记住上次可用的端口。如果端口变化导致之前的项目不可见，请检查原端口的可用性，暂时仍可使用普通问答。
2. 在**业务项目自己的 Python 环境**中安装插件。用助手源码目录的实际路径替换命令中的示例路径。

```powershell
python -m pip install C:\dev\fastapi-doc-assistant
```

也可在助手目录构建可安装包，再从另一个项目的环境安装。插件只打包 `fastapi_assistant` 目录，依赖 FastAPI 与 Pydantic，不需要检索或模型依赖。

```powershell
.\.venv\Scripts\python.exe -m pip wheel --no-deps . -w dist
# 在业务项目的虚拟环境中执行下一行
python -m pip install C:\dev\fastapi-doc-assistant\dist\fastapi_assistant_local-2.5.1-py3-none-any.whl
```

3. 在业务项目注册完路由和自定义校验异常处理器后、启动服务之前加入以下代码。确保配对和业务进程属于同一台机器、同一系统用户。仅在本机开发环境启用。

```python
from fastapi_assistant import setup

setup(app, project="shop")
```

4. 重启业务服务。请求出现可采集的校验异常后，切换「当前项目」到 `shop`。面板在可见状态下定期刷新，也可点「刷新」。先按时间和编号选择记录，工具不会按相同报错文本自动关联。若已有应用用环境变量 `FASTAPI_ASSISTANT_PROJECT=shop` 配置项目代号，可在代码里用 `setup(app)`。
5. 默认不记录字段值。希望复现上表的候选行为时，先确认两个字段都是允许保留的测试值，再将上面的调用**替换**为以下配置。重复调用不会重复安装或更改配置。

```python
setup(
    app,
    project="shop",
    allow_fields={"path.order_id", "query.order_id"},
    include_id=True,
)
```

`include_id` 默认关闭。打开时只在默认 FastAPI 校验响应中附加 `diagnostic_id`，自定义处理器依然返回自己的原始响应。编号只表示事件已入队，不保证已经送达。筛选框支持粘贴完整或部分编号。未配对时不会挂载监听。解除配对会清空对应项目的临时记录，旧进程不能借用新配对，重新配对后需重启业务服务。

## 范围、保存与限制

- 插件监听 `RequestValidationError`。主动返回的 422、业务异常、500 及非 FastAPI 服务超出本阶段范围。自定义处理器可能返回其他状态码，页面因此对实际项目显示「校验失败」。
- 在原应用内部提取请求方法、路由模板、错误类型、位置，以及从本地 `app.openapi()` 读出的当前字段类型和部分数值、长度限制。只读取本地 Schema 引用。默认不发送字段值、完整 URL、请求头、Cookie、整段请求体、原始异常文本或整份接口文档。
- 允许值采用保守筛选，只支持短字母标记、有限位数的数字等简单值。重复查询值不作为候选。敏感字段名、动态额外字段及无法安全表达的部分会跳过。不合法 JSON 只标注请求体语法错误。字段名、错误类型和路由模板本身也可能含业务信息，请只在受信的开发项目里使用。
- 当前用户的配对文件位于 Windows 的 `%LOCALAPPDATA%\FastAPI-Assistant\pairings-v1.json`。里面有本机密钥，不要分享或提交。单人工作台最多配对 20 个项目。项目之间按名称和独立密钥区分，拥有本机同一系统账号的其他进程仍处于同一信任范围。不要暴露给公网、转发端口或用于多用户环境。
- 插件通过有上限的后台队列发往 `127.0.0.1`。先确认接收方身份，再发送经过筛选和签名的事件。助手关闭、队列已满、校验失败时会丢弃，不落盘重试。默认队列容量 32，每个事件最多处理前 20 项错误，大小上限 32 KiB。
- 近况只保存在助手内存，每项目最多 100 条，收到 30 分钟后不可查询，定期清理。清空或重启会丢弃记录。配对信息独立保留。插件不会把事件写入 `cases.db`。普通问答里的「保存排障记录」仍需预览并确认。

## 开发验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q test_plugin_sdk.py test_plugin_inbox.py test_plugin_start.py
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

重点检查默认及自定义响应保持不变、项目隔离、乱序选择、临时记录过期、未配对或离线时业务请求正常，以及关闭插件后原有网页版仍可用。内置演示使用同一插件与内存接收函数，另有独立的回环 HTTP 测试覆盖配对发送链路。
