"""The studio co-pilot — an AI that operates the studio instead of describing it.

A chat box that only gives advice would be a worse version of the buttons around
it. This one is given the studio's own verbs as tools, so "make a video about
deep-sea mysteries, but keep the hook short" becomes real rows and real jobs.

How it works, and why it is built this way
------------------------------------------
Tool calling is done over a plain JSON protocol rather than any one vendor's
function-calling schema, because the studio deliberately runs on whichever
backend is alive — Groq today, Gemini or a local Ollama tomorrow. A JSON contract
every model can honour keeps the co-pilot working across the whole provider
chain instead of only the primary.

Each turn: the model answers with ``{"say": ..., "actions": [...]}``. The actions
run, their results are appended to the transcript, and the model gets another
turn to react — up to :data:`MAX_ROUNDS`, so a confused model cannot loop forever.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from sqlmodel import select

from ..config import DATA_DIR
from ..db import session_scope
from ..models import Channel, JobType, Script, Video, VideoStatus
from ..providers import llm

log = logging.getLogger("copilot")

CHAT_DIR = DATA_DIR / "copilot"
CHAT_DIR.mkdir(parents=True, exist_ok=True)

MAX_ROUNDS = 4          # model turns per user message
MAX_HISTORY = 24        # messages kept per conversation


class CopilotError(RuntimeError):
    pass


# ── tools ─────────────────────────────────────────────────────────────────
# Each entry: name -> (description, {arg: "type — what it means"}, handler)
def _t_list_channels() -> Any:
    with session_scope() as s:
        return [{"id": c.id, "name": c.name, "niche": c.niche, "kind": c.kind,
                 "status": c.status} for c in s.exec(select(Channel)).all()]


def _t_list_videos(status: str = "", limit: int = 15) -> Any:
    with session_scope() as s:
        rows = s.exec(select(Video).order_by(Video.id.desc())).all()
    out = []
    for v in rows:
        if status and v.status != status:
            continue
        out.append({"id": v.id, "title": v.title or v.topic, "status": v.status,
                    "fmt": v.fmt, "channel_id": v.channel_id})
        if len(out) >= max(1, min(int(limit), 50)):
            break
    return out


def _t_open_video(video_id: int) -> Any:
    with session_scope() as s:
        v = s.get(Video, int(video_id))
        if not v:
            raise CopilotError(f"video {video_id} does not exist")
        sc = s.exec(select(Script).where(Script.video_id == v.id)
                    .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        return {
            "id": v.id, "title": v.title, "topic": v.topic, "status": v.status,
            "fmt": v.fmt, "channel_id": v.channel_id, "tags": v.tags,
            "description": (v.description or "")[:400],
            "has_render": bool(v.video_path), "duration_sec": round(v.duration_sec or 0),
            "scenes": ([{"index": i, "heading": x.get("heading", ""),
                         "narration": (x.get("narration", "") or "")[:220],
                         "visual_prompt": (x.get("visual_prompt", "") or "")[:160]}
                        for i, x in enumerate(sc.sections or [])] if sc else []),
        }


def _t_create_video(channel_id: int, topic: str = "", title: str = "",
                    fmt: str = "long", stop_after: str = "script") -> Any:
    from ..jobs import manager
    with session_scope() as s:
        ch = s.get(Channel, int(channel_id))
        if not ch:
            raise CopilotError(f"channel {channel_id} does not exist")
        v = Video(channel_id=int(channel_id), topic=topic or "", title=title or "",
                  fmt=fmt if fmt in ("long", "short") else "long",
                  status=VideoStatus.IDEA, meta={"publish": False, "created_by": "copilot"})
        s.add(v); s.flush(); s.refresh(v)
        vid = v.id
    jid = manager.submit(JobType.PIPELINE, title=f"Copilot: {topic or title or 'new video'}",
                         channel_id=int(channel_id), video_id=vid,
                         params={"stop_after": stop_after or None})
    return {"video_id": vid, "job_id": jid,
            "note": f"building up to '{stop_after}' — it will pause there for review"}


def _t_set_fields(video_id: int, title: str = "", description: str = "",
                  tags: Any = None, topic: str = "") -> Any:
    """Change a video's wording.

    Visibility is deliberately NOT settable here. Asked only to rewrite a title,
    a model will happily also send `privacy` because the argument exists — and a
    video silently flipped to "public" is one upload away from being published
    without anyone deciding to. Visibility stays a human choice, made in the UI.
    """
    changed = []
    with session_scope() as s:
        v = s.get(Video, int(video_id))
        if not v:
            raise CopilotError(f"video {video_id} does not exist")
        if title:
            v.title = title; changed.append("title")
        if description:
            v.description = description; changed.append("description")
        if topic:
            v.topic = topic; changed.append("topic")
        if isinstance(tags, list) and tags:
            v.tags = [str(t) for t in tags]; changed.append("tags")
        v.updated_at = datetime.utcnow()
        s.add(v)
    return {"video_id": int(video_id), "changed": changed}


def _t_edit_scene(video_id: int, index: int, narration: str = "",
                  heading: str = "", visual_prompt: str = "") -> Any:
    with session_scope() as s:
        sc = s.exec(select(Script).where(Script.video_id == int(video_id))
                    .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if not sc:
            raise CopilotError("that video has no script yet")
        secs = [dict(x) for x in (sc.sections or [])]
        i = int(index)
        if not 0 <= i < len(secs):
            raise CopilotError(f"scene {i} does not exist (there are {len(secs)})")
        if narration:
            secs[i]["narration"] = narration
        if heading:
            secs[i]["heading"] = heading
        if visual_prompt:
            secs[i]["visual_prompt"] = visual_prompt
        sc.sections = secs
        sc.full_narration = "\n\n".join(x.get("narration", "") for x in secs)
        sc.word_count = len(sc.full_narration.split())
        s.add(sc)
    return {"video_id": int(video_id), "scene": int(index), "ok": True}


def _t_run_stage(video_id: int, only: Any = None, stop_after: str = "") -> Any:
    from ..jobs import manager
    with session_scope() as s:
        v = s.get(Video, int(video_id))
        if not v:
            raise CopilotError(f"video {video_id} does not exist")
        cid, label = v.channel_id, (v.title or v.topic or f"video {video_id}")
    if isinstance(only, str):
        only = [only]
    jid = manager.submit(JobType.PIPELINE, title=f"Copilot: {label}",
                         channel_id=cid, video_id=int(video_id),
                         params={"only": only or None, "stop_after": stop_after or None})
    return {"job_id": jid, "video_id": int(video_id),
            "running": (", ".join(only) if only else f"up to {stop_after}" if stop_after
                        else "the full build")}


def _t_regen_image(video_id: int, index: int, prompt: str = "") -> Any:
    from ..jobs import manager
    if prompt:
        _t_edit_scene(video_id, index, visual_prompt=prompt)
    jid = manager.submit(JobType.SCENE_IMAGE, title=f"Scene {int(index) + 1} image",
                         video_id=int(video_id),
                         params={"index": int(index), "replace": True})
    return {"job_id": jid, "scene": int(index)}


def _t_regen_thumbnail(video_id: int, text: str = "", prompt: str = "") -> Any:
    from ..jobs import manager
    patch = {}
    if text:
        patch["thumbnail_text"] = text
    if prompt:
        patch["thumbnail_prompt"] = prompt
    with session_scope() as s:
        v = s.get(Video, int(video_id))
        if not v:
            raise CopilotError(f"video {video_id} does not exist")
        if patch:
            v.meta = {**(v.meta or {}), **patch}
            s.add(v)
        cid = v.channel_id
    jid = manager.submit(JobType.PIPELINE, title=f"Thumbnail for video {video_id}",
                         channel_id=cid, video_id=int(video_id),
                         params={"only": ["thumbnail"]})
    return {"job_id": jid}


def _t_suggest_titles(video_id: int) -> Any:
    from . import ai_assist
    return {"titles": ai_assist.titles(int(video_id))}


def _t_suggest_ideas(channel_id: int, brief: str = "") -> Any:
    from . import ai_assist
    return {"ideas": ai_assist.ideas(int(channel_id), brief=brief)}


TOOLS: dict[str, tuple[str, dict[str, str], Callable[..., Any]]] = {
    "list_channels": ("List every channel with its id and niche.", {}, _t_list_channels),
    "list_videos": ("List recent videos.",
                    {"status": "optional filter: idea|scripted|voiced|assembled|ready|published",
                     "limit": "how many, default 15"}, _t_list_videos),
    "open_video": ("Read one video in full: fields plus every scene.",
                   {"video_id": "int"}, _t_open_video),
    "create_video": ("Start a new video. It builds up to `stop_after` and then pauses.",
                     {"channel_id": "int", "topic": "what it is about",
                      "title": "optional fixed title", "fmt": "long|short",
                      "stop_after": "script|voice|assets|assemble|thumbnail — "
                                    "use 'script' unless the user asked for the whole thing"},
                     _t_create_video),
    "set_fields": ("Change a video's wording. Visibility is not settable — that is "
                   "the user's decision, made in the interface.",
                   {"video_id": "int", "title": "str", "description": "str",
                    "tags": "list of str", "topic": "str"}, _t_set_fields),
    "edit_scene": ("Rewrite one scene of the script.",
                   {"video_id": "int", "index": "0-based scene number",
                    "narration": "the spoken line", "heading": "scene label",
                    "visual_prompt": "what the picture shows"}, _t_edit_scene),
    "run_stage": ("Run the pipeline. `only` redoes named stages; `stop_after` builds "
                  "up to one and pauses.",
                  {"video_id": "int",
                   "only": "list like [\"assets\"] or [\"assemble\",\"thumbnail\"]",
                   "stop_after": "script|voice|assets|assemble|thumbnail"}, _t_run_stage),
    "regen_image": ("Redraw one scene's picture.",
                    {"video_id": "int", "index": "0-based scene number",
                     "prompt": "optional new image prompt"}, _t_regen_image),
    "regen_thumbnail": ("Rebuild the thumbnail.",
                        {"video_id": "int", "text": "0-3 words on the image",
                         "prompt": "what the background shows"}, _t_regen_thumbnail),
    "suggest_titles": ("Get title options for a video.", {"video_id": "int"},
                       _t_suggest_titles),
    "suggest_ideas": ("Get new video ideas for a channel.",
                      {"channel_id": "int", "brief": "optional steer"}, _t_suggest_ideas),
}


def _tool_manual() -> str:
    lines = []
    for name, (desc, args, _fn) in TOOLS.items():
        arg_txt = ", ".join(f"{k} ({v})" for k, v in args.items()) or "no arguments"
        lines.append(f"- {name}: {desc}\n    args: {arg_txt}")
    return "\n".join(lines)


SYSTEM = """You are the co-pilot inside a YouTube production studio. You do not \
just advise — you operate the studio by calling its tools.

