"""Create two more Claude-authored AI videos (coding tools + open-model war),
each beat locked to a real chart or a scroll of the actual source page."""
import sys, os
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
from pathlib import Path
from app.db import session_scope
from app.models import Video, Script, VideoStatus

ROOT = Path(os.getcwd())
A = ROOT / "data" / "_research_assets"
def C(rel): return str((A / rel).resolve())

def make(channel_id, title, topic, hook, sections, sources, tags, hashtags):
    rows, tot = [], 0
    for head, narr, vis in sections:
        n = len(narr.split()); tot += n
        rows.append({"heading": head, "narration": narr,
                     "seconds": max(6.0, round(n / 2.7, 1)), "words": [], "visual": vis})
    full = "\n\n".join(r["narration"] for r in rows)
    desc = hook + "\n\nSources:\n" + "\n".join("- " + s for s in sources) + \
        "\n\nSubscribe for more AI news and model deep-dives."
    with session_scope() as s:
        v = Video(channel_id=channel_id, title=title, topic=topic, fmt="long",
                  status=VideoStatus.SCRIPTED, hook=hook, description=desc, tags=tags)
        s.add(v); s.flush(); vid = v.id
        s.add(Script(video_id=vid, hook=hook, sections=rows, full_narration=full,
                     description=desc, tags=tags, hashtags=hashtags,
                     cta="Subscribe for more AI news", word_count=tot,
                     model_used="claude-opus-authored"))
    print(f"VIDEO_ID={vid} | {title[:46]} | sections={len(rows)} words={tot} ~{tot/165:.1f}min")
    return vid

