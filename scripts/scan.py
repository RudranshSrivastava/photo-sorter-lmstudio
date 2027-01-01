"""Step 1: inventory a photo folder (any folder, Google Takeout, Apple Photos export...).

  python scripts/scan.py "/path/to/photos"              # everything
  python scripts/scan.py "/path/to/photos" --limit 200  # try a sample first

Records size, sha256, dimensions, video length and (for Google Takeout) the .json sidecar
capture date when available.
Read-only on your photos.
"""
import argparse, hashlib, json, os, random, re, shutil, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

sys.path.insert(0, os.path.dirname(__file__))
from common import DATA, SHOW_THUMBNAILS, THUMBS, VID, media_files, media_stamp, save
from photo_pixels import photo_pixels, square
from video_sampling import SETTINGS, probe_video, sample_frame, video_tools_ready

ap = argparse.ArgumentParser()
ap.add_argument("source")
ap.add_argument("--limit", type=int, default=0, help="only scan a random sample of N files")
args = ap.parse_args()
src = os.path.realpath(os.path.expanduser(args.source))
if not os.path.isdir(src):
    sys.exit(f"Folder not found: {src}")

MINI = os.path.join(DATA, "mini")  # 72px copies for the animation, so hundreds can move smoothly
if SHOW_THUMBNAILS:
    for d in (THUMBS, MINI):
        if os.path.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)


def sidecar(path):
    """Google Takeout writes '<file>.json' or '<file>.supplemental-metadata.json' (often truncated)."""
    d, name = os.path.split(path)
    m = re.match(r"(.*?)(\(\d+\))(\.\w+)$", name)  # IMG_1(1).JPG -> IMG_1.JPG...(1).json
    for f in os.listdir(d):
        if not f.endswith(".json"):
            continue
        if m and f.startswith(m.group(1) + m.group(3)) and f.endswith(m.group(2) + ".json"):
            return os.path.join(d, f)
        if not m and f.startswith(name + ".") and not re.search(r"\(\d+\)\.json$", f):
            return os.path.join(d, f)
    return None


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def video_poster(path, duration, thumb):
    with tempfile.TemporaryDirectory(dir=DATA) as folder:
        frame = os.path.join(folder, "poster.jpg")
        fraction = SETTINGS["short_fractions"][0] if duration < SETTINGS["short_seconds"] else 0.5
        sample_frame(path, max(0, duration * fraction - 0.05), frame)
        with Image.open(frame) as image:
            square(image).save(thumb, quality=82)


def process(args):
    i, path = args
    ext = os.path.splitext(path)[1].lower()
    kind = "video" if ext in VID else "photo"
    rec = {"id": i, "path": path, "name": os.path.basename(path), "ext": ext, "kind": kind, "bytes": 0}
    thumb = os.path.join(THUMBS, f"{i}.jpg")
    try:
        rec["bytes"] = os.path.getsize(path)
        rec["sha256"] = sha(path)
        if kind == "video":
            rec["w"], rec["h"], rec["duration"] = probe_video(path)
            if SHOW_THUMBNAILS:
                video_poster(path, rec["duration"], thumb)
        else:
            (rec["w"], rec["h"]), preview = photo_pixels(path)
            with preview:
                if SHOW_THUMBNAILS:
                    preview.save(thumb, quality=80)
        if SHOW_THUMBNAILS:
            with Image.open(thumb) as t:
                t.convert("RGB").resize((72, 72)).save(os.path.join(MINI, f"{i}.jpg"), quality=72)
    except Exception as e:  # unreadable file: keep it in the inventory, flag it
        rec["error"] = str(e)[:200]
        if SHOW_THUMBNAILS:
            Image.new("RGB", (256, 256), (230, 228, 222)).save(thumb)
            Image.new("RGB", (72, 72), (230, 228, 222)).save(os.path.join(MINI, f"{i}.jpg"))
    sc = sidecar(path)
    if sc:
        try:
            j = json.load(open(sc))
            rec["taken"] = int(j.get("photoTakenTime", {}).get("timestamp", 0)) or None
        except Exception:
            pass
    return rec


files = sorted(media_files(src))
if not files:
    sys.exit("No photos or videos found in that folder.")
stamp = media_stamp(files)
if args.limit and args.limit < len(files):
    files = sorted(random.Random(0).sample(files, args.limit))
print(f"Scanning {len(files)} files...", flush=True)
if not video_tools_ready() and any(os.path.splitext(f)[1].lower() in VID for f in files):
    print("Install FFmpeg and FFprobe on PATH. Videos without frames will appear in Needs review.")

with ThreadPoolExecutor(8) as ex:
    recs = []
    for n, r in enumerate(ex.map(process, enumerate(files)), 1):
        recs.append(r)
        if n % 20 == 0 or n == len(files):
            print(f"PROGRESS {n} {len(files)}", flush=True)
        if n % 200 == 0:
            print(f"  {n}/{len(files)}", flush=True)

save(os.path.join(DATA, "inventory.json"), recs)
save(os.path.join(DATA, "source.json"), {"source": src, "limit": args.limit, "media_stamp": stamp,
                                        "video_settings": SETTINGS, "video_tools": video_tools_ready(),
                                        "show_thumbnails": SHOW_THUMBNAILS})
bad = [r["name"] for r in recs if "error" in r]
print(f"Done: {len(recs)} files ({sum(r['kind'] == 'video' for r in recs)} videos), "
      f"{sum(r['bytes'] for r in recs) / 1e9:.1f} GB" + (f", {len(bad)} unreadable: {bad[:5]}" if bad else ""))
