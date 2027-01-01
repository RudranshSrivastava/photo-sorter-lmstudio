"""Local LM Studio discovery and vision inference."""
import base64
import http.client
import io
import json
import os
import re

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
MAX_IMAGE_SIDE = 1024
MAX_RESPONSE_BYTES = 1024 * 1024


class BackendUnavailable(RuntimeError):
    pass


class EmptyAnswer(BackendUnavailable):
    """A completed request without a final answer."""


class RequestRejected(BackendUnavailable):
    """LM Studio rejected the request parameters."""


def _image_url(image, edge=MAX_IMAGE_SIDE):
    image = image.convert("RGB")
    image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    with io.BytesIO() as stream:
        image.save(stream, format="JPEG", quality=88)
        return "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def _read_image_url(path, edge=MAX_IMAGE_SIDE):
    with Image.open(path) as original:
        return _image_url(ImageOps.exif_transpose(original), edge)


class LocalAPI:
    def __init__(self, port):
        self.port = port
        self._token = os.environ.get("PHOTO_SORTER_LM_TOKEN", "")

    def _request(self, method, path, payload=None, timeout=120):
        connection = http.client.HTTPConnection("127.0.0.1", port=self.port, timeout=timeout)
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        try:
            connection.request(method, path, json.dumps(payload) if payload is not None else None, headers)
            response = connection.getresponse()
            content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise BackendUnavailable("LM Studio returned an unexpectedly large response.")
            try:
                decoded = json.loads(content)
            except (ValueError, UnicodeError):
                decoded = {}
            if response.status in (400, 422):
                raise RequestRejected(f"LM Studio rejected the request (HTTP {response.status}).")
            if response.status != 200 or not isinstance(decoded, dict) or not decoded:
                raise BackendUnavailable(f"LM Studio HTTP {response.status} on port {self.port}.")
            return decoded
        except (OSError, http.client.HTTPException) as exc:
            raise BackendUnavailable(f"Request to local LM Studio on port {self.port} failed: {exc}") from exc
        finally:
            connection.close()


def discover():
    raw = os.environ.get("PHOTO_SORTER_LM_PORT")
    if raw and (not raw.isascii() or not raw.isdecimal() or len(raw) > 5 or not 1 <= int(raw) <= 65535):
        raise BackendUnavailable("PHOTO_SORTER_LM_PORT must be between 1 and 65535.")
    errors = []
    for port in ([int(raw)] if raw else [1234, 12341]):
        try:
            data = LocalAPI(port)._request("GET", "/api/v1/models", timeout=3)
        except BackendUnavailable as error:
            errors.append(str(error))
            continue
        entries = data.get("models")
        if not isinstance(entries, list):
            continue
        models = {}
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type", "llm") != "llm":
                continue
            caps = entry.get("capabilities")
            key = entry.get("key")
            if (isinstance(key, str) and key.strip() and isinstance(caps, dict)
                    and caps.get("vision") is True and not entry.get("remote")
                    and not entry.get("is_remote")):
                models[key] = entry
        if models:
            return port, dict(sorted(models.items(), key=lambda pair: (not pair[1].get("loaded_instances"), pair[0])))
        errors.append("No vision model detected. Install a vision model in LM Studio and refresh.")
    if any(e.startswith("No vision") for e in errors):
        raise BackendUnavailable(next(e for e in errors if e.startswith("No vision")))
    raise BackendUnavailable("Start the LM Studio local server and check the port and API token. " + " ".join(errors))


class VisionModel(LocalAPI):
    def __init__(self, port, info, categories):
        super().__init__(port)
        self.categories = categories
        instances = info.get("loaded_instances") or []
        if instances:
            self.model = instances[0].get("id")
        else:
            result = self._request("POST", "/api/v1/models/load", {"model": info["key"]}, timeout=180)
            self.model = result.get("instance_id")
        if not self.model:
            raise BackendUnavailable("Load the selected model in LM Studio and retry.")
        self.identity = {key: info.get(key) for key in ("key", "quantization", "size_bytes", "architecture")}
        self.identity.update(port=port, prompt_version=2)
        self.ask_direct = True
        self.hardware = f"LM Studio · {self.model}"
        self._verify_image_input()

    def _complete(self, prompt, urls, *, max_tokens, timeout):
        content = [{"type": "text", "text": prompt}]
        content.extend({"type": "image_url", "image_url": {"url": url}} for url in urls)
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": content}],
        }
        if self.ask_direct:
            payload["reasoning_effort"] = "none"
        try:
            response = self._request("POST", "/v1/chat/completions", payload, timeout=timeout)
        except RequestRejected:
            if not self.ask_direct:
                raise
            # Some runtimes reject the optional reasoning control.
            plain = {k: v for k, v in payload.items() if k != "reasoning_effort"}
            response = self._request("POST", "/v1/chat/completions", plain, timeout=timeout)
            self.ask_direct = False

        if response.get("error"):
            raise BackendUnavailable("LM Studio reported an inference error. Check its server log.")
        choice = (response.get("choices") or [{}])[0] or {}
        message = choice.get("message") or {}
        text = message.get("content")
        if isinstance(text, list):
            text = " ".join(part["text"] for part in text if isinstance(part, dict)
                            and part.get("type") in ("text", "output_text") and isinstance(part.get("text"), str))
        if isinstance(text, str):
            text = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.S | re.I).strip()
            if text:
                return text
        reason = choice.get("finish_reason") or "unknown"
        detail = " No final answer after reasoning." if message.get("reasoning_content") or message.get("reasoning") else ""
        raise EmptyAnswer(f"LM Studio returned no final text (finish_reason={reason}).{detail}")

    def _verify_image_input(self):
        # Use a generated image so checking the backend never requires opening library media.
        with Image.new("RGB", (192, 192), (35, 180, 70)) as image:
            prompt = "What is the single solid color in this image? Reply with one English color word."
            try:
                response = self._complete(prompt, [_image_url(image)], max_tokens=192, timeout=180)
            except EmptyAnswer:
                response = self._complete(prompt, [_image_url(image)], max_tokens=1024, timeout=180)
        if not re.search(r"\bgreen\b", response, re.IGNORECASE):
            raise BackendUnavailable(f"LM Studio model {self.model!r} did not pass the local image input test.")

    def _classify(self, paths, kind):
        choices = {c["key"]: [c["label"], c.get("rule", "")] for c in self.categories if c["kind"] == kind}
        if paths:
            prompt = (f"Choose one category for this {kind}. Respond with only the category key. "
                      "Use _review if unsure. Categories: " + json.dumps(choices, ensure_ascii=False))
            try:
                reply = self._complete(prompt, [_read_image_url(p) for p in paths], max_tokens=512, timeout=180)
            except (EmptyAnswer, RequestRejected):
                # Reduce visual input and allow more tokens for a final answer.
                try:
                    middle = _read_image_url(paths[len(paths) // 2], edge=448)
                    reply = self._complete(prompt, [middle], max_tokens=1024, timeout=180)
                except EmptyAnswer as error:
                    return {"category_id": None, "reason": f"{error} Retried with one smaller image."}
            key = reply.strip().strip('"\x60')
            if key in choices:
                return {"category_id": key}
        return {"category_id": None, "reason": "No valid category returned by the model."}

    def classify(self, path):
        return self._classify([path], "photo")

    def classify_video(self, frames):
        return self._classify(frames, "video")
