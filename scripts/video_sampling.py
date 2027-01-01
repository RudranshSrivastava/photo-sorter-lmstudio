"""Bounded, silent frame sampling for local files."""

import json
import math
import os
from pathlib import Path
import shutil
import subprocess


SETTINGS = {"version": 1, "fractions": [0.15, 0.5, 0.85], "short_seconds": 1.0,
            "short_fractions": [0.35], "max_edge": 768, "seconds_per_command": 8}
LOCAL_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", "mov,avi,matroska,webm"]


def video_tools_ready():
    return bool(shutil.which("ffprobe") and shutil.which("ffmpeg"))


def run_tool(tool, arguments):
    try:
        result = subprocess.run([tool, "-v", "error", *arguments], capture_output=True,
                                encoding="utf-8", errors="replace", check=True,
                                timeout=SETTINGS["seconds_per_command"],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as error:
        raise ValueError("Install FFmpeg and FFprobe and add their bin folder to PATH to sort videos.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError(f"{tool} exceeded the video decoding time limit.") from error
    except subprocess.CalledProcessError as error:
        raise ValueError(f"{tool} could not read this video: {error.stderr.strip()[:240]}") from error
    return result.stdout


def probe_video(path):
    data = json.loads(run_tool("ffprobe", [*LOCAL_INPUT, "-select_streams", "V:0", "-show_entries",
                                          "stream=width,height,duration:format=duration", "-of", "json",
                                          os.fspath(path)]))
    streams = data.get("streams") or []
    if not streams:
        raise ValueError("The file does not contain a playable video stream.")
    stream = streams[0]
    for value in (stream.get("duration"), data.get("format", {}).get("duration")):
        try:
            duration = float(value)
        except (ValueError, TypeError):
            continue
        if math.isfinite(duration) and duration > 0:
            return stream.get("width", 0), stream.get("height", 0), duration
    raise ValueError("FFprobe did not report a valid video duration.")


def sample_frame(path, timestamp, output):
    edge = SETTINGS["max_edge"]
    run_tool("ffmpeg", ["-nostdin", "-y", *LOCAL_INPUT, "-threads", "2", "-ss", f"{timestamp:.4f}",
                        "-i", os.fspath(path), "-map", "0:V:0", "-an", "-sn", "-dn", "-frames:v", "1",
                        "-filter_threads", "1", "-vf",
                        f"scale=w='min({edge},iw)':h='min({edge},ih)':force_original_aspect_ratio=decrease",
                        "-threads", "1", "-q:v", "3", "-update", "1", os.fspath(output)])
    if not Path(output).is_file():
        raise ValueError(f"FFmpeg did not produce a frame at {timestamp:.2f} s.")


def sample_frames(path, duration, folder):
    frames = []
    fractions = SETTINGS["short_fractions"] if duration < SETTINGS["short_seconds"] else SETTINGS["fractions"]
    for index, fraction in enumerate(fractions):
        output = Path(folder) / f"frame-{index}.jpg"
        sample_frame(path, max(0, duration * fraction - 0.05), output)
        frames.append(output)
    return frames
