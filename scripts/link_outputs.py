"""Write sorted copies or links, with an ownership manifest for reruns."""

import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


MANIFEST = ".photo-sorter-links.json"
COPY_MANIFEST = ".photo-sorter-copies.json"
WINDOWS = os.name == "nt"
REVIEW = str(Path("_Review") / "duplicates")


def validate_destination(source, dest):
    source = Path(source).expanduser().resolve()
    dest = Path(dest).expanduser().resolve()
    if dest == source or source in dest.parents or dest in source.parents:
        raise ValueError("Choose an output folder separate from the photos folder.")
    return dest


def validate_copy_destination(dest):
    if os.path.lexists(Path(dest) / MANIFEST):
        raise ValueError("This folder holds an earlier shortcut sort. Choose a new folder for the copies.")


def safe_component(value, fallback):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", value).strip(" .") or fallback
    if re.fullmatch(r"(?i)CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", name.split(".")[0]):
        name = "_" + name
    return name[:120].rstrip(" .")


def category_folders(categories):
    used = {"_review"}
    result = {}
    for category in categories:
        base = safe_component(category["label"].replace("&", "and"), "Category")
        folder = base
        number = 2
        while folder.casefold() in used:
            folder = f"{base} ({number})"
            number += 1
        used.add(folder.casefold())
        result[category["key"]] = folder
    return result


def checked_directory(path, create):
    if create and not os.path.lexists(path):
        path.mkdir()
    stat = path.lstat()
    if path.is_symlink() or getattr(stat, "st_file_attributes", 0) & 0x400 or not path.is_dir():
        raise OSError(f"The output directory is not a regular folder: {path}")
    return path


def safe_destination(root, relative, create=True):
    relative = Path(relative)
    parts = relative.parts
    if not parts or relative.anchor or any(p in ("..", ".") or ":" in p for p in parts):
        raise ValueError("Invalid saved output path")
    parent = root
    for part in parts[:-1]:
        parent = checked_directory(parent / part, create)
    return parent / parts[-1]


def fingerprint(path, *, large=False):
    if path.is_symlink():
        return "link:" + os.readlink(path)
    if not path.is_file():
        return None
    stat = path.lstat()
    if (not large and stat.st_size > 32 * 1024 * 1024) or getattr(stat, "st_file_attributes", 0) & 0x400:
        return None
    with path.open("rb") as file:
        digest = hashlib.sha256()
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return "file:" + digest.hexdigest()


def unique_path(root, folder, name, previous, used):
    parent = Path(folder)
    stem, suffix = os.path.splitext(name)
    relative = str(parent / name)
    number = 2
    while True:
        target = safe_destination(root, relative)
        folded = relative.casefold()
        if folded not in used:
            exists = os.path.lexists(target)
            managed = exists and owned(root, relative, previous.get(relative, {}))[1]
            if not exists or managed:
                used.add(folded)
                return relative, target, managed
        relative = str(parent / f"{stem} ({number}){suffix}")
        number += 1


def stage_shortcuts(stage, pairs):
    # Pass all paths through JSON, never through executable PowerShell source.
    spec = stage / "shortcuts.json"
    spec.write_text(json.dumps(pairs), encoding="utf-8")
    command = """
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$pairs = Get-Content -LiteralPath $env:PHOTO_SORTER_SHORTCUTS -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($pair in $pairs) {
    $shortcut = $shell.CreateShortcut($pair.output)
    $shortcut.TargetPath = $pair.source
    $shortcut.Save()
    if (-not (Test-Path -LiteralPath $pair.output -PathType Leaf)) {
        throw 'Windows did not save a shortcut.'
    }
}
"""
    subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                   check=True, env={**os.environ, "PHOTO_SORTER_SHORTCUTS": str(spec)})


def owned(root, relative, entry):
    try:
        path = safe_destination(root, relative, create=False)
    except FileNotFoundError:
        return None, False
    expected = entry.get("fingerprint")
    return path, bool(expected and fingerprint(path, large=entry.get("copy", False)) == expected)