# ════════════════════════════ VIDEO B ════════════════════════════
B = [
 ("The AI coding wars",
  "The AI coding tool market is now worth over ten billion dollars a year, and three names dominate it: Cursor, OpenAI's Codex, and Anthropic's Claude Code. In the last month, one of them got bought for sixty billion dollars, one got caught secretly running a Chinese model, and one quietly became the favorite of professional engineers everywhere. Let's settle which AI coding tool actually wins in 2026.",
  {"kind": "chart", "src": C("agents/morphllm_best_agents.png")}),
 ("Three very different weapons",
  "These three are not the same kind of tool. Cursor is a full A.I. code editor you live inside. Codex is OpenAI's autonomous agent that runs in your terminal and the cloud. And Claude Code is Anthropic's command-line agent that pros pipe into everything. Same goal, write your code for you, three completely different philosophies.",
  {"kind": "scroll", "url": "https://artificialanalysis.ai/agents/coding", "fallback_src": C("agents/morphllm_best_agents.png")}),
 ("Cursor: the editor everyone copied",
  "Start with Cursor. It's the A.I. editor that defined the category: over a million daily users, more than half the Fortune five hundred, and around two billion dollars in annual revenue by early 2026. Its Composer model finishes most edits in under thirty seconds, and version 2 rebuilt the whole app around running many agents in parallel.",
  {"kind": "image", "src": C("cursor/cursor20_hero.png")}),
 ("Cursor's edge — and its secret",
  "Cursor's superpower is the experience: it's the only one of the three that lets you switch between Claude, GPT, and Gemini inside a single session, with the slickest interface in the business. But it got caught with a secret. When Cursor shipped its own Composer 2 model, developers discovered it was built on top of Moonshot's Chinese open model, Kimi K2.5. Cursor confirmed it.",
  {"kind": "chart", "src": C("cursor/composer2_bench_price.png")}),
 ("The sixty-billion-dollar bombshell",
  "Then, on June sixteenth, the bombshell. SpaceX agreed to buy Cursor's maker, Anysphere, for around sixty billion dollars in an all-stock deal, the largest acquisition of a venture-backed startup on record. A three-year-old coding-tool company, worth more than most car makers. That is how high the stakes in this war have gotten.",
  {"kind": "scroll", "url": "https://www.forbes.com/sites/siladityaray/2026/06/16/spacex-will-buy-ai-coding-firm-cursor-for-60-billion/", "fallback_src": C("cursor/cursor20_agents.png")}),
 ("Codex: the autonomous one",
  "Now OpenAI's Codex. Codex is the autonomy king. It runs in a sandboxed cloud environment and, in OpenAI's own testing, worked independently for over seven hours on a single complex task, fixing its own failing tests without you touching the keyboard. Reviewers call it the only tool that truly runs without your active participation.",
  {"kind": "image", "src": C("codex/codex_hero.png")}),
 ("Codex by the numbers",
  "And it has the receipts. Running GPT 5.5, Codex scores eighty-eight point seven percent on SWE-bench Verified, and Codex on the command line tops the Terminal-Bench 2.1 leaderboard at eighty-three point four percent, the best of any shipping tool. It also does it efficiently, using roughly four times fewer tokens than Claude Code on the same task.",
  {"kind": "chart", "src": C("agents/terminalbench_og.png"), "fallback_src": C("agents/morphllm_best_agents.png")}),
 ("Codex's catch",
  "The catch? Limits. Through the spring, developers flooded OpenAI's forums complaining that Codex's five-hour rolling usage window broke long sessions, and that quotas drained shockingly fast, sometimes hitting the wall after an hour of light use. Raw power, on a short leash.",
  {"kind": "scroll", "url": "https://developers.openai.com/codex/pricing", "fallback_src": C("codex/gpt55_hero.png")}),
 ("Claude Code: the pros' choice",
  "Which brings us to Claude Code. It's terminal-first, runs Claude Opus 4.8, and plugs into anything through the Model Context Protocol, with subagents and dynamic workflows that spin up hundreds of parallel agents for codebase-scale migrations. By 2026 it had quietly become the most-used coding tool among professional engineers.",
  {"kind": "scroll", "url": "https://code.claude.com/docs/en/overview", "fallback_src": C("codex/opus48_hero.png")}),
 ("Why pros pick Claude Code",
  "Why? Quality. Claude Opus 4.8 scores eighty-eight point six on SWE-bench Verified, basically tied with GPT 5.5, but in blind tests where developers can't see which agent wrote the code, Claude Code wins about sixty-seven percent of the time on cleanliness and idiom. Anthropic now holds an estimated fifty-four percent of the enterprise coding market, more than double OpenAI's share.",
  {"kind": "chart", "src": C("codex/opus48_bench.png"), "fallback_src": C("agents/vals_swebench.png")}),
 ("Head to head",
  "So head to head. On the agentic Terminal-Bench, Codex with GPT 5.5 leads at eighty-three point four, Claude Code with Opus is right behind at seventy-nine. On SWE-bench Verified, Claude and GPT are in a dead heat near eighty-nine. And Cursor? It posts no public benchmark scores at all, betting entirely on experience over numbers.",
  {"kind": "scroll", "url": "https://www.tbench.ai/leaderboard/terminal-bench/2.1", "fallback_src": C("agents/morphllm_best_agents.png")}),
 ("What about price",
  "Price is almost identical, which tells you how commoditized this got. All three start at twenty dollars a month and climb to two hundred for power users, Cursor on its own tiers, Codex bundled into ChatGPT, Claude Code through Claude's Max plans. At the entry level, you're really choosing a philosophy, not a price.",
  {"kind": "scroll", "url": "https://cursor.com/pricing", "fallback_src": C("agents/morphllm_swebench_pro.png")}),
 ("The verdict",
  "So the verdict for 2026. Pick Cursor if you want the best editor experience and the freedom to switch models mid-task. Pick Codex if you want a tool that disappears for seven hours and comes back with the job done. Pick Claude Code if you want the cleanest, deepest code and you live in the terminal. And honestly? Most serious teams now run two, or all three, together.",
  {"kind": "chart", "src": C("agents/morphllm_best_agents.png")}),
 ("Your move",
  "That's the AI coding war as it stands. If this helped, subscribe for more AI breakdowns, and tell me in the comments which one you actually use, and which matchup I should run next: GLM versus Kimi, or Gemini versus Claude. See you in the next one.",
  {"kind": "image", "src": C("cursor/cursor20_agents.png")}),
]

