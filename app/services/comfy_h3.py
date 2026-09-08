"""MiniMax H3 video generation, driven through a local ComfyUI.

What this is
------------
MiniMax open-sourced H3 on 2026-08-03: a video model that generates 4–15 seconds
at 24 fps with native stereo audio. This module lets the studio use it locally,
on this machine's GPU, instead of paying a hosted API per second.

Why a second ComfyUI
--------------------
H3 needs ComfyUI 0.34+ for its native nodes. The ComfyUI at
``C:\\Users\\Administrator\\ComfyUI`` is 0.24 and runs the Hunyuan3D pipeline, so
updating it in place would put a working capability at risk for an experiment.
H3 therefore gets its own install at ``E:\\comfyui-h3`` with its own venv, and the
studio talks to whichever one is listening on ``h3_comfy_url``.

What runs on 8 GB
-----------------
The GPU here is an RTX 2070 SUPER: Turing (sm_75), 8 GB, with no FP8 and no FP4.
The official H3 package is 477 GB and its smallest text encoder is a 32B model in
NVFP4 — a Blackwell-only format that this card cannot execute at all. So the
install follows the community low-VRAM recipe instead: the diffusion model in
W4A8 (4-bit weights, 8-bit activations — Turing does have INT8 tensor cores), and
a Qwen3-VL 4B encoder with a ClipProj matrix standing in for the 32B one.

Everything here returns ``None`` rather than raising, matching the contract the
rest of ``ai_video`` follows: a video model that is down must never take the
pipeline down with it.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from ..config import CONFIG_DIR, settings

log = logging.getLogger("comfy_h3")

WORKFLOW_FILE = CONFIG_DIR / "comfy_workflows" / "minimax_h3_fl2v_api.json"

# The node's own limits, from comfy_extras/nodes_minimax_h3.py.
FPS = 24
CANVAS_MULTIPLE = 32                 # width/height must be a multiple of 32
MAX_PIXELS = 768 * 1344              # the model's pixel budget per frame
FRAME_BASE, FRAME_STEP = 5, 17       # valid frame counts are 17k + 5
TRAINED_MIN_FRAMES, TRAINED_MAX_FRAMES = 124, 362   # ~5.2s to ~15s

# What an 8 GB card can hold. The community workflow was tested at 608x352 with
# 124 frames; anything much larger starts thrashing the offload path.
SAFE_WIDTH, SAFE_HEIGHT = 608, 352
SAFE_FRAMES = 124


class H3Error(RuntimeError):
    """Raised internally; callers see None."""


# ── settings ──────────────────────────────────────────────────────────────
def base_url() -> str:
    return str(settings.get("h3_comfy_url", "http://127.0.0.1:8188")).rstrip("/")


def enabled() -> bool:
    return bool(settings.get("h3_enabled", False))


def _timeout() -> float:
    """Generation is slow on this class of card — minutes, not seconds."""
    return float(settings.get("h3_timeout_seconds", 1800))


# ── shape helpers ─────────────────────────────────────────────────────────
def snap_frames(frames: int) -> int:
    """Snap to the model's 17k+5 grid and keep it inside the trained range."""
    frames = max(FRAME_BASE, int(frames))
    k = round((frames - FRAME_BASE) / FRAME_STEP)
    snapped = FRAME_BASE + max(0, k) * FRAME_STEP
    return max(TRAINED_MIN_FRAMES, min(TRAINED_MAX_FRAMES, snapped))


def frames_for(seconds: float) -> int:
    return snap_frames(round(max(0.1, float(seconds)) * FPS))


def snap_size(width: int, height: int, *, budget: int | None = None) -> tuple[int, int]:
    """Round to the 32px canvas grid and shrink to fit the pixel budget."""
    w, h = max(32, int(width)), max(32, int(height))
    limit = budget or MAX_PIXELS
    if w * h > limit:
        scale = (limit / (w * h)) ** 0.5
        w, h = w * scale, h * scale
    grid = CANVAS_MULTIPLE
    return (max(grid, round(w / grid) * grid), max(grid, round(h / grid) * grid))


def safe_size(width: int, height: int) -> tuple[int, int]:
    """Fit the requested aspect ratio into what 8 GB actually renders."""
    budget = int(settings.get("h3_pixel_budget", SAFE_WIDTH * SAFE_HEIGHT))
    return snap_size(width, height, budget=budget)


# ── ComfyUI transport ─────────────────────────────────────────────────────
def _client(timeout: float = 60) -> httpx.Client:
    return httpx.Client(base_url=base_url(), timeout=timeout,
                        headers={"User-Agent": "YT-Automation-Studio/1.0"})