You can do these things:
{manual}

Rules:
1. Reply with ONE JSON object and nothing else:
   {{"say": "what you tell the user", "actions": [{{"tool": "name", "args": {{}}}}]}}
2. "actions" may be empty when you are only answering a question.
3. Look things up before you change them. If you do not know the channel id, call
   list_channels first. Never invent an id.
4. Building a video costs real minutes. Unless the user clearly asked for a finished
   video, create it with stop_after "script" so they can read it before it is voiced.
5. Never publish, upload or make anything public unless the user says so in that turn.
6. "say" is short and plain: what you did, and what the user should look at next.
   Do not paste JSON into it, and do not describe the tools.

The studio's current state:
{state}"""


def _state_brief() -> str:
    with session_scope() as s:
        chans = [{"id": c.id, "name": c.name, "niche": c.niche}
                 for c in s.exec(select(Channel)).all()][:12]
        vids = s.exec(select(Video).order_by(Video.id.desc())).all()[:6]
        recent = [{"id": v.id, "title": (v.title or v.topic)[:60], "status": v.status}
                  for v in vids]
    return json.dumps({"channels": chans, "recent_videos": recent}, ensure_ascii=False)


# ── conversation store ────────────────────────────────────────────────────
def _chat_file(cid: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "", cid)[:64] or "default"
    return CHAT_DIR / f"{safe}.json"


def load_chat(cid: str) -> list[dict]:
    f = _chat_file(cid)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        return []


def save_chat(cid: str, messages: list[dict]) -> None:
    _chat_file(cid).write_text(
        json.dumps(messages[-MAX_HISTORY:], ensure_ascii=False, indent=1), "utf-8")


def new_chat_id() -> str:
    return uuid.uuid4().hex[:12]


# ── the turn ──────────────────────────────────────────────────────────────
def _parse(raw: str) -> dict:
    """Get the object out of whatever the model wrapped it in."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            return {"say": (raw or "").strip()[:800], "actions": []}
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return {"say": (raw or "").strip()[:800], "actions": []}
    if not isinstance(data, dict):
        return {"say": str(data)[:800], "actions": []}
    acts = data.get("actions")
    if isinstance(acts, dict):          # a model that sent one action unwrapped
        acts = [acts]
    return {"say": str(data.get("say") or "").strip(),
            "actions": [a for a in (acts or []) if isinstance(a, dict)]}


