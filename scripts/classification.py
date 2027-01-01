"""Run one local engine and cache individual results by content and configuration."""

from contextlib import closing
import hashlib
import json
import os
import sqlite3
import tempfile
import time

from common import NEEDS_REVIEW, WORK

from video_sampling import SETTINGS, sample_frames


def classify_inventory(records, categories, backend, progress, diagnostics):
    os.makedirs(WORK, exist_ok=True)
    allowed = {category["key"]: category["kind"] for category in categories}
    results, hits = {}, 0
    times = {"photo": {"seconds": 0.0, "files": 0}, "video": {"seconds": 0.0, "files": 0}}
    with closing(sqlite3.connect(os.path.join(WORK, "classification.sqlite3"))) as cache:
        cache.execute("CREATE TABLE IF NOT EXISTS results (key TEXT PRIMARY KEY, result TEXT NOT NULL)")
        cache.commit()
        engine_key = {"schema": 2, "backend": backend.identity, "categories": categories}
        diagnostics(backend.hardware)
        for index, record in enumerate(records, 1):
            kind = record["kind"]
            start = time.perf_counter()
            media_context = SETTINGS if kind == "video" else record.get("ext")
            context = [engine_key, kind, record.get("sha256"), media_context]
            key = None
            if record.get("sha256"):
                key = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
            cached = cache.execute("SELECT result FROM results WHERE key = ?", (key,)).fetchone() if key else None
            if record.get("error"):
                result = {"category_id": None, "reason": record["error"]}
            elif cached:
                result = json.loads(cached[0])
                hits += 1
            else:
                try:
                    if kind == "video":
                        with tempfile.TemporaryDirectory(prefix="video-frames-", dir=WORK) as folder:
                            frames = sample_frames(record["path"], record["duration"], folder)
                            result = backend.classify_video(frames)
                    else:
                        result = backend.classify(record["path"])
                except (OSError, ValueError) as error:
                    result = {"category_id": None, "reason": str(error)}
                else:
                    if key and result.get("category_id"):
                        cache.execute("INSERT OR REPLACE INTO results VALUES (?, ?)", (key, json.dumps(result)))
                        cache.commit()
            category = result.get("category_id")
            if allowed.get(category) != kind:
                category = NEEDS_REVIEW
            results[str(record["id"])] = {"key": category, "reason": result.get("reason") or "Uncertain classification."}
            times[kind]["seconds"] += time.perf_counter() - start
            times[kind]["files"] += 1
            diagnostics(backend.hardware)
            progress(index, len(records), str(record["id"]), category)
    return results, hits, times
