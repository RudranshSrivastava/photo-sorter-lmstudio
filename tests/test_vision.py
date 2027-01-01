import base64
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import classification
from common import NEEDS_REVIEW
from lmstudio import BackendUnavailable, RequestRejected, VisionModel


def answer(text):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}


EMPTY = {"choices": [{"message": {"content": "", "reasoning_content": "food"}, "finish_reason": "length"}]}
CATS = [{"key": "food", "label": "Food", "kind": "photo"},
        {"key": "clips", "label": "Clips", "kind": "video"}]
INFO = {"key": "test", "loaded_instances": [{"id": "test"}]}


class VisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.photo = self.root / "test.jpg"
        Image.new("RGB", (960, 540), "red").save(self.photo)
        mock = patch.object(VisionModel, "_request")
        self.request = mock.start()
        self.addCleanup(mock.stop)

    def test_video_retry(self):
        self.request.side_effect = [answer("green"), EMPTY, answer([{"type": "text", "text": "clips"}])]
        client = VisionModel(1234, INFO, CATS)
        self.assertEqual(client.classify_video([self.photo] * 3)["category_id"], "clips")
        first, retry = [call.args[2] for call in self.request.call_args_list[1:]]
        self.assertEqual(first["reasoning_effort"], "none")
        self.assertEqual(len(first["messages"][0]["content"]), 4)
        parts = retry["messages"][0]["content"]
        self.assertEqual(len(parts), 2)
        with Image.open(io.BytesIO(base64.b64decode(parts[1]["image_url"]["url"].split(",")[1]))) as frame:
            self.assertEqual(max(frame.size), 448)
        self.assertGreater(retry["max_tokens"], first["max_tokens"])

    def test_blank_goes_to_review_then_next_file_succeeds(self):
        self.request.side_effect = [answer("green"), EMPTY, EMPTY, answer("food")]
        client = VisionModel(1234, INFO, CATS)
        records = [dict(id=i, kind="photo", path=self.photo, sha256=str(i)) for i in (1, 2)]
        with patch.object(classification, "WORK", str(self.root)):
            results, _, _ = classification.classify_inventory(records, CATS, client, lambda *_: None, lambda *_: None)
        self.assertEqual(results["1"]["key"], NEEDS_REVIEW)
        self.assertIn("finish_reason=length", results["1"]["reason"])
        self.assertEqual(results["2"]["key"], "food")

    def test_optional_parameter_rejected(self):
        self.request.side_effect = [RequestRejected(), answer("green"), answer("food")]
        client = VisionModel(1234, INFO, CATS)
        self.assertEqual(client.classify(self.photo)["category_id"], "food")
        for call in self.request.call_args_list[1:]:
            self.assertNotIn("reasoning_effort", call.args[2])

    def test_connection_loss_stops_job(self):
        self.request.side_effect = [answer("green"), BackendUnavailable("offline")]
        with self.assertRaisesRegex(BackendUnavailable, "offline"):
            VisionModel(1234, INFO, CATS).classify(self.photo)
