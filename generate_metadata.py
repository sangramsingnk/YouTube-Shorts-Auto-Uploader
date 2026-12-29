#!/usr/bin/env python3
"""Build a local CSV upload queue and optional compressed JPEG thumbnails."""
import argparse
import csv
import io
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from uploader import FIELDS, VIDEO_EXT, IMAGE_EXT, ROOT, COPENHAGEN, schedule, check_future, Problem


def natural(path):
    return [int(x) if x.isdigit() else x.casefold() for x in re.split(r"(\d+)", path.name)]


def read_mapping(path, field):
    if path is None:
        return None
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"video_filename", field}.issubset(reader.fieldnames or []):
            raise Problem(f"{path.name}: required columns video_filename,{field}")
        values = {}
        for row in reader:
            name = row["video_filename"].strip()
            value = row[field].strip()
            if not name or Path(name).name != name or name in values or not value:
                raise Problem(f"{path.name}: missing/duplicate/invalid entry: {name}")
            if any(c in value for c in "<>") or (len(value) > 100 if field == "title" else len(value.encode()) > 5000):
                raise Problem(f"{path.name}: invalid {field} for {name}")
            values[name] = value
        return values


def prepare_thumbnail(source):
    from PIL import Image, ImageOps
    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((1920, 1920))
        for quality in range(95, 19, -5):
            out = io.BytesIO()
            image.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() < 1_900_000:
                return out.getvalue()
    raise Problem(f"Could not compress {source.name} under 2 MiB")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--videos", type=Path, default=ROOT/"videos")
    p.add_argument("--thumbnails", type=Path, default=ROOT/"thumbnails")
    p.add_argument("--output", type=Path, default=ROOT/"metadata.csv")
    p.add_argument("--titles", type=Path, help="CSV with video_filename,title")
    p.add_argument("--descriptions", type=Path, help="CSV with video_filename,description")
    p.add_argument("--tags", default="Shorts", help="Pipe-separated tags")
    p.add_argument("--category", default="19")
    p.add_argument("--made-for-kids", choices=("true", "false"), required=True)
    p.add_argument("--short", choices=("true", "false"), default="true")
    p.add_argument("--visibility", choices=("private", "unlisted", "public", "scheduled"), default="private")
    p.add_argument("--start", type=date.fromisoformat, help="First publication date YYYY-MM-DD (Copenhagen)")
    p.add_argument("--times", nargs="+", default=["10:00", "13:00", "17:00"], help="Daily Copenhagen times in HH:MM")
    p.add_argument("--prepare-thumbnails", action="store_true", help="Create smaller JPEGs in thumbnails/prepared; preserve originals")
    a = p.parse_args(argv)
    try:
        if a.output.exists():
            raise Problem(f"Output already exists: {a.output}. Choose a new --output to preserve your existing queue.")
        if not a.output.parent.is_dir():
            raise Problem("Output parent directory must exist")
        if not a.category.isdigit():
            raise Problem("Category must be numeric")
        if a.visibility == "scheduled":
            if a.start is None:
                raise Problem("Scheduled visibility requires --start")
            clock = [datetime.strptime(t, "%H:%M").time() for t in a.times]
            if clock != sorted(set(clock)):
                raise Problem("Publication times must be unique and in increasing order")
        elif a.start:
            raise Problem("--start is only used for scheduled visibility")

        videos = sorted((v for v in a.videos.iterdir() if v.is_file() and not v.name.startswith(".") and
                         v.suffix.lower() in VIDEO_EXT), key=natural)
        if not videos:
            raise Problem("No supported video files found")
        if len({v.stem.casefold() for v in videos}) != len(videos):
            raise Problem("Video filenames must have distinct stems")
        thumbs = {}
        for t in a.thumbnails.iterdir():
            if t.is_file() and not t.name.startswith(".") and t.suffix.lower() in IMAGE_EXT:
                thumbs.setdefault(t.stem.casefold(), []).append(t)
        titles = read_mapping(a.titles, "title")
        descriptions = read_mapping(a.descriptions, "description")
        for mapping in (titles, descriptions):
            if mapping is not None and set(mapping) != {v.name for v in videos}:
                raise Problem("Title/description CSV filenames must match the video filenames exactly")
        rows = []
        prepared = []
        for i, v in enumerate(videos):
            candidates = thumbs.get(v.stem.casefold(), [])
            if len(candidates) != 1:
                raise Problem(f"Expected one thumbnail matching {v.name}; found {len(candidates)}")
            t = candidates[0]
            if a.prepare_thumbnails:
                target = a.thumbnails/"prepared"/f"{v.stem}.jpg"
                if target.exists():
                    raise Problem(f"Prepared thumbnail already exists: {target}; do not overwrite existing upload artwork")
                prepared.append((t, target))
                t = target
            publication = ""
            if a.visibility == "scheduled":
                day = a.start + timedelta(days=i//len(clock))
                publication = f"{day} {clock[i%len(clock)]:%H:%M}"
                check_future(schedule(publication))
            title = titles[v.name] if titles else v.stem.replace("_", " ")
            desc = descriptions[v.name] if descriptions else ""
            if not 1 <= len(title) <= 100 or any(c in title+desc for c in "<>"):
                raise Problem(f"Invalid title/description: {v.name}")
            rows.append(dict(video=os.path.relpath(v.resolve(), a.output.parent.resolve()),
                             thumbnail=os.path.relpath(t.resolve(), a.output.parent.resolve()),
                             title=title, description=desc, tags=a.tags, category_id=a.category,
                             made_for_kids=a.made_for_kids, visibility=a.visibility,
                             publish_at=publication, short=a.short))
        for source, target in prepared:
            data = prepare_thumbnail(source)
            target.parent.mkdir(exist_ok=True)
            with target.open("xb") as f:
                f.write(data)
        with a.output.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"Created {a.output}: {len(rows)} videos. Review audience, titles, dates, and run uploader.py --dry-run. No uploads performed.")
        return 0
    except (OSError, ValueError, Problem, KeyError) as e:
        print(f"STOP: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
