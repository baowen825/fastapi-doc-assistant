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
    from workflow_api import workflow_lifespan
    local = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=workflow_lifespan)
    local.include_router(PluginInbox(port).router)
    local.mount("/", app)
    return local


def already_running(port):
    # On Windows a connection refusal can arrive after the HTTP timeout.
    # If we can bind the port now, there is no server to identify.
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except PermissionError as exc:
            raise RuntimeError(f"端口 {port} 被系统保留或没有绑定权限。") from exc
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
    except (OSError, HTTPException, ValueError, AttributeError):
        pass
    finally:
        connection.close()
    raise RuntimeError(f"端口 {port} 已被其他服务占用，请先关闭旧服务或改用 --port。")


def port_file():
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME")
    base = Path(root) if root else Path.home() / ".local" / "state"
    return base / "FastAPI-Assistant" / "workbench-port.txt"


def remember_port(port):
    """A convenience hint only. Never trust a saved port without checking it."""
    path = port_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(port), encoding="ascii")
    except OSError:
        pass  # A read-only profile must not prevent startup.


def choose_port(requested=None, *, standalone=False):
    if requested is not None:
        reuse = already_running(requested)
        if standalone and reuse:
            raise RuntimeError("此端口已有插件工作台，请改用其他端口启动普通版。")
        return requested, reuse

    candidates = [8765, 18765, 28765, 38765]
    try:
        saved = int(port_file().read_text(encoding="ascii"))
        if 1024 <= saved <= 65535:
            candidates.insert(0, saved)
    except (OSError, ValueError):
        pass
    for port in dict.fromkeys(candidates):
        try:
            reuse = already_running(port)
        except RuntimeError:
            continue
        if not (standalone and reuse):
            return port, reuse
    # Ask the OS for a free loopback port if all known options are unavailable.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1], False


def main():
    parser = argparse.ArgumentParser(description="本机启动 FastAPI 排障助手。")
    parser.add_argument("--port", type=int, help="固定端口。省略时自动选择并记住可用端口。")
    parser.add_argument("--no-browser", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plugin", action="store_true", help="打开最近故障页")
    modes.add_argument("--no-plugin", action="store_true", help="仅运行普通网页版")
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("请指定正确端口。")
    automatic = args.port is None and not args.no_plugin
    try:
        port, reuse = choose_port(args.port, standalone=args.no_plugin)
    except (RuntimeError, OSError) as exc:
        parser.error(str(exc))
    url = landing_page(port, args.plugin)
    if reuse:
        if automatic:
            remember_port(port)
        print(f"已连接正在运行的本机助手 {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return
    root = Path(__file__).resolve().parent
    os.chdir(root)
    dist = root / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        parser.error("没有构建好的网页。请先运行 npm.cmd --prefix frontend run build。")

    os.environ["FRONTEND_DIR"] = str(dist)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    subprocess.run([sys.executable, "-B", "init_db.py", "--auto"], check=True)

    import uvicorn
    config = uvicorn.Config(local_application(port, not args.no_plugin),
                            host="127.0.0.1", port=port, proxy_headers=False)
    server = uvicorn.Server(config)

    def on_ready():
        while not server.started and not server.should_exit:
            sleep(0.1)
        if server.started:
            if automatic:
                remember_port(port)
            if not args.no_browser:
                webbrowser.open(url)

    print(f"打开 {url} 进入本地演示。按 Ctrl+C 停止。", flush=True)
    if automatic or not args.no_browser:
        threading.Thread(target=on_ready, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
