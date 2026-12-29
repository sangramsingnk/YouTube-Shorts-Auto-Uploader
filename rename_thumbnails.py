#!/usr/bin/env python3
"""Preview or apply sequential thumbnail filename padding (e.g. Trip_1 -> Trip_001)."""
import argparse
import re
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=Path(__file__).resolve().parent/"thumbnails")
    p.add_argument("--prefix", default="Ayodhya_Trip_")
    p.add_argument("--digits", type=int, default=3)
    p.add_argument("--apply", action="store_true", help="Rename files; otherwise preview only")
    a = p.parse_args()
    if not a.folder.is_dir() or not 1 <= a.digits <= 12:
        p.error("Valid folder and digits 1–12 are required")
    pattern = re.compile(re.escape(a.prefix) + r"(\d+)(\.(?:png|jpe?g))$", re.I)
    changes, targets = [], set()
    for file in sorted(a.folder.iterdir()):
        match = pattern.fullmatch(file.name)
        if not file.is_file() or not match:
            continue
        target = file.with_name(f"{a.prefix}{int(match.group(1)):0{a.digits}d}{match.group(2).lower()}")
        if file == target:
            continue
        if target.exists() or target.name.casefold() in targets:
            p.error(f"Collision: {target.name}; no files renamed")
        targets.add(target.name.casefold())
        changes.append((file, target))
    for file, target in changes:
        print(f"{file.name} -> {target.name}")
        if a.apply:
            file.rename(target)
    print(f"{'Renamed' if a.apply else 'Would rename'} {len(changes)} file(s).")
    if not a.apply:
        print("Run again with --apply only after reviewing.")
if __name__ == "__main__":
    main()
