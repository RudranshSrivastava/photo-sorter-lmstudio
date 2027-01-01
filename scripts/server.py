"""The dashboard app.  python scripts/server.py   ->  http://127.0.0.1:8767

Serves dashboard/ plus a small local API so the page can do everything itself:
pick folders, scan, find duplicates, classify with local models, create sorted files with live
progress, browse originals, and open the category folders in the file manager.
Listens on 127.0.0.1 only: nothing is reachable from other computers.
"""
import io, json, mimetypes, os, random, re, subprocess, sys, threading, time, urllib.parse, uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from classification import classify_inventory
from common import (CATEGORIES, CATEGORY_SET, DASH, DATA, IMG, NEEDS_REVIEW, OUTPUT_MODE, OUTPUT_SUFFIX,
                    OVERRIDES, PEEK, PREDICTIONS, ROOT, SHOW_THUMBNAILS,
                    categories, load, media_files, media_stamp, save)
from lmstudio import discover, VisionModel
from link_outputs import REVIEW, validate_copy_destination, validate_destination
from video_sampling import SETTINGS, video_tools_ready

PORT = int(os.environ.get("PORT", 8767))
SCRIPTS = os.path.join(ROOT, "scripts")
PY = sys.executable

job = {"step": None, "running": False, "log": [], "code": None, "phase": None, "phases": [],
       "done": 0, "total": 0, "started": None, "phase_started": None, "timings": {},
       "backend": None, "hardware": None, "throughput": {}, "inputs": {}}
job_guard = threading.Lock()
labels_guard = threading.Lock()
peek_guard = threading.Lock()
peek_batches = []
live = {}


def state():
    inv = load(os.path.join(DATA, "inventory.json"), [])
    src = load(os.path.join(DATA, "source.json"), {})
    summary = {**job, "log": job["log"][-40:], "timings": dict(job["timings"]), "now": time.time()}
    return {
        "edition": "lmstudio-windows",
        "categories": categories(),
        "source": src.get("source"), "limit": src.get("limit"), "sorted": src.get("sorted"),
        "show_thumbnails": SHOW_THUMBNAILS,
        "output_mode": OUTPUT_MODE, "last_output_mode": src.get("output_mode", "links"),
        "files": len(inv), "bytes": sum(r["bytes"] for r in inv),
        "steps": {
            "scan": bool(inv),
            "dupes": os.path.exists(os.path.join(DATA, "dupes.json")),
            "label": os.path.exists(PREDICTIONS),
            "apply": (bool(src.get("sorted")) and src.get("category_set") == CATEGORY_SET
                      and os.path.exists(os.path.join(DATA, "labels.json"))),
        },
        "model": job["inputs"].get("model") if job["backend"] else src.get("model"),
        "overrides": len(src.get("reassigned", [])),
        "job": summary,
        "platform": sys.platform,
    }


def live_labels():
    with labels_guard:
        if job["running"]:
            return live.copy()
    return load(os.path.join(DATA, "labels.json"), {})


def stream(cmd):
    """Run one script, keep its output for the log, and read PROGRESS lines."""
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                          errors="replace", cwd=ROOT, env={**os.environ, "PYTHONUTF8": "1"}) as p:
        for line in p.stdout:
            line = line.rstrip()
            m = re.match(r"PROGRESS (\d+) (\d+)", line)
            if m:
                job["done"], job["total"] = int(m.group(1)), int(m.group(2))
            else:
                job["log"].append(line)
        return p.wait()


def start_job(step, phases, backend, inputs, body):
    def run():
        try:
            body()
        except Exception as error:
            job["log"].append(str(error))
            job.update(running=False, code=1)

    with job_guard:
        if job["running"]:
            raise RuntimeError("Something is already running. Wait for it to finish.")
        now = time.time()
        job.update(step=step, running=True, log=[f"$ {step}"], code=None, phase=None, phases=phases, done=0, total=0,
                   started=now, phase_started=now, timings={}, backend=backend, hardware=None, throughput={}, inputs=inputs)
        with labels_guard:
            live.clear()
        threading.Thread(target=run, daemon=True).start()


def run_phase(name, cmd):
    job.update(phase=name, done=0, total=0, phase_started=time.time())
    code = stream([PY, "-u"] + cmd)
    job["timings"][name] = round(time.time() - job["phase_started"], 1)
    return code


def canonical_path(value):
    return os.path.realpath(os.path.expanduser(value.strip()))


def overlaps(a, b):
    return contains(a, b) or contains(b, a)


def contains(parent, child):
    parent, child = os.path.normcase(parent), os.path.normcase(child)
    try:
        return os.path.commonpath([parent, child]) == parent
    except ValueError:
        return False


