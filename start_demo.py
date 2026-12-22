"""Serve the built Vue app and FastAPI on loopback with a single command."""
import argparse
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from time import sleep
import webbrowser


def landing_page(port, plugin):
    return f"http://127.0.0.1:{port}/#" + ("plugin" if plugin else "demo")


def local_application(port, enabled=True):
    from main import app
    if not enabled:
        return app
    # The normal ASGI app (including Docker) never exposes the plugin inbox.
    from fastapi import FastAPI
    from plugin_inbox import PluginInbox
    local = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    local.include_router(PluginInbox(port).router)
    local.mount("/", app)
    return local


def already_running(port):
    # On Windows a connection refusal can arrive after the HTTP timeout.
    # If we can bind the port now, there is no server to identify.
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            pass
        else:
            return False
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/ask/plugin/session", headers={"X-Assistant-UI": "1"})
        result = connection.getresponse()
        if result.status == 200 and json.loads(result.read(1024)).get("service") == "fastapi-assistant-local-v1":
            return True
    except ConnectionRefusedError:
        return False
    except (OSError, HTTPException, ValueError, AttributeError):
        pass
    finally:
        connection.close()
    raise RuntimeError(f"端口 {port} 已被其他服务占用，请先关闭旧服务或改用 --port。")


def main():
    parser = argparse.ArgumentParser(description="本机启动 FastAPI 排障助手。")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plugin", action="store_true", help="打开最近故障页")
    modes.add_argument("--no-plugin", action="store_true", help="仅运行普通网页版")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("请指定正确端口。")
    url = landing_page(args.port, args.plugin)
    try:
        if already_running(args.port):
            if args.no_plugin:
                parser.error("此端口已有插件工作台，请改用其他端口启动普通版。")
            print(f"已连接正在运行的本机助手 {url}", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            return
    except RuntimeError as exc:
        parser.error(str(exc))
    root = Path(__file__).resolve().parent
    os.chdir(root)
    dist = root / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        parser.error("没有构建好的网页。请先运行 npm.cmd --prefix frontend run build。")

    os.environ["FRONTEND_DIR"] = str(dist)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    subprocess.run([sys.executable, "-B", "init_db.py"], check=True)

    import uvicorn
    config = uvicorn.Config(local_application(args.port, not args.no_plugin),
                            host="127.0.0.1", port=args.port, proxy_headers=False)
    server = uvicorn.Server(config)

    def open_page():
        for _ in range(300):
            if server.started:
                webbrowser.open(url)
                return
            sleep(0.1)

    print(f"打开 {url} 进入本地演示。按 Ctrl+C 停止。", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_page, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
