"""Group byte-identical files for duplicate review."""
import os

from common import DATA, load, save

groups = {}
for record in load(os.path.join(DATA, "inventory.json"), []):
    if record.get("sha256"):
        groups.setdefault(record["sha256"], []).append(record)

out = []
for group in groups.values():
    if len(group) > 1:
        out.append({"keep": group[0]["id"], "dupes": [r["id"] for r in group[1:]],
                    "type": "exact", "freed": sum(r["bytes"] for r in group[1:])})
save(os.path.join(DATA, "dupes.json"), out)
print(f"{len(out)} duplicate groups")