def validate_source(source):
    if any(overlaps(source, canonical_path(path)) for path in (DATA, PEEK)) or contains(source, canonical_path(ROOT)):
        raise ValueError("Choose a media folder separate from the dashboard and its generated data.")


def sort_all(args):
    source_input = (args.get("source") or "").strip()
    dest_input = (args.get("dest") or "").strip()
    limit = int(args.get("limit") or 0)
    backend = "lmstudio"
    requested_model = (args.get("model") or "").strip() or None
    if not source_input or not os.path.isdir(source := canonical_path(source_input)):
        raise ValueError("Choose the folder with your photos and videos first.")
    validate_source(source)
    if not dest_input:
        raise ValueError("Choose a separate folder for the sorted files.")
    dest = str(validate_destination(source, canonical_path(dest_input)))
    if any(overlaps(dest, canonical_path(path)) for path in (DASH, DATA, PEEK, SCRIPTS)):
        raise ValueError("Choose an output folder separate from the dashboard files.")
    if OUTPUT_MODE == "copies":
        validate_copy_destination(dest)
    if limit < 0 or not requested_model or args.get("backend", backend) != backend:
        raise ValueError("Select a local vision model and a valid sample size.")
    port, models = discover()
    if requested_model not in models:
        raise ValueError("Model unavailable. Refresh the LM Studio list and select a model.")

    def body():
        job.update(phase="prepare", hardware=requested_model)
        client = VisionModel(port, models[requested_model], categories())
        inventory = os.path.join(DATA, "inventory.json")
        source_info = os.path.join(DATA, "source.json")
        src = load(source_info, {})
        job.update(phase="scan", phase_started=time.time())
        stamp = media_stamp(media_files(source))
        need_scan = (not stamp or not os.path.isfile(inventory)
                     or os.path.normcase(src.get("source", "")) != os.path.normcase(source)
                     or int(src.get("limit") or 0) != limit or src.get("media_stamp") != stamp
                     or (SHOW_THUMBNAILS and not src.get("show_thumbnails"))
                     or src.get("video_settings") != SETTINGS or src.get("video_tools") != video_tools_ready())
        if need_scan:
            for path in (inventory, source_info, os.path.join(DATA, "labels.json"), os.path.join(DATA, "review.json"),
                         os.path.join(DATA, "dupes.json"), PREDICTIONS):
                if os.path.isfile(path):
                    os.remove(path)
            if run_phase("scan", [os.path.join(SCRIPTS, "scan.py"), source] + (["--limit", str(limit)] if limit else [])):
                return job.update(running=False, code=1)
        else:
            job["log"].append("Reused inventory.")
        if need_scan or not os.path.isfile(os.path.join(DATA, "dupes.json")):
            if run_phase("dupes", [os.path.join(SCRIPTS, "dupes.py")]):
                return job.update(running=False, code=1)

        def progress(done, total, item, category):
            job.update(done=done, total=total)
            with labels_guard:
                live[item] = category

        records = load(inventory, [])
        job.update(phase="label", phase_started=time.time(), done=0, total=len(records))
        predictions, hits, throughput = classify_inventory(
            records, categories(), client, progress, lambda hardware: job.update(hardware=hardware))
        job["throughput"] = throughput
        job["log"].append(f"Reused {hits} cached classifications.")
        for kind, metric in throughput.items():
            if metric["files"]:
                job["log"].append(f'{metric["files"]} {kind} files in {metric["seconds"]:.2f} s including cache lookups.')
        job["timings"]["label"] = round(time.time() - job["phase_started"], 3)
        save(PREDICTIONS, predictions)
        if run_phase("apply", [os.path.join(SCRIPTS, "apply.py"), dest]):
            return job.update(running=False, code=1)
        src = load(source_info, {})
        src["backend"] = backend
        src["model"] = requested_model
        src["hardware"] = job["hardware"]
        save(source_info, src)
        job.update(running=False, code=0, phase="done")
    start_job("sort", ["prepare", "scan", "dupes", "label", "apply"], backend,
              {"source": source, "dest": dest, "limit": limit, "model": requested_model}, body)


def peek(source):
    """Count what is in a folder and make a few tiny previews, right after it is picked."""
    if not source.strip() or not os.path.isdir(source := canonical_path(source)):
        raise ValueError("That folder does not exist.")
    validate_source(source)
    photos, videos, size, pics = 0, 0, 0, []
    for path in media_files(source):
        ext = os.path.splitext(path)[1].lower()
        if ext in IMG:
            photos += 1
            if SHOW_THUMBNAILS and ext in (".jpg", ".jpeg", ".png", ".heic", ".webp"):
                pics.append(path)
        else:
            videos += 1
        try:
            size += os.path.getsize(path)
        except OSError:
            pass
    return {"source": source, "photos": photos, "videos": videos, "bytes": size,
            "previews": peek_previews(pics) if SHOW_THUMBNAILS else [],
            "suggested_dest": source + OUTPUT_SUFFIX if os.path.basename(source) else ""}