# ════════════════════════════ VIDEO C ════════════════════════════
Cv = [
 ("The open-source AI revolt",
  "Two Chinese open-weight models just did something that wasn't supposed to be possible. GLM 5.2 and Kimi K2.6 are now beating OpenAI's GPT 5.5 on real coding benchmarks, for as little as a sixth of the price, and unlike the American frontier models, you can download both of them and run them yourself, today, for free. This is the open-source AI war.",
  {"kind": "chart", "src": C("kimi/kimi26_bench1.png")}),
 ("Why this matters now",
  "And the timing is brutal for the giants. Anthropic's best model, Fable 5, got export-suspended. OpenAI's GPT 5.6 launched locked to twenty partners. The closed frontier slammed its doors shut, right as two open challengers kicked them wide open. If you want a top-tier model you can actually own, this is the fight that matters.",
  {"kind": "scroll", "url": "https://huggingface.co/blog/zai-org/glm-52-blog", "fallback_src": C("kimi/glm52_compare.png")}),
 ("In the blue corner: GLM-5.2",
  "In the blue corner, GLM 5.2, from Zhipu A.I., now branded Z dot A.I. It's a seven-hundred-forty-four-billion-parameter mixture-of-experts model with a massive one-million-token context window, released under a clean M.I.T. license with no regional limits, at one dollar forty in and four-forty out per million tokens.",
  {"kind": "scroll", "url": "https://github.com/zai-org/GLM-5", "fallback_src": C("glm/glm52_bench.png")}),
 ("GLM-5.2's numbers",
  "And it hits hard. GLM 5.2 scores sixty-two point one on SWE-bench Pro, beating GPT 5.5. Eighty-one percent on Terminal-Bench. Ninety-nine point two on the AIME math exam, and ninety-one on GPQA Diamond. Zhipu's pitch is simple: it beats GPT 5.5 on long-horizon coding for about one-sixth of the cost.",
  {"kind": "chart", "src": C("glm/glm52_bench.png"), "fallback_src": C("kimi/glm52_compare.png")}),
 ("In the red corner: Kimi K2.6",
  "In the red corner, Kimi K2.6, from Moonshot A.I. This one is a monster on paper: a full one trillion total parameters, with thirty-two billion active per token, a two-hundred-fifty-six-thousand-token context, and an open Modified-M.I.T. license. And it's even cheaper, just sixty cents in and two dollars fifty out.",
  {"kind": "scroll", "url": "https://huggingface.co/moonshotai/Kimi-K2.6", "fallback_src": C("kimi/kimi_banner.png")}),
 ("Kimi K2.6's numbers",
  "Kimi answers with eighty point two on SWE-bench Verified, ninety-six point four on AIME, ninety point five on GPQA Diamond, and a standout eighty-three on the BrowseComp agentic test. On the independent Artificial Analysis Intelligence Index, Kimi K2.6 ranks number four in the world, the single highest-scoring open model, behind only Anthropic, Google, and OpenAI.",
  {"kind": "chart", "src": C("kimi/kimi26_bench2.png"), "fallback_src": C("kimi/kimi26_bench1.png")}),
 ("Kimi is already everywhere",
  "And here's the wild part: you may already be using Kimi without knowing it. When Cursor, the sixty-billion-dollar coding tool, shipped its own Composer model, developers discovered it was built on top of Kimi K2.5. The open Chinese model is quietly powering the biggest names in Western A.I.",
  {"kind": "chart", "src": C("kimi/kimi26_agentic.png"), "fallback_src": C("kimi/kimi_banner.png")}),
 ("Head to head: coding",
  "So who wins? On coding, it splits. GLM 5.2 takes the agentic crown, beating Kimi on SWE-bench Pro, sixty-two to fifty-nine, and crushing it on Terminal-Bench, eighty-one to sixty-seven. But Kimi fires back on SWE-bench Verified, scoring eighty point two where GLM doesn't even post a number. GLM for terminal agents, Kimi for verified bug-fixing.",
  {"kind": "chart", "src": C("kimi/glm52_compare.png"), "fallback_src": C("glm/glm52_bench_lh.png")}),
 ("Head to head: brains and price",
  "On pure reasoning, GLM edges ahead, ninety-nine point two to ninety-six on AIME, ninety-one to ninety on GPQA. But on price, Kimi wins decisively: sixty cents versus a dollar forty on input, and it burns about thirty percent fewer reasoning tokens, so every task costs less. Smartest by a hair, or cheapest by a mile.",
  {"kind": "chart", "src": C("glm/aa_glm52_cost.png"), "fallback_src": C("kimi/kimi26_bench1.png")}),
 ("The agentic tie-breaker",
  "The tie-breaker is how they scale. GLM 5.2 leans on its one-million-token context to swallow entire codebases at once. Kimi counters with a three-hundred-subagent agent swarm and its own tool-use benchmarks. On a neutral twenty-two-task agent suite they finished within a whisker of each other, GLM slightly higher quality, Kimi noticeably cheaper.",
  {"kind": "chart", "src": C("kimi/glm52_longhorizon.png"), "fallback_src": C("kimi/kimi26_agentic.png")}),
 ("The real story",
  "But step back, and the real story isn't GLM versus Kimi. It's that two freely-downloadable models just matched or beat a closed American flagship on coding, for a fraction of the cost, in the same month the frontier labs locked their best models away. The gap between open and closed didn't just shrink. On coding, it basically closed.",
  {"kind": "scroll", "url": "https://artificialanalysis.ai/articles/kimi-k2-6-the-new-leading-open-weights-model", "fallback_src": C("kimi/kimi26_bench1.png")}),
 ("The verdict",
  "So the verdict. Run GLM 5.2 if you need repo-scale agentic coding, the strongest reasoning, and that one-million-token context. Run Kimi K2.6 if you want the lowest cost, the best verified coding score, and an agent swarm. But either way, the winner is you, because for the first time, the best value in A.I. is something you can download and own.",
  {"kind": "chart", "src": C("glm/glm52_hf_blog.png"), "fallback_src": C("kimi/kimi26_bench1.png")}),
 ("Your move",
  "That's GLM 5.2 versus Kimi K2.6. If you found this useful, subscribe for more open-model deep dives, and tell me in the comments which one you'd actually deploy, and what I should test next: Qwen, DeepSeek, or Llama. I'll see you in the next one.",
  {"kind": "image", "src": C("kimi/kimi_banner.png")}),
]

