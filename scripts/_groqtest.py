import sys, time
sys.path.insert(0, ".")
from app.providers import llm

p = llm.best_real_llm()
print("LLM provider:", getattr(p, "name", None))
for i in range(5):
    t = time.time()
    try:
        r = p.complete(
            "You output ONLY valid JSON.",
            "Return JSON with key n set to " + str(i) + " and key msg = one short sentence about AI news.",
            want_json=True, max_tokens=300, temperature=0.6)
        print("call %d OK   %.1fs len=%d  %s" % (i, time.time() - t, len(r), r[:70].replace(chr(10), " ")))
    except Exception as e:
        print("call %d ERR  %.1fs  %s: %s" % (i, time.time() - t, type(e).__name__, str(e)[:220]))
