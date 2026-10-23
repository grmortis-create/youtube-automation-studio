# 🎬 YouTube Automation Studio

> A local, free-by-default factory that researches, writes, voices, illustrates, assembles, thumbnails,
> and (optionally) uploads **faceless AI YouTube long-form videos + Shorts** — with a live control panel,
> a multi-channel portfolio manager, and a closed analytics → insight → next-script learning loop.

Everything runs **on your machine**, **for free**, out of the box: procedural script writing, free
[edge-tts](https://github.com/rany2/edge-tts) narration, a local **Asset Studio / placeholder** image
backend, and a **bundled ffmpeg** (via `imageio-ffmpeg` — no system install). Plug in optional free or
paid upgrades whenever you want better quality.

---

## ✨ What it does

- **Faceless video factory.** Turns a topic (or no topic at all — autopilot invents one) into a finished
  `1920x1080` long-form video and/or a `1080x1920` vertical Short, with AI imagery, AI narration, kinetic
  burned-in captions, music ducking, and a clickable thumbnail. Zero camera, zero copyrighted footage.
- **Live control panel.** A FastAPI backend streams every pipeline event over a WebSocket so you watch
  each video being researched, written, voiced, illustrated, assembled and rendered in real time.
- **Multi-channel portfolio.** Run several channel *concepts* in parallel as experiments, score their
  health, and let the portfolio manager recommend **keep / scale / pivot / kill**.
- **Learning loop.** Pull analytics, distill them into machine- and human-readable **Insights**, and feed
  those insights back into the next script so the system gets better the more it ships.
- **Algorithm-first by design.** Every stage is driven by a researched **Viral Playbook**
  (`config/viral_playbook.json`) so videos are engineered for 2025–2026 YouTube ranking signals, not guesswork.

### 🧠 The chosen niche

The default channel is seeded from the playbook's researched recommendation:

> **What If / Hypothetical Scenarios**
>
> *Why it wins:* it uniquely maximizes clicks, retention, shares and automation-fit with the least
> operational drag — **the premise IS the hook** (driving both clicks and shares), the speculative framing
> means **nothing to fact-check**, there's **no copyright to clear**, and **no medical/financial/crime
> liability**, so it sidesteps 2026's tightening on sensitive/shock topics. It sustains **8–9/10 retention**
> via built-in mystery → stakes → resolution arcs and scores a perfect **10/10 automation fit**
> (AI imagery + TTS + kinetic captions, zero copyrighted footage). RPM is a respectable **$6–11**, and high
> view volume plus long-form mid-rolls offset the moderate RPM.

Example engineered titles: *"What If the Internet Disappeared for One Year?"*, *"What If Earth Stopped
Spinning for 5 Seconds?"*, *"What If Money Suddenly Stopped Existing?"*.

The playbook also ships hedged **alternative niches** (Psychology Facts, Dark History & Unsolved Mysteries,
Stoicism) for second channels in the portfolio.

---

## 🏗️ Architecture overview

```
                         ┌──────────────────────────────────────────────┐
                         │          FastAPI app  (app/main.py)           │
                         │   REST  /api/*     WebSocket  /ws    UI  /     │
                         └───────────────┬──────────────────────────────┘
                                         │  submit jobs
                         ┌───────────────▼──────────────┐      ┌──────────────────┐
                         │  Async Job Manager (jobs.py)  │◀────▶│  Event Bus       │
                         │  queue · progress · cancel    │ emit │  (events.py) ──▶ │──▶ WebSocket panel
                         └───────────────┬──────────────┘      └──────────────────┘
                                         │ runs
                  ┌──────────────────────▼───────────────────────┐
                  │   Pipeline Orchestrator (pipeline/*)          │
                  │   drives ordered Stages, persists Job state   │
                  └──────────────────────┬───────────────────────┘
                                         │
   ┌───────────┬───────────┬─────────────┼────────────┬─────────────┬──────────┐
   ▼           ▼           ▼             ▼            ▼             ▼          ▼
 Script  →   Voice   →   Assets   →   Assemble  →  Thumbnail  →  [Shorts]  →  Upload
 (LLM/      (edge-tts/  (Asset       (ffmpeg:     (image +      (vertical    (YouTube
 template)  pyttsx3 +   Studio /     Ken Burns,   text)         re-cut +     Data API,
            word marks) Pexels/      captions,                  loop)        optional)
                        placeholder) music duck)

      Provider abstraction (providers/*) · Viral Playbook (knowledge/*) · SQLite (db.py + models.py)
```

**Key pieces**

- **FastAPI backend** (`app/main.py`) — serves the REST API (`/api/*`), the live WebSocket (`/ws`), and the
  control-panel UI (`/`). Seeds a default *What If* channel on first run.
- **Async job manager + event bus** (`app/jobs.py`, `app/events.py`) — every long-running action is a `Job`
  (pipeline, research, analytics, learn, upload, portfolio). Stages call `emit(...)` constantly; the event
  bus fans those out to the WebSocket so the panel shows live progress, and persists them as `JobEvent` rows.
- **Provider abstraction** (`app/providers/*`) — capability registries for `llm`, `tts`, `image`, `stock`.
  `pick(capability, priority)` selects the first **available** backend following a **free/local-first**
  priority order, degrading gracefully when a key or service is missing.
- **Pipeline stages** (`app/pipeline/*`) — `Script → Voice → Assets → Assemble → Thumbnail → [Shorts] → Upload`,
  each mutating a shared `PipelineContext` (`ctx.data`) and the SQLite rows for its `Video`.
- **Knowledge / Viral Playbook** (`app/knowledge/playbook.py` + `config/viral_playbook.json`) — the single
  source of "what makes a video go viral", rendered into imperative directives the script/title/thumbnail
  generators, the research stage, and the learning loop all consume.
- **SQLite** (`app/db.py`, `app/models.py`) — one file (`data/db.sqlite`) holds Channels, Videos, Scripts,
  Assets, Jobs/Events, Insights, ResearchTopics, Analytics snapshots, and PortfolioReviews. No server needed.

---

## 🚀 Quickstart

Requires **Python 3.10** on **Windows** (uses Windows SAPI5 for the optional offline TTS fallback).

```bash
# 1. install dependencies (ffmpeg is bundled via imageio-ffmpeg — no separate install)
pip install -r requirements.txt

# 2. run the app
python -m app.main          # or:  uvicorn app.main:app --port 8099

# 3. open the studio
#    http://127.0.0.1:8099          the workbench
#    http://127.0.0.1:8099/classic  the older panel (clips, social, analytics)
```

That's it — the studio is **fully functional and free** immediately:

- ✍️ **Script** — a built-in `template` writer produces a playbook-structured script with no API key.
- 🔊 **Voice** — free **edge-tts** narration with word-level timing (falls back to offline **pyttsx3**/SAPI5).
- 🖼️ **Assets** — the local **Asset Studio** image backend, or an always-available **placeholder** generator.
- 🎞️ **Assemble / Thumbnail / Shorts** — **bundled ffmpeg** renders Ken-Burns motion, kinetic captions, a
  music bed ducked under the voice, the thumbnail, and the vertical Short.

Create a video from the panel (or `POST /api/videos`), or hit **Autopilot** to let it invent topics and
produce a batch end-to-end.

### 🔼 Optional upgrades (all opt-in)

Add keys/services in the **Settings** tab (`POST /api/settings/keys`) or via `.env`-style environment
variables. Selection is automatic — once available, a higher-priority provider is used. Nothing breaks if a
key is missing; the app emits a warning and falls back.

| Capability | Free / local upgrade | Paid-tier upgrade | How to enable |
|---|---|---|---|
| **LLM** (script/research) | **Ollama** (local, e.g. `llama3.1`) | **Gemini**, **Groq** (free tiers), OpenAI, Anthropic | Run Ollama at `ollama_url`; or set `YTA_GEMINI_API_KEY` / `YTA_GROQ_API_KEY` / `YTA_OPENAI_API_KEY` / `YTA_ANTHROPIC_API_KEY` |
| **Images** | local **ComfyUI / diffusers** real-AI images via Asset Studio | **Pexels** / **Pixabay** stock | Point `asset_studio_image_provider` at `comfyui`/`diffusers`; or set `YTA_PEXELS_API_KEY` / `YTA_PIXABAY_API_KEY` |
| **Voice** | edge-tts (default, free) | — | swap `default_voice` / `tts_priority` |

Provider priority defaults (`app/config.py`):

```yaml
llm_priority:   [ollama, gemini, groq, openai, anthropic, template]
tts_priority:   [edge, pyttsx3]
image_priority: [asset_studio, pexels, placeholder]
```

Environment variables override `config/settings.yaml`, which overrides built-in defaults. Any setting can be
overridden with `YTA_<NAME>` (e.g. `YTA_PORT=9000`); API keys use the names in the table above.

---

## 🎛️ The workbench (the main interface)

Open `http://127.0.0.1:8099` and you get a **workbench**, not a dashboard. The
difference matters: a dashboard shows you what a black box did, a workbench lets
you change it.

**Home** asks one question — *what are we making?* — writes the script, and then
**stops**. Reading words costs seconds; rendering a video costs minutes, and most
ideas die at the first read. Nothing else runs until you say so.

**The video workbench** (`#video/<id>`) opens one video with every part editable:

| Part | What you can do | The AI button |
|---|---|---|
| Title | type over it | **✦ Title ideas** — 6 angles on the same video |
| Storyboard | edit any scene's words, heading and length | **✦ Rewrite** / **Tighten** per scene |
| Pictures | redraw any single scene, or change its prompt | **✦ Unify the look** — one palette across all scenes |
| Thumbnail | set the overlay words and the image prompt | **✦ Ideas** — 3 concepts with the reasoning |
| Description | write it yourself | **✦ Write it** — with chapters and a debate prompt |
| Tags | add and remove | **✦ Suggest** — search tags plus hashtags |

A **build bar** across the top shows the seven stages. Every one is a button:
click `assets` to redraw only the pictures, `assemble` to only re-cut. Nothing
forces a full rebuild.

**The co-pilot** (`✦ Co-pilot`, or `Ctrl`/`Cmd` + `K`) is an AI with the studio's
own verbs as tools. "Give me 5 ideas for my best channel", "write a script about
a deep-sea mystery", "make the hook of the newest video shorter" — it does the
work and prints every tool it ran underneath its reply. It cannot change a
video's visibility and it cannot publish; those stay human decisions.

> The previous control panel lives on at `/classic` for the specialist tools —
> Clip Studio, social publishing, cross-platform analytics, insights and
> strategy. It is generated from the ids `web/app.js` needs; rebuild it with
> `python -m scripts.build_classic_page`.

---

## ✂️ Clips, Hunt and Live — the clipping studio

Three workbench pages turn other people's long videos, trending clips and live
streams into finished vertical shorts with researched titles and tags.

| Page | What it does |
|---|---|
| **Clips** (`#clips`) | Paste a link (YouTube video or stream VOD, Twitch/Kick VOD or clip, TikTok, X…). The studio downloads it, reads every word (local Whisper on the GPU), lets the AI pick **complete moments** (setup → payoff), frames them 9:16 with **face tracking**, cuts dead air and burns **word-by-word captions** (13 styles). Every clip card then offers ▶ watch, ✦ research titles/captions/tags per platform, ↑ post now / at the best time. |
| **Hunt** (`#hunt`) | A **theme on a schedule** ("streamers" at 09:00 and 18:00). Each run reads today's news and Google Trends for the theme, lets the AI turn it into searches and accounts, gathers candidates (YouTube Shorts, Twitch clips, Kick clips, TikTok accounts), ranks them (views per hour, engagement, reach, length, freshness, an AI relevance check), drops tragedies and other languages, keeps the best with their **creator credit** and downloads the top ones. Optionally it remixes them, queues the posts and sends the long-form agent. |
| **Live** (`#live`) | Watches Twitch / Kick / YouTube channels. It buffers the stream, reads the chat (anonymous Twitch IRC, Kick's chat socket, yt-dlp's YouTube chat reader) and measures loudness. When the last 5 seconds jump far above the stream's own normal (chat speed + reaction words like KEKW / LMAO / 💀 + volume), it cuts ~30 s before to ~12 s after the reaction and renders the vertical clip at once. "✂ Clip that!" cuts the last 45 s on demand. |

**Remix** (Hunt → ✦ Remix) makes a found clip clearly yours: a researched
package, an optional AI voice-over (a spoken hook, or the story told over the
clip, with the original sound ducked underneath), captions (skipped when the
clip already has burned-in captions — an OCR check), 9:16 framing and a
"VIA @CREATOR ON TIKTOK" credit on screen and in every caption.

**The long-form agent** (Hunt → ▣ Make long-form, or a hunt's "after each run")
plans a countdown from the chosen clips, writes and records the narration,
renders every clip at 16:9 with captions and a credit, adds bridge cards,
chapters, a thumbnail and a description with every credit, and saves a READY
video — it waits in **Publish** for your approval like any studio video.

### How it is built

* `app/vendor/clip_engine/` — the **BridgeClip** engine (MIT, © BridgeMind,
  [github.com/bridge-mind/bridgeclip](https://github.com/bridge-mind/bridgeclip),
  commit `b996820`), vendored with three changes: speech-to-text is the
  studio's local Whisper instead of OpenRouter, the clip planner prompt is
  answered by the studio's own LLM chain (Groq / Gemini / …), and Python 3.10
  shims. The paid extras (layout vision, Jev review, web research) stay off.
  It runs in a worker process (`app/services/engine_worker.py`) so **Stop**
  also kills FFmpeg. License: `app/vendor/LICENSE-bridgeclip.txt`.
* `app/services/transcribe.py` — faster-whisper `large-v3` on CUDA
  (`int8_float16`, ~1.6 GB VRAM), cached per file. CTranslate2 needs the CUDA 12
  cuBLAS/cuDNN 9 DLLs; the studio reuses the copies in ComfyUI's `torch/lib`
  (or `cuda_dll_dirs` in settings) and falls back to CPU `small` on its own.
* `smartclip.py` (engine driver), `sources.py` (yt-dlp downloads + credit
  sidecar), `metadata.py` (research-backed titles/tags), `hunter.py`,
  `remix.py`, `compiler.py`, `live.py`.
* `tools/ffmpeg/` — `ffmpeg.exe` + `ffprobe.exe` for the engine (see
  `tools/README.md`).

### Settings worth knowing

| Setting | Default | Meaning |
|---|---|---|
| `clip_engine` | `smart` | `classic` = the old blurred-fill cutter |
| `clip_caption_preset` | `pop` | pop, spotlight, impact, glow, boxed, sweep, editorial, hype, punch, neon, headline, paper, subtle |
| `remix_voiceover` / `remix_voice` | on / `en-US-AndrewMultilingualNeural` | voice-over on remixes |
| `remix_credit` | on | credit line on screen and in captions |
| `social_autopublish` | off | scheduled posts go out only when this is on |
| `live_threshold` | `3.0` | lower = more live moments |
| keys `twitch` + `twitch_secret` | — | free Twitch app: category-wide top clips for the hunter |

### Limits (October 2026)

* **Reddit is not a source**: its keyless JSON returns 403 and its RSS ends on
  13 Nov 2026. **TikTok** has no keyless search, so a hunt watches TikTok
  *accounts* (`tiktok:@name` in the hunt's keywords). Instagram and X work for
  pasted links only.
* **Twitch shows ads to anonymous viewers**; the live reader drops ad
  segments (they leave a gap) and switches to a fresh playlist when a session
  stays in ads for more than 90 s.
* yt-dlp warns that **Python 3.10** support is deprecated — plan a move to 3.11+.
* **Copyright**: reposting someone else's clip needs their permission (many
  streamers allow clips). Remixes add a voice, captions and a credit, but that
  does not replace permission, and broadcast footage (sports, TV) gets Content
  ID claims. Nothing posts without your click unless you switch on
  `social_autopublish` or a hunt's auto-post.

### API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/clips/engine` | engine status, caption styles, framing styles, Whisper device |
| `POST` | `/api/clips/fetch` | `{url, count?, ranges?, caption_preset?, layout?, pacing?, clip_request?}` → job |
| `POST` | `/api/clips/smart` | AI clips from a library source → job |
| `POST` | `/api/clips/{id}/package` | research + write titles/captions/tags per platform |
| `POST` | `/api/clips/{id}/post` | `{platforms, when: now\|best\|ISO}` |
| `GET`/`POST`/`PATCH`/`DELETE` | `/api/hunts[/{id}]` | scheduled themes |
| `POST` | `/api/hunts/{id}/run`, `/api/hunts/quick` | run now / one-off theme |
| `GET` | `/api/found` | found clips (`hunt_id`, `status`) |
| `POST` | `/api/found/remix`, `/api/compile` | remix into shorts / long-form agent |
| `GET`/`POST`/`PATCH`/`DELETE` | `/api/live[/{id}]` | watched channels |
| `POST` | `/api/live/{id}/clip` | cut the last N seconds now |

---

## 🎥 MiniMax H3 — video generation on this machine

The studio can animate a scene with an open-weights video model running on your own
GPU, instead of paying a hosted API per second. **MiniMax H3** generates 4–15
seconds at 24 fps with native stereo audio, and it is installed but **switched off**
by default.

Turn it on in **Settings → Motion**, or:

```bash
E:\comfyui-h3\run-h3.bat          # start the H3 ComfyUI on :8188
# then Settings -> Motion -> Switch on   (and "Prefer it" to use it before the cloud)
```

### Why it lives in its own ComfyUI

H3 needs ComfyUI 0.34+ for its native nodes. The ComfyUI at
`C:\Users\Administrator\ComfyUI` is 0.24 and runs the Hunyuan3D pipeline, so
updating it in place would put a working capability at risk for an experiment.
H3 therefore has its own install at `E:\comfyui-h3` with its own venv, and the
studio talks to whichever one answers on `h3_comfy_url`.

### What was installed, and why these files

The GPU here is an **RTX 2070 SUPER**: Turing (sm_75), 8 GB, with **no FP8 and no
FP4**. The official Comfy-Org package is **477 GB** across every precision, and its
smallest text encoder is a 32B model in NVFP4 — a Blackwell-only format this card
cannot execute at all. So the install follows the community low-VRAM recipe:

| File | Size | Why this one |
|---|---|---|
| `minimax_h3_fl2va_pruned_w4a8_mixed.safetensors` | 12.5 GB | 4-bit weights, 8-bit activations — Turing has INT8 tensor cores |
| `qwen3vl_4b_int8_convrot.safetensors` | 5.4 GB | 4B encoder standing in for the official 32B |
| `minimax_h3_video_vae_int8_convrot.safetensors` | 3.2 GB | video VAE |
| `mmh3-4b-ClipProj-v3-mlp.safetensors` | 0.5 GB | pairs the 4B encoder to H3 |

**21.6 GB** rather than 477 GB. Check or re-download them with:

```bash
python -m scripts.install_minimax_h3 --check
python -m scripts.install_minimax_h3            # download what is missing
```

### Limits

- **Frame size is capped at 608 x 352** (`h3_pixel_budget`). That is the size the
  8 GB recipe was tested at; larger frames start thrashing the offload path.
- **Frame counts snap to the model's 17k+5 grid**, clamped to its trained range of
  124-362 frames (about 5.2-15 s). Asking for 3 seconds gets you 5.2.
- **A clip takes minutes, not seconds** on this class of card, which is why H3 sits
  last in `ai_video_priority` until you promote it.
- The tested workflow is **video only** — the audio VAE is deliberately unwired.

### If it stops working

`GET /api/video-models/h3/check` probes the whole chain — ComfyUI reachable, the
five H3 nodes present, every weight visible on disk, the workflow converted — and
says which link is broken. It never generates anything.

The workflow ships as a ComfyUI canvas graph. `POST /prompt` needs the API format,
so convert it against a running ComfyUI (which is what makes the widget names exact):

```bash
python -m scripts.comfy_graph_to_api \
  config/comfy_workflows/minimax_h3_fl2v_8gb.json \
  config/comfy_workflows/minimax_h3_fl2v_api.json --url=http://127.0.0.1:8188
```

---

## 🩺 When the AI stops answering

Model names get retired without notice, and a studio that silently falls back to
its offline template writer looks exactly like one that is working. So:

- The **brain badge** in the top bar names the model actually answering, and turns
  amber when none is.
- `GET /api/ai/status` returns the live provider chain.
- Each backend is **probed for real** (not merely checked for a key) and reports
  why it is out — including the replacement model name when a provider names one.
- `llm.complete()` walks the **whole** priority chain: when one backend fails
  mid-run, the next takes over instead of the call failing.

If a backend says a model is retired, paste the replacement it names into
**Settings → Models**.

---

## 📺 Connecting YouTube (optional)

Upload/analytics are **off by default** and the app no-ops gracefully until you authorize. To enable:

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. **Enable APIs:** *YouTube Data API v3* **and** *YouTube Analytics API*.
3. Create an **OAuth client ID** of type **Desktop app**, download it, and save it as
   `config/client_secret.json`.
4. Authorize once:

   ```bash
   python scripts/auth_youtube.py
   ```

   This opens a browser consent flow and stores a reusable token for the upload/analytics jobs.

Check status any time via `GET /api/youtube/status`.

> 🔒 **Safety defaults.** New videos are created **`private`** (`default_privacy: "private"`), **auto-publish
> is OFF** (`auto_publish: false`), and **review is required** (`require_review: true`). The **Upload** stage
> only runs when publishing was explicitly requested *and* YouTube is authorized — otherwise it emits a clear
> "skipped" message and does nothing. Nothing goes public without your deliberate opt-in.

---

## 📈 The viral strategy (and how the app implements it)

The playbook encodes the **2025–2026 algorithm reality**, and each rule maps to a concrete part of the pipeline:

- **Session watch time & satisfaction are the top two signals** (weights `0.95` / `0.92`) — more important
  than raw clicks or subscriber count.
  → Scripts cold-open the payoff, restate the promise, and end on an open loop into the *next* episode;
  uploads are auto-added to a series playlist for suggested-to-suggested chaining.
- **Retention is engineered, not hoped for.** Hook landed by ~2.5–3s, stacked open loops, pattern interrupts
  every 30–40s, but/therefore momentum, ~160 WPM, the biggest payoff held past minute 8, outro under 10s.
  → The `script_directives()` block injects every cadence into the writer; the Voice stage paces narration
  and the Assemble stage cuts dead air, ducks music 1–2s before reveals, and varies visual cadence.
- **Comments and shares over likes** (likes are down-weighted in 2026).
  → Every long-form closes with a **two-sided debate prompt** ("Team Survive vs Team Extinct") plus a
  low-effort "request the next scenario" hook to crowdsource titles and stack comment velocity.
- **Shorts are a decoupled discovery funnel** (split from long-form recommendations in late 2025).
  → The Shorts stage builds a **seamless loop**, big animated captions, and a top-of-funnel CTA to the
  matching long-form — *not* an attempt to make Shorts virality lift long-form.
- **CTR without clickbait.** Titles front-load the keyword in the first ~45 chars; thumbnails use one focal
  subject, high contrast, and **0–3 words that add NEW info** (never duplicating the title).
  → `title_directives()` / `thumbnail_directives()` enforce this, and the Script stage sets
  `Video.meta["thumbnail_text"]` (≤3 words) and `thumbnail_prompt`.
- **First-hour velocity matters** (seed test to lookalike viewers) — so the learning loop tracks early
  retention and the system iterates the hook when a video underperforms.

See `app/knowledge/playbook.py` for the helpers (`script_directives`, `title_directives`,
`thumbnail_directives`, `research_directives`, `target_metrics`, `algorithm_weights`, `niche_top_pick`).

---

## 🧪 The multi-channel portfolio

Run channel *concepts* as experiments and let the system manage them like a fund.

- **Lifecycle:** `experimental → active → scaling` (with `paused` / `archived`). A new concept ships a
  **trial batch** (`trial_target_videos`, default 8) before it's judged.
- **Decisions** (`POST /api/portfolio/review`): each channel gets a **health score** (0–100) and a
  recommendation — **keep**, **scale** (invest more cadence/priority), **pivot** (change concept/niche/style),
  or **kill** (archive). Every decision is logged as a `PortfolioReview` with metrics and recommended actions.
- **Budget weighting:** `priority` and `cadence_per_week` let winners get more production budget while losers
  are paused or pivoted.

Browse it via `GET /api/portfolio` (sorted by health) and `GET /api/portfolio/reviews`.

---

## 🔁 The learning loop

```
   Published videos ──▶ Analytics (pull stats)
                              │
                              ▼
                        Learn (analyse) ──▶ Insights  (category · statement · recommendation · confidence · weight)
                              │                   │
                              │                   ▼
                              └──────────▶ applied to the NEXT script (Video.insights_used)
```

1. **Analytics** (`POST /api/analytics/pull`) snapshots views, retention (AVP/AVD), CTR proxies, comments,
   shares, subscribers — per video and per channel.
2. **Learn** (`POST /api/learn`) scores videos against the playbook's `target_metrics()` and distills durable,
   weighted **Insights** (hook / title / topic / length / thumbnail / timing / pacing / cta).
3. **Apply.** The next Script stage pulls active insights and weaves them into the prompt, recording which
   ones it used on `Video.insights_used` so you can attribute what's working.

You can toggle or re-weight any insight from the panel (`PATCH /api/insights/{id}`).

---

## 🧰 Feature list

- ✅ End-to-end pipeline: idea → script → voice → assets → assemble → thumbnail → (short) → (upload)
- ✅ Free/local-first provider selection with graceful fallback for every capability
- ✅ Live WebSocket control panel with per-stage progress and cancellable jobs
- ✅ Autopilot batch production (invents topics from the niche)
- ✅ Research stage that mines playbook patterns for curiosity-gap, debate-ready topic ideas
- ✅ Long-form **and** vertical Shorts from the same source video
- ✅ Kinetic burned-in karaoke captions, Ken-Burns motion, music bed ducked under the voice
- ✅ Algorithm-aware titles & thumbnails (front-loaded keyword, 0–3 word thumbnail text)
- ✅ Multi-channel portfolio with health scoring & keep/scale/pivot/kill reviews
- ✅ Analytics → Insights → next-script learning loop (YouTube Data + Analytics APIs)
- ✅ Safety-first: private default, auto-publish off, review required, upload no-ops until authorized
- ✅ Bundled ffmpeg, SQLite single-file DB, no external services required to start

### Selected API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health`, `/api/stats` | liveness & dashboard counters |
| `GET` | `/api/providers`, `/api/voices` | registered providers & selected backends |
| `GET`/`POST` | `/api/settings`, `/api/settings/keys` | read/update settings & API keys |
| `GET`/`POST`/`PATCH`/`DELETE` | `/api/channels[/{id}]` | manage channels |
| `GET`/`POST` | `/api/portfolio`, `/api/portfolio/review` | portfolio overview & review job |
| `GET`/`POST`/`DELETE` | `/api/videos[/{id}]` | list/create/inspect/delete videos |
| `POST` | `/api/videos/{id}/rerun`, `/api/videos/{id}/upload` | re-produce / upload a video |
| `GET` | `/api/videos/{id}/file?kind=video\|short\|thumbnail` | download rendered artefacts |
| `GET`/`POST`/`PATCH` | `/api/topics`, `/api/research`, `/api/topics/{id}/produce` | research topics |
| `GET`/`PATCH` | `/api/insights[/{id}]` | learned insights |
| `POST` | `/api/analytics/pull`, `/api/learn` | analytics & learning jobs |
| `GET`/`POST` | `/api/jobs[/{id}]`, `/api/jobs/{id}/cancel` | job list / events / cancel |
| `POST` | `/api/autopilot` | batch auto-production |
| `WS` | `/ws` | live event stream for the panel |

---

## 🗂️ `data/` layout

All artefacts and the database live under `data/` (created automatically):

```
data/
├── db.sqlite        # the single SQLite database (all tables)
├── outputs/         # final rendered long-form videos (.mp4)
├── assets/          # generated images / b-roll / clips
├── voices/          # narration audio (.mp3) + word-timing JSON
├── thumbnails/      # generated thumbnails (.jpg)
├── music/           # background music beds
├── research/        # research artefacts
└── logs/            # run logs

config/
├── settings.yaml          # user settings (git-ignored)   ← Settings tab writes here
├── viral_playbook.json    # the researched viral strategy
└── client_secret.json     # your Google OAuth desktop client (you add this)
```

---

## ⚠️ Safety & responsible use

- **Review before publishing.** Defaults keep everything **private** with **auto-publish off** — generated
  scripts, claims, titles and thumbnails should be reviewed by a human before they go public.
- **Respect YouTube's Terms of Service** and Community Guidelines, the API quotas, and platform policies on
  AI-generated/synthetic content disclosure where applicable.
- **Don't spam.** Ship genuinely valuable, satisfying videos at a sane cadence. The whole strategy here is
  *satisfaction-first* — and YouTube's 2025–2026 algorithm punishes low-value, misleading, or fake-engagement
  uploads. Quality compounds; spam gets buried.
- **Stay in the niche's safe lane.** The *What If* niche deliberately avoids real recent crimes,
  medical/financial advice, and copyrighted footage — keep it speculative and original.

---

*Built to run free and local first. Add keys only when you want to level up.* 🎬
