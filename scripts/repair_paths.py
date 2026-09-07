"""Rebase absolute media paths onto the current project root.

The studio stores absolute paths for videos, thumbnails and assets. Moving the
project folder therefore orphans every row: the files are still on disk under the
new root, but the database still points at the old one and the panel shows 404s.

Run:  python -m scripts.repair_paths          (report only)
      python -m scripts.repair_paths --apply  (rewrite the rows)
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "db.sqlite"

# (table, column) pairs that hold an absolute path into data/
TARGETS = [
    ("video", "video_path"), ("video", "short_path"), ("video", "thumbnail_path"),
    ("asset", "path"), ("script", "audio_path"),
    ("clip", "path"), ("clip", "source_path"), ("clip", "thumb_path"),
]

MARKER = "data"          # every managed file lives under <root>/data/...


def rebase(old: str) -> str | None:
    """Return the same file re-rooted at this project, or None if it isn't ours."""
    norm = old.replace("\\", "/")
    idx = norm.lower().rfind("/data/")
    if idx < 0:
        return None
    tail = norm[idx + 1:]                      # "data/outputs/video_5/final.mp4"
    return str((ROOT / tail).resolve())


def main() -> int:
    apply = "--apply" in sys.argv
    if not DB.exists():
        print(f"no database at {DB}")
        return 1
    con = sqlite3.connect(DB)
    tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    total = fixed = missing = 0
    for table, col in TARGETS:
        if table not in tables:
            continue
        cols = {r[1] for r in con.execute(f"pragma table_info({table})")}
        if col not in cols:
            continue
        rows = con.execute(
            f"select id, {col} from {table} where {col} is not null and {col} != ''").fetchall()
        for rid, old in rows:
            total += 1
            if Path(old).exists():
                continue
            new = rebase(old)
            if not new:
                continue
            if not Path(new).exists():
                missing += 1
                continue
            fixed += 1
            if apply:
                con.execute(f"update {table} set {col} = ? where id = ?", (new, rid))
    # A job left "running" when the process died blocks the UI counter forever.
    stuck = con.execute("select count(*) from job where status = 'running'").fetchone()[0]
    if apply and stuck:
        con.execute("update job set status = 'failed', "
                    "error = 'interrupted — the studio restarted while this job ran' "
                    "where status = 'running'")
    con.commit()
    con.close()
    verb = "repaired" if apply else "would repair"
    print(f"{verb} {fixed} of {total} paths · {missing} files genuinely absent · "
          f"{stuck} stuck job(s)")
    if not apply:
        print("re-run with --apply to write the changes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