def write_outputs(root, entries, duplicates, *, copy_files=False):
    if copy_files:
        validate_copy_destination(root)
    manifest = root / (COPY_MANIFEST if copy_files else MANIFEST)
    previous = {}
    if os.path.lexists(manifest):
        if manifest.is_symlink() or not manifest.is_file():
            raise OSError(f"Cannot use the preexisting manifest path: {manifest}")
        state = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or state.get("format") != 1 or not isinstance(state.get("outputs"), dict):
            raise ValueError(f"Cannot use the preexisting manifest: {manifest}")
        previous = state["outputs"]
        for relative, entry in previous.items():
            if not isinstance(entry, dict):
                raise ValueError(f"Invalid output entry in {manifest}")
            try:
                safe_destination(root, relative, create=False)
            except FileNotFoundError:
                pass
    outputs, used, sorted_rows = {}, set(), []
    with tempfile.TemporaryDirectory(prefix=".photo-sorter-", dir=root) as temp:
        stage = Path(temp)
        pending = []
        for index, (folder, name, source, sha256) in enumerate(entries):
            stem, extension = os.path.splitext(name)
            name = safe_component(stem, "Photo") + extension + (".lnk" if WINDOWS and not copy_files else "")
            relative, path, managed = unique_path(root, folder, name, previous, used)
            old = previous.get(relative, {})
            expected = f"file:{sha256}" if sha256 else None
            reusable = not copy_files or old.get("fingerprint") == expected
            if managed and old.get("source") == str(source) and reusable:
                outputs[relative] = old
            else:
                suffix = (".media" if copy_files else ".lnk")
                staged = stage / f"{index}{suffix}"
                verified = None
                if copy_files:
                    shutil.copy2(source, staged)
                    verified = fingerprint(staged, large=True)
                    if expected and verified != expected:
                        raise ValueError(f"File changed while sorting: {source}. Run the sort again.")
                pending.append((relative, path, source, staged, verified))
            sorted_rows.append((relative, folder, str(source)))
            if (index + 1) % 100 == 0 or index + 1 == len(entries):
                print(f"PROGRESS {index + 1} {len(entries)}", flush=True)

        if WINDOWS and not copy_files and pending:
            stage_shortcuts(stage, [{"source": str(source), "output": str(temp_link)}
                                    for _, _, source, temp_link, _ in pending])

        reports = {}
        report_specs = {
            "sorted": (["file", "folder", "original_path"], sorted_rows),
            "duplicates": (["duplicate", "kept_copy", "type", "duplicate_path", "kept_path"], duplicates),
        }
        for title, (header, rows) in report_specs.items():
            relative, path, _ = unique_path(root, "", title + ".csv", previous, used)
            report = stage / (title + ".csv")
            with report.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(header)
                writer.writerows(rows)
            reports[title] = relative
            pending.append((relative, path, None, report, None))

        backups, installed = [], []

        def park(path):
            backup = stage / f"backup-{len(backups)}"
            path.rename(backup)
            backups.append((path, backup))

        try:
            for relative, path, source, staged, verified in pending:
                if os.path.lexists(path):
                    if not owned(root, relative, previous.get(relative, {}))[1]:
                        raise FileExistsError(f"The output was changed while sorting: {path}")
                    park(path)
                if source is not None and not WINDOWS and not copy_files:
                    path.symlink_to(source)
                elif WINDOWS:
                    # Windows rename fails rather than overwriting a new file at this path.
                    staged.rename(path)
                else:
                    os.link(staged, path)
                installed.append(path)
                outputs[relative] = {"source": str(source) if source is not None else None,
                                     "fingerprint": verified or fingerprint(path)}
                if copy_files and source is not None:
                    outputs[relative]["copy"] = True

            for relative in previous.keys() - outputs.keys():
                path, unchanged = owned(root, relative, previous[relative])
                if unchanged:
                    park(path)

            temporary_manifest = stage / "manifest.json"
            temporary_manifest.write_text(json.dumps({"format": 1, "outputs": outputs}), encoding="utf-8")
            temporary_manifest.replace(manifest)
        except (OSError, ValueError):
            for path in reversed(installed):
                path.unlink(missing_ok=True)
            for path, backup in reversed(backups):
                if not os.path.lexists(path):
                    backup.rename(path)
            raise
    return reports