def _run_action(action: dict, emit) -> dict:
    name = str(action.get("tool") or action.get("name") or "").strip()
    args = action.get("args") if isinstance(action.get("args"), dict) else {}
    entry = TOOLS.get(name)
    if not entry:
        return {"tool": name, "ok": False,
                "error": f"no such tool '{name}' — available: {', '.join(TOOLS)}"}
    _desc, spec, fn = entry
    clean = {k: v for k, v in args.items() if k in spec}
    emit(level="info", stage="copilot", message=f"🔧 {name}({_short_args(clean)})")
    try:
        result = fn(**clean)
    except TypeError as e:
        return {"tool": name, "ok": False, "error": f"wrong arguments: {e}"}
    except Exception as e:  # noqa: BLE001 — a tool fault is a message, not a crash
        log.warning("copilot tool %s failed: %s", name, e)
        return {"tool": name, "ok": False, "error": str(e)[:300]}
    return {"tool": name, "ok": True, "result": result}


def _short_args(args: dict) -> str:
    bits = []
    for k, v in args.items():
        sv = str(v)
        bits.append(f"{k}={sv[:40] + '…' if len(sv) > 40 else sv}")
    return ", ".join(bits)


def turn(message: str, history: list[dict], emit) -> dict:
    """One user message → the model's reply plus everything it did."""
    system = SYSTEM.format(manual=_tool_manual(), state=_state_brief())
    transcript = []
    for m in history[-MAX_HISTORY:]:
        who = "USER" if m.get("role") == "user" else "YOU"
        transcript.append(f"{who}: {m.get('content', '')}")
    transcript.append(f"USER: {message}")

    performed: list[dict] = []
    seen_actions: set[str] = set()
    say = ""
    for round_no in range(MAX_ROUNDS):
        prompt = "\n\n".join(transcript) + "\n\nYOU (JSON only):"
        raw = llm.complete(system, prompt, max_tokens=1400, temperature=0.6,
                           want_json=True)
        reply = _parse(raw)
        say = reply["say"] or say
        actions = reply["actions"]
        if not actions:
            break
        # A model that repeats itself across rounds should not run the same write
        # twice; identical (tool, args) pairs in one turn are collapsed.
        results = []
        for a in actions:
            key = json.dumps([a.get("tool"), a.get("args")], sort_keys=True, default=str)
            if key in seen_actions:
                continue
            seen_actions.add(key)
            results.append(_run_action(a, emit))
        performed.extend(results)
        if round_no == MAX_ROUNDS - 1:
            break
        transcript.append(f"YOU: {json.dumps(reply, ensure_ascii=False)}")
        transcript.append("TOOL RESULTS: " + json.dumps(results, ensure_ascii=False,
                                                        default=str)[:3000])
    if not say:
        ok = [p for p in performed if p.get("ok")]
        say = (f"Done — {len(ok)} action(s) ran." if ok
               else "I could not work out what to do with that. Try naming the video "
                    "or channel you mean.")
    return {"say": say, "actions": performed, "provider": llm.last_used()}


def run_copilot_job(job_id: int, params: dict, emit, cancelled) -> dict:
    """Job handler: one co-pilot turn, streaming its tool calls to the panel."""
    message = str(params.get("message") or "").strip()
    chat_id = str(params.get("chat_id") or "default")
    if not message:
        raise CopilotError("empty message")
    history = load_chat(chat_id)
    emit(level="info", stage="copilot", message=f"💬 {message[:120]}", progress=0.1)
    out = turn(message, history, emit)
    history.append({"role": "user", "content": message,
                    "ts": datetime.utcnow().isoformat()})
    history.append({"role": "assistant", "content": out["say"],
                    "actions": out["actions"], "ts": datetime.utcnow().isoformat()})
    save_chat(chat_id, history)
    emit(level="success", stage="copilot", message=out["say"][:200], progress=1.0,
         data={"say": out["say"], "actions": out["actions"]})
    return out
