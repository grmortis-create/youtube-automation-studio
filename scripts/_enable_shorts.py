import sys, time
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
from app.db import session_scope
from app.models import Channel

for attempt in range(6):
    try:
        with session_scope() as s:
            c = s.get(Channel, 10)
            if not c:
                print("channel 10 not found"); break
            st = dict(c.settings or {})
            st["auto_shorts"] = True
            st.setdefault("max_shorts", 6)
            st.setdefault("shorts_captions", True)
            c.settings = st          # reassign new dict so SQLModel marks JSON dirty
            s.add(c); s.flush()
            print("OK channel 10 ->", c.settings)
        break
    except Exception as e:
        print("attempt", attempt, "err:", type(e).__name__, str(e)[:140])
        time.sleep(1.5)
