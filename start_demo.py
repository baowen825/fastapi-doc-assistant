"""Serve the built Vue app and FastAPI on loopback with a single command."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
from time import sleep
import webbrowser


def main():
    parser = argparse.ArgumentParser(description="本机启动 FastAPI 排障助手。")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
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
    config = uvicorn.Config("main:app", host="127.0.0.1", port=args.port)
    server = uvicorn.Server(config)
    url = f"http://127.0.0.1:{args.port}/#demo"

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
