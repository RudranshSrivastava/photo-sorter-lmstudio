"""Step 4: build the folders.  python scripts/apply.py "/where/to/put/Sorted"

Reads local predictions and persistent manual assignments.
Writes sorted media into category and review folders.
Also writes sorted.csv and duplicates.csv. Original media is only read.
"""
import os, sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from common import CATEGORY_SET, DATA, NEEDS_REVIEW, OUTPUT_MODE, OUTPUT_SUFFIX, OVERRIDES, PREDICTIONS, categories, load, save
from link_outputs import REVIEW, category_folders, validate_destination, write_outputs

src_info = load(os.path.join(DATA, "source.json"), {})
if not src_info.get("source"):
    sys.exit("Scan a media folder before building the output folders.")
source = Path(src_info["source"]).resolve()
default = str(source.with_name(source.name + OUTPUT_SUFFIX)) if source.name else ""
destination = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else default
if not destination:
    sys.exit('Usage: python scripts/apply.py "/where/to/put/Sorted"')
try:
    dest = validate_destination(source, destination)
except ValueError as error:
    sys.exit(str(error))
recs = load(os.path.join(DATA, "inventory.json"))
cats = {c["key"]: c for c in categories()}
dupes = load(os.path.join(DATA, "dupes.json"), [])

predictions = load(PREDICTIONS, {})
if len(predictions) != len(recs):
    sys.exit("Run local classification before building the output folders.")

labels, reasons = {}, {}
for r in recs:
    k = str(r["id"])
    prediction = predictions.get(k, {})
    pick = prediction.get("key")
    if pick not in cats or cats[pick]["kind"] != r["kind"]:
        pick = NEEDS_REVIEW
        reasons[k] = prediction.get("reason") or "Uncertain classification."
    labels[k] = pick

reassigned = set()
overrides = load(OVERRIDES, {})
for record in recs:
    k = str(record["id"])
    v = overrides.get(os.path.normcase(record["path"]))
    if v in cats and cats[v]["kind"] == record["kind"]:
        labels[k] = v
        reasons.pop(k, None)
        reassigned.add(int(k))

dupe_of = {d: g for g in dupes for d in g["dupes"] if d not in reassigned}
byid = {r["id"]: r for r in recs}
folders = category_folders(cats.values())
folders[NEEDS_REVIEW] = str(Path("_Review") / "Needs review")
entries, duplicate_rows = [], []
skipped = 0
for record in recs:
    original = Path(record["path"]).resolve()
    if source not in original.parents or not original.is_file():
        skipped += 1
        continue
    folder = folders[labels[str(record["id"])]]
    if record["id"] in dupe_of:
        group = dupe_of[record["id"]]
        kept = byid[group["keep"]]
        duplicate_rows.append((record["name"], kept["name"], group["type"], record["path"], kept["path"]))
        folder = REVIEW
    entries.append((folder, record["name"], original, record.get("sha256")))

try:
    dest.mkdir(parents=True, exist_ok=True)
    reports = write_outputs(dest, entries, duplicate_rows, copy_files=OUTPUT_MODE == "copies")
except (OSError, ValueError) as error:
    sys.exit(f"Could not create sorted files: {error}")

save(os.path.join(DATA, "labels.json"), labels)
save(os.path.join(DATA, "review.json"), reasons)
src_info.update(sorted=str(dest), folders=folders, reports=reports, reassigned=sorted(reassigned),
                output_mode=OUTPUT_MODE, category_set=CATEGORY_SET)
save(os.path.join(DATA, "source.json"), src_info)
save(os.path.join(DATA, "categories.json"), list(cats.values()))

counts = {}
for r in recs:
    if r["id"] not in dupe_of:
        counts[labels[str(r["id"])]] = counts.get(labels[str(r["id"])], 0) + 1
print(f"Sorted {len(entries)} media files into {dest} ({OUTPUT_MODE})")
if skipped:
    print(f"  Skipped {skipped} missing or out-of-folder originals")
for k, c in cats.items():
    print(f"  {c['label']:24} {counts.get(k, 0)}")
print(f"  {'_Review/duplicates':24} {len(dupe_of)}")
print(f"  {'Needs review':24} {counts.get(NEEDS_REVIEW, 0)}")
