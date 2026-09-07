import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
from app.db import session_scope
from app.models import Script
from sqlmodel import select

with session_scope() as s:
    row = s.exec(select(Script).where(Script.video_id == 47).order_by(Script.id.desc())).first()
    if not row:
        print("NO SCRIPT ROW for video 47"); raise SystemExit
    secs = row.sections or []
    print("model:", getattr(row, "model", "?"), "| words:", getattr(row, "word_count", "?"))
    print("sections:", len(secs))
    if secs:
        print("sec0 keys:", sorted(secs[0].keys()))
        nshots = sum(1 for x in secs if x.get("shots"))
        nent = sum(1 for x in secs if x.get("entity"))
        nurl = sum(1 for x in secs if x.get("news_url") or x.get("news_urls"))
        nimg = sum(1 for x in secs if x.get("news_image"))
        print(f"with shots:{nshots}  entity:{nent}  news_url:{nurl}  news_image:{nimg}")
        for x in secs:
            if x.get("shots"):
                print("sample shots:", str(x.get("shots"))[:240]); break
