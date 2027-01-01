import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import lmstudio


class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply({"models": self.server.models})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(self.path)
        if self.path == "/api/v1/models/load":
            return self.reply({"instance_id": "local-instance"})
        content = data["messages"][0]["content"]
        assert data["model"] == "local-instance"
        assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        answer = self.server.color if "solid color" in content[0]["text"] else "food"
        self.reply({"choices": [{"message": {"content": answer}}]})

    def reply(self, value):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

    def log_message(self, *_):
        pass


class LocalSort(unittest.TestCase):
    def setUp(self):
        http = self.http = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        http.models = [{"key": "vision", "capabilities": {"vision": True}},
                       {"key": "text", "capabilities": {"vision": False}},
                       {"key": "remote", "remote": True, "capabilities": {"vision": True}}]
        http.calls = []
        http.color = "green"
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        env = patch.dict(os.environ, PHOTO_SORTER_LM_PORT=str(http.server_port), PHOTO_SORTER_LM_TOKEN="")
        env.start()
        self.addCleanup(env.stop)

    def test_discovery(self):
        self.assertEqual(list(lmstudio.discover()[1]), ["vision"])
        self.http.models.pop(0)
        with self.assertRaisesRegex(RuntimeError, "No vision"):
            lmstudio.discover()

    def test_loaded_model_fails_probe(self):
        info = self.http.models[0]
        info["loaded_instances"] = [{"id": "local-instance"}]
        self.http.color = "red"
        with self.assertRaisesRegex(RuntimeError, "image input test"):
            lmstudio.VisionModel(self.http.server_port, info, [])
        self.assertEqual(self.http.calls, ["/v1/chat/completions"])

    def test_sort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, dest = root / "in", root / "out"
            source.mkdir()
            photo = source / "test.jpg"
            Image.new("RGB", (200, 200), "red").save(photo)
            original = photo.read_bytes()
            with patch.dict(os.environ, PHOTO_SORTER_RUNTIME=str(root / "state")):
                # Reload modules that capture runtime paths at import, even if other tests
                # already imported them. Restore the original module bindings on cleanup.
                modules = patch.dict(sys.modules)
                modules.start()
                self.addCleanup(modules.stop)
                for name in ("common", "classification", "link_outputs", "server"):
                    sys.modules.pop(name, None)
                import server
                self.assertEqual(Path(server.DATA), root / "state" / "data")
                self.assertEqual(Path(server.PREDICTIONS), root / "state" / "work" / "predictions.json")
                args = dict(source=str(source), dest=str(dest), model="missing")
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    server.sort_all(args)
                self.assertFalse(dest.exists())
                args["model"] = "vision"
                server.sort_all(args)
                deadline = time.monotonic() + 30
                while server.job["running"] and time.monotonic() < deadline:
                    time.sleep(0.1)
                self.assertEqual(server.job["code"], 0, server.job["log"])
                self.assertEqual(self.http.calls, ["/api/v1/models/load", "/v1/chat/completions", "/v1/chat/completions"])
                copy, = dest.rglob("test.jpg")
                self.assertIn("Food", copy.parts)
                self.assertEqual(original, copy.read_bytes())
                self.assertEqual(original, photo.read_bytes())