def reachable() -> tuple[bool, str]:
    """Is a ComfyUI answering, and does it have the H3 nodes and the weights?"""
    try:
        with _client(timeout=6) as c:
            r = c.get("/object_info")
            r.raise_for_status()
            info = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return False, f"ComfyUI unreachable at {base_url()} ({e})"

    missing_nodes = [n for n in ("MiniMaxH3ImageToVideo", "ModelAttentionBackend",
                                 "MiniMaxH3SigmaShift", "ClipProjApply",
                                 "SpectrumApplyMiniMaxH3") if n not in info]
    if missing_nodes:
        return False, ("ComfyUI is running but missing "
                       + ", ".join(missing_nodes)
                       + " — update ComfyUI and install the two H3 node packs")
    if not WORKFLOW_FILE.exists():
        return False, (f"no workflow at {WORKFLOW_FILE.name} — run "
                       "scripts/comfy_graph_to_api.py against the running ComfyUI")
    missing_models = _missing_models(info)
    if missing_models:
        return False, "ComfyUI cannot see: " + ", ".join(missing_models)
    return True, ""


def _missing_models(info: dict) -> list[str]:
    """Confirm every file the workflow names is actually on ComfyUI's disk."""
    try:
        workflow = json.loads(WORKFLOW_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    # class_type -> (input name, the /object_info list that should contain it)
    checks = {
        "UNETLoader": ("unet_name", ["UNETLoader", "input", "required", "unet_name"]),
        "CLIPLoader": ("clip_name", ["CLIPLoader", "input", "required", "clip_name"]),
        "VAELoader": ("vae_name", ["VAELoader", "input", "required", "vae_name"]),
    }
    missing = []
    for node in workflow.values():
        spec = checks.get(node.get("class_type"))
        if not spec:
            continue
        field, path = spec
        wanted = node.get("inputs", {}).get(field)
        if not isinstance(wanted, str):
            continue
        cur: Any = info
        for key in path:
            cur = (cur or {}).get(key) if isinstance(cur, dict) else None
        options = cur[0] if isinstance(cur, list) and cur and isinstance(cur[0], list) else []
        if options and wanted not in options:
            missing.append(wanted)
    return missing


def _upload_image(path: str) -> str | None:
    """Put a local still into ComfyUI's input folder; returns the name to reference."""
    p = Path(path)
    if not p.is_file():
        return None
    name = f"h3_{uuid.uuid4().hex[:10]}{p.suffix or '.png'}"
    try:
        with _client(timeout=120) as c:
            r = c.post("/upload/image",
                       files={"image": (name, p.read_bytes(), "image/png")},
                       data={"overwrite": "true", "type": "input"})
            r.raise_for_status()
            return (r.json() or {}).get("name", name)
    except (httpx.HTTPError, ValueError, OSError) as e:
        log.warning("h3: could not upload %s (%s)", p.name, e)
        return None


# ── graph patching ────────────────────────────────────────────────────────
def _find(workflow: dict, class_type: str) -> list[str]:
    return [nid for nid, n in workflow.items() if n.get("class_type") == class_type]


def _build_prompt(prompt: str, width: int, height: int, frames: int, seed: int,
                  first_frame: str | None, last_frame: str | None) -> dict:
    """Load the workflow and set it up for this one shot.

    The saved workflow is the tested first-and-last-frame graph. H3 also accepts
    one image or none at all, so unused LoadImage nodes are unwired and dropped
    rather than left pointing at a stale file — a dangling input makes ComfyUI
    reject the whole prompt.
    """
    workflow = json.loads(WORKFLOW_FILE.read_text("utf-8"))

    h3_nodes = _find(workflow, "MiniMaxH3ImageToVideo")
    if not h3_nodes:
        raise H3Error("the workflow has no MiniMaxH3ImageToVideo node")
    h3 = workflow[h3_nodes[0]]
    h3["inputs"].update({"prompt": prompt, "width": width, "height": height,
                         "length": frames})

    # Wire the image slots that we actually have, and remove the ones we do not.
    loaders = {}
    for slot, image in (("first_frame", first_frame), ("last_frame", last_frame)):
        link = h3["inputs"].get(slot)
        loader_id = link[0] if isinstance(link, list) and link else None
        if image and loader_id and loader_id in workflow:
            workflow[loader_id]["inputs"]["image"] = image
            loaders[slot] = loader_id
        else:
            h3["inputs"].pop(slot, None)
            if loader_id:
                loaders[slot] = None
    for slot, loader_id in loaders.items():
        if loader_id is None:
            continue
    for nid in [n for n in _find(workflow, "LoadImage")
                if n not in [v for v in loaders.values() if v]]:
        workflow.pop(nid, None)

    for nid in _find(workflow, "RandomNoise"):
        workflow[nid]["inputs"]["noise_seed"] = int(seed) & 0x7FFFFFFF
    for nid in _find(workflow, "BasicScheduler"):
        steps = int(settings.get("h3_steps", 20))
        workflow[nid]["inputs"]["steps"] = max(1, steps)
    for nid in _find(workflow, "CreateVideo"):
        workflow[nid]["inputs"]["fps"] = float(FPS)
    return workflow


# ── run ───────────────────────────────────────────────────────────────────
def _queue(workflow: dict) -> str:
    client_id = uuid.uuid4().hex
    with _client(timeout=120) as c:
        r = c.post("/prompt", json={"prompt": workflow, "client_id": client_id})
        if r.status_code >= 400:
            raise H3Error(f"ComfyUI rejected the graph: {r.text[:400]}")
        data = r.json()
    pid = data.get("prompt_id")
    if not pid:
        raise H3Error(f"ComfyUI returned no prompt_id: {str(data)[:200]}")
    return pid


def _await_result(prompt_id: str, deadline: float, on_progress=None) -> dict:
    """Poll history until the job lands. ComfyUI reports failures there too."""
    last_note = 0.0
    while time.time() < deadline:
        try:
            with _client(timeout=20) as c:
                r = c.get(f"/history/{prompt_id}")
                r.raise_for_status()
                hist = r.json() or {}
        except (httpx.HTTPError, ValueError):
            time.sleep(3)
            continue
        entry = hist.get(prompt_id)
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error" or status.get("completed") is False:
                messages = status.get("messages") or []
                raise H3Error(f"generation failed: {str(messages)[-400:]}")
            if entry.get("outputs"):
                return entry
        if on_progress and time.time() - last_note > 20:
            last_note = time.time()
            on_progress(int(deadline - time.time()))
        time.sleep(3)
    raise H3Error(f"timed out after {_timeout():.0f}s — "
                  "raise h3_timeout_seconds or lower the resolution")


def _download_output(entry: dict, out_path: str) -> str | None:
    """Pull the rendered file out of ComfyUI's output folder."""
    for node_out in (entry.get("outputs") or {}).values():
        for key in ("videos", "gifs", "images"):
            for item in node_out.get(key) or []:
                params = {"filename": item.get("filename"),
                          "subfolder": item.get("subfolder", ""),
                          "type": item.get("type", "output")}
                if not params["filename"]:
                    continue
                try:
                    with _client(timeout=300) as c:
                        r = c.get("/view", params=params)
                        r.raise_for_status()
                        data = r.content
                except httpx.HTTPError as e:
                    log.warning("h3: could not fetch %s (%s)", params["filename"], e)
                    continue
                if len(data) < 20000:
                    continue
                dest = Path(out_path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                return str(dest)
    return None


def generate(out_path: str, *, prompt: str = "", first_frame: str | None = None,
             last_frame: str | None = None, duration: float = 5.0, seed: int = 0,
             size: tuple[int, int] = (1920, 1080), on_progress=None) -> str | None:
    """Render one clip. Returns the path, or None for any reason at all.

    With no image this is text-to-video; with one it is first-frame-to-video; with
    two it interpolates between them. All three are the same H3 FL2VA graph.
    """
    if not enabled():
        return None
    ok, reason = reachable()
    if not ok:
        log.info("h3 unavailable: %s", reason)
        return None

    width, height = safe_size(*size)
    frames = frames_for(duration)
    first = _upload_image(first_frame) if first_frame else None
    last = _upload_image(last_frame) if last_frame else None

    try:
        workflow = _build_prompt(prompt, width, height, frames, seed, first, last)
        pid = _queue(workflow)
        log.info("h3: queued %s — %dx%d, %d frames (~%.1fs)",
                 pid[:8], width, height, frames, frames / FPS)
        entry = _await_result(pid, time.time() + _timeout(), on_progress)
        result = _download_output(entry, out_path)
        if result:
            log.info("h3: rendered %s", result)
        else:
            log.warning("h3: finished but produced no usable file")
        return result
    except (H3Error, OSError, ValueError) as e:
        log.warning("h3 generation failed: %s", e)
        return None


# ── the shape ai_video expects ────────────────────────────────────────────
def animate(image_path: str, out_path: str, prompt: str, duration: float,
            size: tuple[int, int]) -> str | None:
    """image -> video, as the first frame."""
    return generate(out_path, prompt=prompt, first_frame=image_path,
                    duration=duration, size=size)


def text_to_video(prompt: str, out_path: str, duration: float,
                  size: tuple[int, int]) -> str | None:
    """text -> video, no anchor image."""
    return generate(out_path, prompt=prompt, duration=duration, size=size)


def status() -> dict:
    """What the Settings panel shows."""
    ok, reason = reachable()
    return {
        "name": "minimax_h3",
        "enabled": enabled(),
        "url": base_url(),
        "ready": ok,
        "reason": reason,
        "local": True,
        "cost_per_second": 0.0,
        "workflow": str(WORKFLOW_FILE) if WORKFLOW_FILE.exists() else None,
        "resolution": list(safe_size(1920, 1080)),
        "steps": int(settings.get("h3_steps", 20)),
    }
