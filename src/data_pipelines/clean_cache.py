"""Empty the local audio cache (config.toml, local_cache_dir).

Deletes the copies made for the lab's player (`playback/`) and every lesson that is also
in the bucket, at the same size. Those are downloaded again when a stage or a page needs
them. Anything else is kept and listed: above all, downloads that have not been
uploaded yet (s03_store.py moves a file here from `staging/` just before uploading it).

Shows what it would delete and asks first.

Run with: uv run python -m data_pipelines.clean_cache [--playback-only] [--yes]
"""

import argparse
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from data_pipelines.config import get_settings
from data_pipelines.pipelines.discover.storage import list_bucket_sizes

PLAYBACK = "playback"


@dataclass
class Plan:
    playback: list[Path] = field(default_factory=list)
    lessons: list[Path] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)


def plan(cache: Path, bucket_sizes: Mapping[str, int]) -> Plan:
    result = Plan()
    for path in sorted(p for p in cache.rglob("*") if p.is_file()):
        key = path.relative_to(cache)
        if key.parts[0] == PLAYBACK:
            result.playback.append(path)
        elif bucket_sizes.get(key.as_posix()) == path.stat().st_size:
            result.lessons.append(path)
        else:
            result.kept.append(path)
    return result


def _described(paths: list[Path]) -> str:
    return f"{len(paths)} files, {sum(p.stat().st_size for p in paths) / 1e9:.1f} GB"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--playback-only", action="store_true", help="only the player's copies, not the lessons")
    parser.add_argument("--yes", action="store_true", help="don't ask")
    args = parser.parse_args()

    cache = get_settings().local_cache_dir
    # Listed before anything is deleted: without the bucket's list, no lesson goes.
    found = plan(cache, {} if args.playback_only else list_bucket_sizes())
    print(cache)
    print(f"  player copies:      {_described(found.playback)}")
    if not args.playback_only:
        print(f"  lessons in bucket:  {_described(found.lessons)}")
        print(f"  kept:               {_described(found.kept)}")
        for path in found.kept[:20]:
            print(f"    {path.relative_to(cache)}")
        if len(found.kept) > 20:
            print(f"    and {len(found.kept) - 20} more")

    doomed = found.playback + found.lessons
    if not doomed:
        print("Nothing to delete.")
        return
    if not args.yes and input(f"Delete {_described(doomed)}? [y/N] ").strip().lower() != "y":
        print("Nothing was deleted.")
        return
    for path in doomed:
        path.unlink(missing_ok=True)
    print(f"Deleted {len(doomed)} files.")


if __name__ == "__main__":
    main()
