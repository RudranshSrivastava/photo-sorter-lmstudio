"""Shared paths and helpers for the local dashboard and its generated data."""
import json
import hashlib
import os
import stat
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNTIME = os.environ.get("PHOTO_SORTER_RUNTIME")
if RUNTIME:
    RUNTIME = os.path.realpath(RUNTIME)
DASH = os.path.join(ROOT, "dashboard")
DATA = os.path.join(RUNTIME or DASH, "data")
PEEK = os.path.join(RUNTIME or DASH, "peek")
THUMBS = os.path.join(DATA, "thumbs")
WORK = os.path.join(RUNTIME or ROOT, "work")
SEED_CATEGORIES = os.path.join(ROOT, "categories.json")
CATEGORY_SET = "lmstudio-v1"
CATEGORIES = os.path.join(RUNTIME or WORK, "categories.json")
OVERRIDES = os.path.join(WORK, "overrides.json")
PREDICTIONS = os.path.join(WORK, "predictions.json")
NEEDS_REVIEW = "_review"
OUTPUT_MODE = "copies"
SHOW_THUMBNAILS = False
OUTPUT_SUFFIX = " (sorted)" if OUTPUT_MODE == "copies" else " (links)"

IMG = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VID = {".mov", ".mp4", ".m4v", ".3gp", ".avi", ".mkv", ".webm"}


def load(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False,
                                         dir=os.path.dirname(path)) as f:
            temporary = f.name
            json.dump(obj, f, indent=1)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def is_pointer(path):
    try:
        info = os.lstat(path)
        return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) in (
            getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1),
            getattr(stat, "IO_REPARSE_TAG_SYMLINK", -1),
        ))
    except OSError:
        return True


def media_files(root):
    for directory, dirs, names in os.walk(root):
        dirs[:] = [name for name in dirs if not name.startswith(".")
                   and not name.lower().endswith((" (sorted)", " (links)"))
                   and not is_pointer(os.path.join(directory, name))]
        for name in names:
            if name.startswith("._") or os.path.splitext(name)[1].lower() not in IMG | VID:
                continue
            path = os.path.join(directory, name)
            if not is_pointer(path):
                yield path


def media_stamp(paths):
    digest = hashlib.sha256()
    for path in sorted(paths):
        try:
            info = os.stat(path)
            stamp = f"\0{info.st_size}\0{info.st_mtime_ns}\0{info.st_ctime_ns}\0{info.st_ino}\0"
            digest.update(os.fsencode(path) + stamp.encode())
        except OSError:
            return None
    return digest.hexdigest()


def categories():
    cats = load(CATEGORIES) or load(SEED_CATEGORIES)
    keys = [c["key"] for c in cats]
    assert len(keys) == len(set(keys)), "categories.json has duplicate keys"
    for kind in ("photo", "video"):
        assert any(c["kind"] == kind for c in cats), f"categories.json needs at least one {kind} folder"
    return cats
