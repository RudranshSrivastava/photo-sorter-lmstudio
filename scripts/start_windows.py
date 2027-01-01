"""Start the local dashboard from the Windows launcher."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def dashboard_ready(url):
    try:
        with LOCAL_HTTP.open(url + "api/state", timeout=0.5) as response:
            state = json.load(response)
        return isinstance(state, dict) and state.get("edition") == "lmstudio-windows"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def open_dashboard(url):
    if not webbrowser.open(url):
        print(f"Open {url} in your browser.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true", help="Print the address without opening it.")
    args = parser.parse_args()
    try:
        port = int(os.environ.get("PORT", "8767"))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        parser.error("PORT must be a number from 1 to 65535.")

    url = f"http://127.0.0.1:{port}/"
    print(f"Offline dashboard: {url}", flush=True)
    if dashboard_ready(url):
        if not args.no_browser:
            open_dashboard(url)
        return 0

    if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
        print("Add FFmpeg and FFprobe to PATH to sort videos.", flush=True)

    def wait_for_dashboard():
        for _ in range(40):
            if dashboard_ready(url):
                open_dashboard(url)
                return
            time.sleep(0.25)

    if not args.no_browser:
        threading.Thread(target=wait_for_dashboard, daemon=True).start()
    try:
        return subprocess.call([sys.executable, "scripts/server.py"], cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