if __name__ == "__main__":
    make(10, "Cursor vs Codex vs Claude Code: The Best AI Coding Tool in 2026",
         "Cursor vs OpenAI Codex vs Claude Code 2026 comparison",
         "One got bought for $60B, one secretly runs a Chinese model, one became the pros' favorite — which AI coding tool actually wins?",
         B,
         ["Terminal-Bench 2.1 leaderboard: https://www.tbench.ai/leaderboard/terminal-bench/2.1",
          "SWE-bench Verified: https://llm-stats.com/benchmarks/swe-bench-verified",
          "Artificial Analysis coding agents: https://artificialanalysis.ai/agents/coding",
          "SpaceX acquires Cursor: https://www.forbes.com/sites/siladityaray/2026/06/16/spacex-will-buy-ai-coding-firm-cursor-for-60-billion/",
          "OpenAI Codex: https://developers.openai.com/codex/",
          "Claude Code docs: https://code.claude.com/docs/en/overview"],
         ["AI coding", "Cursor", "Claude Code", "OpenAI Codex", "best AI coding tool", "GPT-5.5", "Claude Opus 4.8", "AI agents 2026"],
         ["#AI", "#Cursor", "#ClaudeCode", "#Codex", "#coding"])

    make(10, "GLM-5.2 vs Kimi K2: The Open-Source AI War That's Beating GPT",
         "GLM-5.2 vs Kimi K2.6 open-weights model comparison 2026",
         "Two Chinese open models are beating GPT-5.5 on coding for 1/6th the price — and you can download both free.",
         Cv,
         ["GLM-5.2 (Z.ai blog): https://huggingface.co/blog/zai-org/glm-52-blog",
          "GLM-5 GitHub: https://github.com/zai-org/GLM-5",
          "Kimi K2.6 (Hugging Face): https://huggingface.co/moonshotai/Kimi-K2.6",
          "Artificial Analysis — Kimi K2.6: https://artificialanalysis.ai/articles/kimi-k2-6-the-new-leading-open-weights-model",
          "VentureBeat — GLM-5.2: https://venturebeat.com/technology/z-ais-open-weights-glm-5-2-beats-gpt-5-5-on-multiple-long-horizon-coding-benchmarks-for-1-6th-the-cost"],
         ["GLM-5.2", "Kimi K2", "open source AI", "open weights LLM", "Zhipu AI", "Moonshot AI", "best open model", "AI news 2026"],
         ["#AI", "#GLM", "#Kimi", "#opensource", "#LLM"])
