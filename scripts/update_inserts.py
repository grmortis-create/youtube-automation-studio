"""Patch existing authored videos (49/50/51) with custom infographic inserts:
beats now cut source -> graphic card (~4-6s) -> source. Charts are static via the
engine. Scorecard lands on the GLM-vs-Kimi verdict beat."""
import sys, os
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
from pathlib import Path
from app.db import session_scope
from app.models import Script
from sqlmodel import select

ROOT = Path(os.getcwd())
A = ROOT / "data" / "_research_assets"
def C(rel): return str((A / rel).resolve())

TOMS = ("https://www.tomshardware.com/tech-industry/artificial-intelligence/claude-fable-5-brings-"
        "mythos-to-the-masses-anthropics-next-frontier-model-is-state-of-the-art-on-nearly-all-tested-benchmarks")

# video_id -> {section_index: new_visual(shots)}
PATCHES = {
 49: {
   1: {"shots": [
        {"kind": "chart", "src": C("fable/aa_intelligence_index.png"), "w": 1.3},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "Artificial Analysis Intelligence Index", "number": "#1",
          "unit": "Claude Fable 5 — score 64.9",
          "note": "The single highest overall score on the board at launch.", "accent": "#d97757"}},
        {"kind": "chart", "src": C("fable/aa_intelligence_index.png"), "w": 1}]},
   2: {"shots": [
        {"kind": "chart", "src": C("fable/anthropic_benchmark_table.png"), "w": 1.3},
        {"kind": "card", "card": "bar", "secs": 5, "data": {
          "title": "SWE-bench Pro — agentic coding (%)",
          "rows": [["Claude Fable 5", 80.3, "#d97757", True], ["Claude Opus 4.8", 69.2, "#8aa0c0", False],
                   ["GLM-5.2", 62.1, "#8aa0c0", False], ["GPT-5.5", 58.6, "#8aa0c0", False]],
          "source": "Source: Anthropic / W&B benchmark report"}},
        {"kind": "chart", "src": C("fable/anthropic_benchmark_table.png"), "w": 1}]},
   3: {"shots": [
        {"kind": "scroll", "url": TOMS, "fallback_src": C("fable/aa_fable5_compare.png"), "w": 2},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "3 days after launch", "number": "SUSPENDED", "unit": "June 12, 2026",
          "note": "Anthropic pulled Fable 5 & Mythos 5 under a U.S. export-control directive.",
          "accent": "#ff6b6b"}}]},
 },
 50: {
   5: {"shots": [
        {"kind": "scroll", "url": "https://www.forbes.com/sites/siladityaray/2026/06/16/spacex-will-buy-ai-coding-firm-cursor-for-60-billion/",
         "fallback_src": C("cursor/cursor20_agents.png"), "w": 2},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "SpaceX acquires Cursor (Anysphere)", "number": "$60B", "unit": "all-stock deal",
          "note": "The largest acquisition of a venture-backed startup on record.", "accent": "#49b6ff"}}]},
   6: {"shots": [
        {"kind": "image", "src": C("codex/codex_hero.png"), "w": 1.3},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "OpenAI Codex — autonomy", "number": "7+ hours", "unit": "working unattended",
          "note": "Ran independently on one task, fixing its own failing tests, in OpenAI's testing.",
          "accent": "#19c37d"}},
        {"kind": "image", "src": C("codex/codex_hero.png"), "w": 1}]},
   11: {"shots": [
        {"kind": "scroll", "url": "https://www.tbench.ai/leaderboard/terminal-bench/2.1",
         "fallback_src": C("agents/morphllm_best_agents.png"), "w": 2},
        {"kind": "card", "card": "bar", "secs": 5, "data": {
          "title": "Terminal-Bench 2.1 — agentic CLI (%)",
          "rows": [["Codex + GPT-5.5", 83.4, "#19c37d", True], ["Claude Code + Opus 4.8", 78.9, "#d97757", False],
                   ["Gemini 3.1 Pro", 70.7, "#8aa0c0", False]],
          "source": "Source: tbench.ai official leaderboard"}}]},
 },
 51: {
   2: {"shots": [
        {"kind": "scroll", "url": "https://github.com/zai-org/GLM-5", "fallback_src": C("glm/glm52_bench.png"), "w": 2},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "GLM-5.2 context window", "number": "1,000,000", "unit": "tokens",
          "note": "8x most rivals — an entire codebase in a single prompt.", "accent": "#49b6ff"}}]},
   3: {"shots": [
        {"kind": "chart", "src": C("glm/glm52_bench.png"), "w": 1.3},
        {"kind": "card", "card": "bar", "secs": 5, "data": {
          "title": "SWE-bench Pro — agentic coding (%)",
          "rows": [["GLM-5.2", 62.1, "#49b6ff", True], ["Kimi K2.6", 58.6, "#8aa0c0", False],
                   ["GPT-5.5", 58.6, "#8aa0c0", False]],
          "source": "Source: Z.ai / Moonshot official benchmarks"}},
        {"kind": "chart", "src": C("glm/glm52_bench.png"), "w": 1}]},
   4: {"shots": [
        {"kind": "scroll", "url": "https://huggingface.co/moonshotai/Kimi-K2.6", "fallback_src": C("kimi/kimi_banner.png"), "w": 2},
        {"kind": "card", "card": "stat", "secs": 4.5, "data": {
          "kicker": "Kimi K2.6 scale", "number": "1 Trillion", "unit": "parameters (32B active)",
          "note": "A Mixture-of-Experts giant — and the open weights are free to download.", "accent": "#ff7a59"}}]},
   9: {"shots": [
        {"kind": "chart", "src": C("kimi/glm52_longhorizon.png"), "w": 1},
        {"kind": "card", "card": "compare", "secs": 6, "data": {
          "title": "GLM-5.2  vs  Kimi K2.7",
          "left": {"name": "GLM-5.2", "color": "#49b6ff",
                   "pros": ["1M-token context", "Best terminal-bench (81.0)", "Top open reasoning (AIME 99.2)"],
                   "cons": ["Pricier: $1.40/$4.40", "744B — heavier to self-host"]},
          "right": {"name": "Kimi K2.7", "color": "#ff7a59",
                    "pros": ["Cheapest: $0.60/$2.50", "1T params + agent swarm", "Best SWE-bench Verified (80.2)"],
                    "cons": ["256K context", "Behind on terminal-bench"]}}}]},
   11: {"shots": [
        {"kind": "card", "card": "scorecard", "secs": 8, "data": {
          "title": "Who wins at what", "subtitle": "AI coding scorecard - June 2026",
          "left": {"name": "GLM-5.2", "color": "#49b6ff"}, "right": {"name": "Kimi K2.7", "color": "#ff7a59"},
          "rows": [["Backend / APIs", 88, 80], ["Frontend / UI", 92, 76], ["Websites", 90, 77],
                   ["Game dev", 84, 80], ["Agentic / terminal", 90, 74], ["Reasoning / math", 93, 89],
                   ["Bug-fixing (verified)", 80, 86], ["Price / value", 70, 95]],
          "note": "Scores: editorial, weighted from public SWE-bench Pro, Terminal-Bench, Design Arena, AIME & pricing."}},
        {"kind": "chart", "src": C("glm/glm52_hf_blog.png"), "w": 1}]},
 },
}

for vid, patches in PATCHES.items():
    with session_scope() as s:
        row = s.exec(select(Script).where(Script.video_id == vid).order_by(Script.id.desc())).first()
        if not row:
            print(f"video {vid}: no Script row"); continue
        secs = [dict(x) for x in row.sections]
        applied = []
        for idx, vis in patches.items():
            if 0 <= idx < len(secs):
                secs[idx]["visual"] = vis
                applied.append(idx)
        row.sections = secs
        s.add(row)
    print(f"video {vid}: inserted cards at sections {applied} ({len(secs)} total)")
