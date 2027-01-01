import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import start_windows as launcher


class State(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"edition":"lmstudio-windows"}')

    def log_message(self, *_):
        pass


class LauncherTests(unittest.TestCase):
    def test_busy_port_and_relaunch(self):
        with socket.socket() as busy:
            busy.bind((launcher.HOST, 0))
            busy.listen()
            port = busy.getsockname()[1]
            server, actual = launcher.listen(port, State)
            self.assertNotEqual(actual, port)
            with server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    self.assertEqual(launcher.listen(port, State, actual), (None, actual))
                    self.assertEqual(launcher.listen(actual, State), (None, actual))
                finally:
                    server.shutdown()

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_browser_uses_actual_port(self):
        with patch.object(os, "startfile") as launch:
            launcher.show(50999, True)
            launch.assert_not_called()
            launcher.show(50999, False)
            launch.assert_called_once_with("http://127.0.0.1:50999/")