def peek_previews(pics):
    os.makedirs(PEEK, exist_ok=True)
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    out, files, stamp = [], [], uuid.uuid4().hex
    for i, p in enumerate(random.Random(3).sample(pics, min(60, len(pics)))):
        try:
            with Image.open(p) as im:
                im.draft("RGB", (160, 160))
                im = ImageOps.exif_transpose(im).convert("RGB")
                s = min(im.size)
                im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((64, 64))
                name = f"{stamp}-{i}.jpg"
                output = os.path.join(PEEK, name)
                with open(output, "xb") as preview:
                    im.save(preview, format="JPEG", quality=70)
                files.append(output)
                out.append(f"peek/{name}")
        except Exception:
            pass
    with peek_guard:
        peek_batches.append(files)
        if len(peek_batches) > 4:
            for preview in peek_batches.pop(0):
                try:
                    os.unlink(preview)
                except OSError:
                    pass
    return out


def open_path(path, reveal=False):
    if sys.platform == "darwin":
        subprocess.run(["open", "-R", path] if reveal else ["open", path])
    elif sys.platform.startswith("win"):
        if reveal:
            subprocess.Popen(["explorer.exe", "/select," + path])
        else:
            os.startfile(path)
    else:
        subprocess.run(["xdg-open", os.path.dirname(path) if reveal else path])


def pick_folder(prompt):
    """Use the native macOS folder picker."""
    if sys.platform != "darwin":
        return None
    prompt = prompt.replace('"', "'")[:120]
    script = ('tell application (path to frontmost application as text)\n'
              f'  POSIX path of (choose folder with prompt "{prompt}")\n'
              'end tell')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip().rstrip("/") or None


def browse_folders(value):
    if not value:
        import ctypes
        drives = ctypes.windll.kernel32.GetLogicalDrives() if os.name == "nt" else 0
        roots = [f"{chr(65 + i)}:\\" for i in range(26) if drives & (1 << i)] if os.name == "nt" else ["/"]
        return {"path": None, "parent": None, "folders": [{"name": path, "path": path} for path in roots]}
    if not isinstance(value, str) or not os.path.isabs(os.path.expanduser(value)):
        raise ValueError("Enter a full folder path.")
    path = canonical_path(value)
    try:
        with os.scandir(path) as entries:
            folders = [{"name": e.name, "path": e.path} for e in entries
                       if not e.name.startswith(".") and e.is_dir(follow_symlinks=False)]
    except OSError as error:
        raise ValueError(f"Can't browse this folder: {path}") from error
    parent = os.path.dirname(path)
    return {"path": path, "parent": parent if parent != path else None,
            "folders": sorted(folders, key=lambda e: e["name"].casefold())}


