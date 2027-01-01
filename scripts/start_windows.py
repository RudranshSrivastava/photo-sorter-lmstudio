"""Launch the Windows dashboard, reusing an existing instance when possible."""
import argparse
import errno
import http.client
import json
import os
from pathlib import Path
import shutil
import sys
import webbrowser
from http.server import ThreadingHTTPServer

HOST = "127.0.0.1"


class DashboardServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can attach a second server to a live port.
    allow_reuse_address = False


def dashboard_ready(port):
    connection = http.client.HTTPConnection(HOST, port, timeout=1)
    try:
        connection.request("GET", "/api/state")
        response = connection.getresponse()
        if response.status != 200:
            return False
        state = json.load(response)
        return isinstance(state, dict) and state.get("edition") == "lmstudio-windows"
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def listen(port, handler, previous=None):
    if previous and dashboard_ready(previous):
        return None, previous
    try:
        server = DashboardServer((HOST, port), handler)
    except OSError as error:
        if error.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(error, "winerror", None) not in (10048, 10013):
            raise
        if dashboard_ready(port):
            return None, port
        print(f"Port {port} is unavailable. Choosing a free port.", flush=True)
        server = DashboardServer((HOST, 0), handler)
    return server, server.server_port


def show(port, no_browser):
    url = f"http://{HOST}:{port}/"
    print(f"Photo Sorter is ready. Open this address in your browser:\n\n    {url}\n", flush=True)
    if no_browser:
        return
    try:
        if os.name == "nt":
            os.startfile(url)
        elif not webbrowser.open(url):
            print("Automatic browser launch failed. Use the address above.")
    except (OSError, webbrowser.Error) as error:
        print(f"Could not open your browser ({error}). Use the address above.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        port = int(os.environ.get("PORT", "8767"))
        if not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        parser.error("PORT must be a number from 1 to 65535.")

    from common import DATA, WORK
    from server import H

    os.makedirs(DATA, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)
    marker = Path(WORK) / f"dashboard-{port}.port"
    try:
        previous = int(marker.read_text(encoding="ascii"))
        if not 1 <= previous <= 65535:
            previous = None
    except (OSError, ValueError):
        previous = None
    server, actual = listen(port, H, previous)
    if server is None:
        show(actual, args.no_browser)
        return 0

    with server:
        marker.write_text(str(actual), encoding="ascii")
        if not all(shutil.which(tool) for tool in ("ffmpeg", "ffprobe")):
            print("Add FFmpeg and FFprobe to PATH to sort videos.", flush=True)
        print("Keep this window open while sorting. Press Ctrl+C to stop.", flush=True)
        try:
            show(actual, args.no_browser)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            marker.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