class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=DASH, **k)

    def log_message(self, *a):
        pass

    def translate_path(self, path):
        local = super().translate_path(path)
        relative = os.path.relpath(local, DASH)
        first, _, remainder = relative.partition(os.sep)
        if first in ("data", "peek"):
            return os.path.join(DATA if first == "data" else PEEK, remainder)
        return local

    def send_head(self):
        if not SHOW_THUMBNAILS:
            relative = os.path.relpath(super().translate_path(self.path), DASH)
            parts = os.path.normcase(relative).split(os.sep)
            if parts[0] == "peek" or parts[:2] in (["data", "thumbs"], ["data", "mini"]):
                self.send_error(404)
                return None
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def send_json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def end_headers(self):
        if self.path.startswith(("/data/", "/peek/")) or self.path.endswith((".js", ".css", ".html")) or self.path == "/":
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        if not self.local_request():
            return self.send_json({"error": "forbidden"}, 403)
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/models":
            try:
                _, models = discover()
                return self.send_json({"models": list(models)})
            except RuntimeError as error:
                return self.send_json({"models": [], "message": str(error)})
        if u.path == "/api/state":
            return self.send_json(state())
        if u.path == "/api/labels":
            return self.send_json(live_labels())
        m = re.fullmatch(r"/api/file/(\d+)", u.path)
        if m:
            return self.send_original(int(m.group(1)))
        return super().do_GET()

    def send_original(self, i):
        inv = load(os.path.join(DATA, "inventory.json"), [])
        rec = next((r for r in inv if r["id"] == i), None)
        if not rec or not os.path.exists(rec["path"]):
            return self.send_error(404)
        path = rec["path"]
        if rec["ext"] in (".heic", ".heif", ".tif", ".tiff", ".bmp"):  # browsers can't show these: convert
            from PIL import Image, ImageOps
            try:
                from pillow_heif import register_heif_opener
                register_heif_opener()
            except ImportError:
                pass
            im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
            im.thumbnail((2400, 2400))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
            b = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if rec["ext"] == ".mov":
            ctype = "video/mp4"  # most iPhone .mov files play fine as mp4
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", rng)
            if match and match.group(1):
                start = int(match.group(1))
                if match.group(2):
                    end = min(int(match.group(2)), end)
            elif match and match.group(2):
                start = max(0, size - int(match.group(2)))
            if not match or not any(match.groups()) or start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def local_request(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_POST(self):
        port = self.server.server_address[1]
        if not self.local_request() or self.headers.get("Origin") not in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
            return self.send_json({"error": "forbidden"}, 403)  # only this page may call the API
        try:
            n = int(self.headers.get("Content-Length", 0) or 0)
            if not 0 <= n <= 1024 * 1024:
                return self.send_json({"error": "Request is too large."}, 413)
            body = json.loads(self.rfile.read(n) or b"{}")
            p = urllib.parse.urlparse(self.path).path
            if p == "/api/sort":
                sort_all(body)
            elif p == "/api/peek":
                return self.send_json(peek(body.get("source", "")))
            elif p == "/api/categories":
                with job_guard:
                    if job["running"]:
                        raise ValueError("Wait for sorting to finish before editing rules.")
                    cats = body["categories"]
                    keys = [c["key"] for c in cats]
                    if len(keys) != len(set(keys)) or any(k in (NEEDS_REVIEW, "_dupes") for k in keys):
                        raise ValueError("Every category needs a unique ID.")
                    if not all(isinstance(c.get("label"), str) and c["label"].strip()
                               and c.get("kind") in ("photo", "video") for c in cats):
                        raise ValueError("Every folder needs a name and a valid media type.")
                    if {c["kind"] for c in cats} != {"photo", "video"}:
                        raise ValueError("Keep at least one photo folder and one video folder.")
                    save(CATEGORIES, cats)
                    save(os.path.join(DATA, "categories.json"), cats)
            elif p == "/api/move":
                with job_guard:
                    if job["running"]:
                        raise ValueError("Wait for sorting to finish before changing a category.")
                    info = load(os.path.join(DATA, "source.json"), {})
                    if not info.get("sorted"):
                        raise ValueError("Sort the folder first.")
                    if info.get("output_mode", "links") != OUTPUT_MODE:
                        raise ValueError("Start a new sort in a separate output folder before changing categories.")
                    if info.get("category_set") != CATEGORY_SET:
                        raise ValueError("Sort again to apply these folders before changing categories.")
                    photo_id = int(body["id"])
                    rec = next((r for r in load(os.path.join(DATA, "inventory.json"), []) if r["id"] == photo_id), None)
                    cat = next((c for c in categories() if c["key"] == body["key"]), None)
                    if not rec or not cat or cat["kind"] != rec["kind"]:
                        raise ValueError("Choose a category for this file type.")
                    previous = load(OVERRIDES, {})
                    save(OVERRIDES, {**previous, os.path.normcase(rec["path"]): cat["key"]})
                    try:
                        result = subprocess.run([PY, os.path.join(SCRIPTS, "apply.py"), info["sorted"]],
                                                cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                                                env={**os.environ, "PYTHONUTF8": "1"})
                        if result.returncode:
                            raise RuntimeError(result.stderr.strip() or "Could not update the sorted files.")
                    except Exception:
                        save(OVERRIDES, previous)
                        raise
            elif p == "/api/open":
                src = load(os.path.join(DATA, "source.json"), {})
                if body.get("id") is not None:
                    rec = next(r for r in load(os.path.join(DATA, "inventory.json")) if r["id"] == int(body["id"]))
                    open_path(rec["path"], reveal=not body.get("play"))
                elif src.get("sorted"):
                    key = body.get("category")
                    folder = src.get("folders", {}).get(key)
                    if key == "_dupes":
                        folder = REVIEW
                    root = os.path.realpath(src["sorted"])
                    path = os.path.realpath(os.path.join(root, folder)) if folder else root
                    if (key and not folder) or not contains(root, path) or not os.path.isdir(path):
                        raise ValueError("There is no link folder for this category yet.")
                    open_path(path)
                else:
                    raise ValueError("Sort first, then the folders can be opened.")
            elif p == "/api/pick":
                return self.send_json({"path": pick_folder(body.get("prompt") or "Choose the folder with your photos")})
            elif p == "/api/browse":
                return self.send_json(browse_folders(body.get("path")))
            else:
                return self.send_json({"error": "not found"}, 404)
        except Exception as e:
            return self.send_json({"error": str(e)}, 400)
        return self.send_json(state())


if __name__ == "__main__":
    os.makedirs(DATA, exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1", PORT), H) as server:
        print(f"Photo sorter running at http://127.0.0.1:{PORT}  (Ctrl+C to stop)", flush=True)
        server.serve_forever()
