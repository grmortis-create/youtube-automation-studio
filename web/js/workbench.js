/* ============================================================
   workbench.js — one video, fully editable.

   This is the screen the studio was missing. Before it, a video was a black
   box: you submitted a topic and waited for a file. Here the video is open on
   the bench — every scene, every picture, every field — and each part can be
   changed by hand or handed to the AI, one piece at a time.
   ============================================================ */
'use strict';

const WB = {
  vid: null,
  data: null,
  saving: new Set(),
  offWs: null,
  runningStages: new Set(),
};

/* ── entry ────────────────────────────────────────────────── */
ROUTES.video = async function renderWorkbench(arg) {
  const vid = Number(arg);
  if (!vid) { go('library'); return; }
  if (WB.offWs) { WB.offWs(); WB.offWs = null; }
  WB.vid = vid;
  const root = clear($('#wb-root'));
  root.append(el('div', { class: 'empty' }, el('div', { class: 'empty-icon' }, '◐'), 'Opening the video…'));
  await loadChannels();
  await wbLoad();
  WB.offWs = onWs(wbOnEvent);
};

async function wbLoad() {
  try {
    WB.data = await api(`studio/${WB.vid}`);
  } catch (e) {
    clear($('#wb-root')).append(
      el('div', { class: 'empty' },
        el('div', { class: 'empty-icon' }, '⚠'),
        el('div', { class: 'empty-title' }, 'Could not open this video'),
        el('div', {}, e.message),
        el('button', { class: 'btn', onclick: () => go('library') }, 'Back to the library')));
    return;
  }
  wbRender();
}

/* Live events refresh the bench so a finished render appears without a reload. */
function wbOnEvent(msg) {
  const job = msg.job || msg.data;
  const touchesUs = (job && job.video_id === WB.vid) || (msg.entity === 'video' && msg.data?.id === WB.vid);
  if (!touchesUs) return;
  if (msg.type === 'log' && msg.stage) {
    wbLogLine(msg);
    if (msg.level === 'success' || msg.level === 'error') {
      WB.runningStages.delete(msg.stage);
      wbPaintStages();
    } else {
      WB.runningStages.add(msg.stage);
      wbPaintStages();
    }
  }
  if (job && job.status && job.status !== 'running' && job.status !== 'queued') {
    WB.runningStages.clear();
    setTimeout(wbLoad, 700);
  }
}

/* ── render ───────────────────────────────────────────────── */
function wbRender() {
  const d = WB.data;
  const v = d.video;
  const root = clear($('#wb-root'));

  root.append(
    wbHeader(v, d),
    wbBuildBar(d.stages),
    el('div', { class: 'grid', style: 'grid-template-columns:minmax(0,1fr) 340px;gap:22px;align-items:start;margin-top:22px', id: 'wb-grid' },
      el('div', { style: 'min-width:0' }, wbLeft(d)),
      el('div', { class: 'col', style: 'position:sticky;top:16px' }, wbRight(d)),
    ),
  );
  if (window.matchMedia('(max-width: 1150px)').matches) {
    $('#wb-grid').style.gridTemplateColumns = 'minmax(0,1fr)';
    $('#wb-grid').querySelector('div:last-child').style.position = 'static';
  }
}

function wbHeader(v, d) {
  const title = el('input', {
    class: 'input', value: v.title || '', placeholder: 'Untitled video',
    style: 'font-size:21px;font-weight:650;letter-spacing:-.02em;padding:11px 14px',
    onchange: (e) => wbPatch({ title: e.target.value }),
  });

  return el('div', {},
    el('div', { class: 'row', style: 'margin-bottom:14px' },
      el('button', { class: 'btn btn-ghost btn-sm', onclick: () => go('library') }, '← Library'),
      statePill(v.status),
      el('span', { class: 'pill' }, v.fmt === 'short' ? '▯ Short' : '▭ Long-form'),
      d.channel ? el('span', { class: 'pill' }, `▤ ${d.channel.name}`) : null,
      v.duration_sec ? el('span', { class: 'pill' }, `⏱ ${fmtDur(v.duration_sec)}`) : null,
      el('div', { class: 'spacer' }),
      el('button', {
        class: 'btn btn-ai btn-sm',
        onclick: (e) => withAI(e.currentTarget, wbTitleIdeas),
      }, '✦ Title ideas'),
      el('button', {
        class: 'btn btn-primary', onclick: wbBuildRest,
      }, d.stages.every((s) => s.done || s.optional) ? '↻ Rebuild' : 'Build the rest →'),
      el('button', {
        class: 'btn btn-ghost btn-sm', title: 'Delete this video', onclick: wbDelete,
      }, '🗑'),
    ),
    title,
    el('div', { class: 'row', style: 'margin-top:8px' },
      el('span', { class: 'tiny muted' }, `Topic: ${v.topic || '—'}`),
      d.script?.model_used ? el('span', { class: 'tiny muted' }, `· written by ${d.script.model_used}`) : null,
      d.script?.word_count ? el('span', { class: 'tiny muted' }, `· ${fmtNum(d.script.word_count)} words`) : null,
    ),
  );
}

/* ── build bar ────────────────────────────────────────────── */
const STAGE_HELP = {
  script: 'Research and write the script',
  voice: 'Narrate every line',
  song: 'Compose and sing the song',
  assets: 'Draw a picture for every scene',
  assemble: 'Cut it together with captions and music',
  thumbnail: 'Make the click image',
  shorts: 'Cut vertical Shorts from it',
  upload: 'Send it to YouTube',
};

function wbBuildBar(stages) {
  return el('div', { class: 'buildbar', id: 'wb-stages' }, stages.map(wbStepNode));
}

function wbStepNode(st) {
  const running = WB.runningStages.has(st.name);
  const cls = running ? 'running' : st.done ? 'done' : '';
  const icon = running ? '◐' : st.done ? '✓' : '○';
  const state = running ? 'running' : st.done ? 'done' : st.optional ? 'optional' : 'not yet';
  return el('button', {
    class: `step ${cls}`, dataset: { stage: st.name },
    title: `${STAGE_HELP[st.name] || st.name} — click to run just this step`,
    onclick: () => wbRunStage(st.name),
  },
    el('div', { class: 'step-top' },
      el('span', { class: 'step-icon' }, icon),
      el('span', { class: 'step-name' }, st.name)),
    el('span', { class: 'step-state' }, state));
}

function wbPaintStages() {
  const host = $('#wb-stages');
  if (!host || !WB.data) return;
  clear(host).append(WB.data.stages.map(wbStepNode));
}

/* ── left column: the storyboard ──────────────────────────── */
function wbLeft(d) {
  const box = el('div', { class: 'col' });

  /* A short-format video renders straight to short_path and has no video_path,
     so play whichever render actually exists rather than assuming the long one. */
  const isShort = d.video.fmt === 'short';
  const main = isShort ? (d.media.short || d.media.video) : (d.media.video || d.media.short);
  if (main) {
    box.append(el('div', { class: 'card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-title' }, isShort ? 'The Short' : 'The video'),
        el('div', { class: 'spacer' }),
        (!isShort && d.media.short)
          ? el('button', { class: 'btn btn-sm', onclick: () => wbPlay(d.media.short, 'Short') }, '▯ Short')
          : null,
        el('a', { class: 'btn btn-sm', href: main, download: '' }, '↓ Download')),
      el('video', {
        src: main, controls: true, preload: 'metadata',
        poster: d.media.thumbnail || '',
        style: `width:100%;border-radius:10px;background:#000;max-height:52vh${isShort ? ';max-width:300px;margin:0 auto;display:block' : ''}`,
      })));
  }

  box.append(el('div', { class: 'row', style: 'margin-top:4px' },
    el('div', { class: 'card-title' }, `Storyboard`),
    el('span', { class: 'tiny muted' }, `${d.scenes.length} scene${d.scenes.length === 1 ? '' : 's'}`),
    el('div', { class: 'spacer' }),
    el('button', {
      class: 'btn btn-ai btn-sm',
      title: 'Rewrite every image prompt so the whole video shares one look',
      onclick: (e) => withAI(e.currentTarget, wbRelook),
    }, '✦ Unify the look'),
    el('button', { class: 'btn btn-sm', onclick: wbAddScene }, '+ Scene'),
  ));

  if (!d.scenes.length) {
    box.append(el('div', { class: 'card' }, el('div', { class: 'empty' },
      el('div', { class: 'empty-icon' }, '✎'),
      el('div', { class: 'empty-title' }, 'No script yet'),
      el('div', { class: 'small' }, 'Run the script step and the scenes appear here, ready to edit.'),
      el('button', { class: 'btn btn-primary', style: 'margin-top:10px', onclick: () => wbRunStage('script') }, 'Write the script'))));
  } else {
    box.append(el('div', { id: 'wb-scenes' }, d.scenes.map((s) => wbScene(s, d))));
  }

  box.append(el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-title' }, 'Activity'),
      el('div', { class: 'spacer' }),
      el('span', { class: 'tiny muted' }, 'live')),
    el('div', { class: 'log', id: 'wb-log' },
      el('div', { class: 'log-line muted' }, el('span', { class: 'log-msg' }, 'Waiting for the next step…')))));

  return box;
}

function wbScene(s, d) {
  const vertical = d.video.fmt === 'short';
  const first = s.media[0];

  const frame = el('div', { class: 'scene-frame' },
    first
      ? (first.kind === 'clip'
          ? el('video', { src: first.url, muted: true, loop: true, playsinline: true,
                          onmouseenter: (e) => e.target.play(), onmouseleave: (e) => e.target.pause() })
          : el('img', { src: first.url, alt: s.heading, loading: 'lazy' }))
      : el('span', {}, 'no picture yet'),
    el('span', { class: 'scene-num' }, String(s.index + 1)),
    first ? el('span', { class: 'frame-badge' }, first.provider || first.kind) : null);

  const text = el('textarea', {
    class: 'scene-text', rows: 3, value: s.narration,
    placeholder: 'What the narrator says in this scene…',
    onchange: (e) => wbPatchScene(s.index, { narration: e.target.value }),
  });
  text.value = s.narration;

  return el('div', { class: `scene ${vertical ? 'vertical' : ''}`, dataset: { index: s.index } },
    el('div', { class: 'scene-visual' },
      frame,
      el('div', { class: 'row', style: 'gap:6px' },
        el('button', {
          class: 'btn btn-sm', style: 'flex:1',
          title: 'Draw this picture again',
          onclick: (e) => wbRegenImage(s.index, e.currentTarget),
        }, '↻ Redraw'),
        el('button', {
          class: 'btn btn-sm', title: 'Change what this picture shows',
          onclick: () => wbEditPrompt(s),
        }, '✎')),
      s.audio ? el('audio', { class: 'scene-audio', src: s.audio, controls: true, preload: 'none' }) : null,
    ),
    el('div', { class: 'scene-body' },
      el('div', { class: 'scene-head' },
        el('input', {
          class: 'scene-heading', value: s.heading,
          onchange: (e) => wbPatchScene(s.index, { heading: e.target.value }),
        }),
        s.seconds ? el('span', { class: 'tiny muted nowrap' }, `${Math.round(s.seconds)}s`) : null,
        el('button', {
          class: 'btn btn-ghost btn-sm', title: 'Delete this scene',
          onclick: () => wbDeleteScene(s.index),
        }, '✕')),
      text,
      el('div', { class: 'scene-tools' },
        el('button', {
          class: 'btn btn-ai btn-sm',
          onclick: (e) => withAI(e.currentTarget, () => wbRewriteScene(s.index, text)),
        }, '✦ Rewrite'),
        el('button', {
          class: 'btn btn-sm',
          onclick: (e) => withAI(e.currentTarget, () => wbRewriteScene(s.index, text, 'Make it shorter and punchier. Cut every word that does not earn its place.')),
        }, 'Tighten'),
        el('span', { class: 'scene-prompt truncate', title: s.visual_prompt },
          s.visual_prompt ? `🎨 ${s.visual_prompt}` : ''),
      )),
  );
}

/* ── right column: packaging ──────────────────────────────── */
function wbRight(d) {
  const v = d.video;
  const out = [];

  /* Thumbnail */
  out.push(el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-title' }, 'Thumbnail'),
      el('div', { class: 'spacer' }),
      el('button', {
        class: 'btn btn-ai btn-sm',
        onclick: (e) => withAI(e.currentTarget, wbThumbIdeas),
      }, '✦ Ideas')),
    el('div', {
      style: 'aspect-ratio:16/9;border-radius:10px;overflow:hidden;background:var(--surface-sunk);display:grid;place-items:center;color:var(--ink-3);font-size:13px',
    }, d.media.thumbnail
        ? el('img', { src: d.media.thumbnail + '?t=' + Date.now(), style: 'width:100%;height:100%;object-fit:cover' })
        : 'no thumbnail yet'),
    el('div', { class: 'row', style: 'margin-top:10px' },
      el('button', { class: 'btn btn-sm', style: 'flex:1', onclick: () => wbRunStage('thumbnail') }, '↻ Redo'),
      el('button', { class: 'btn btn-sm', onclick: () => wbEditThumb(v) }, '✎ Text')),
    (v.meta || {}).thumbnail_text
      ? el('div', { class: 'tiny muted', style: 'margin-top:8px' }, `Overlay: “${v.meta.thumbnail_text}”`) : null,
  ));

  /* Description */
  const desc = el('textarea', {
    class: 'textarea', rows: 7, placeholder: 'The description viewers read under the video…',
    onchange: (e) => wbPatch({ description: e.target.value }),
  });
  desc.value = v.description || '';
  out.push(el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-title' }, 'Description'),
      el('div', { class: 'spacer' }),
      el('button', {
        class: 'btn btn-ai btn-sm',
        onclick: (e) => withAI(e.currentTarget, () => wbWriteDescription(desc)),
      }, '✦ Write it')),
    desc));

  /* Tags */
  const tagBox = el('div', { class: 'row', style: 'gap:6px', id: 'wb-tags' });
  wbPaintTags(tagBox, v.tags || []);
  out.push(el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-title' }, 'Tags'),
      el('div', { class: 'spacer' }),
      el('button', {
        class: 'btn btn-ai btn-sm',
        onclick: (e) => withAI(e.currentTarget, () => wbWriteTags(tagBox)),
      }, '✦ Suggest')),
    tagBox,
    el('input', {
      class: 'input', style: 'margin-top:10px', placeholder: 'Add a tag and press Enter',
      onkeydown: (e) => {
        if (e.key !== 'Enter' || !e.target.value.trim()) return;
        e.preventDefault();
        const tags = [...(WB.data.video.tags || []), e.target.value.trim()];
        e.target.value = '';
        wbPatch({ tags }).then(() => wbPaintTags(tagBox, tags));
      },
    })));

  /* Publishing */
  out.push(el('div', { class: 'card' },
    el('div', { class: 'card-head' }, el('div', { class: 'card-title' }, 'Publishing')),
    el('div', { class: 'field' },
      el('label', { class: 'label' }, 'Visibility on YouTube'),
      el('select', {
        class: 'select', onchange: (e) => wbPatch({ privacy: e.target.value }),
      }, ['private', 'unlisted', 'public'].map((p) =>
        el('option', { value: p, selected: v.privacy === p }, p)))),
    el('div', { class: 'row', style: 'margin-top:12px' },
      v.fmt === 'short' ? null : el('button', {
        class: 'btn btn-sm', style: 'flex:1',
        onclick: () => wbRunStage('shorts'),
      }, '▯ Cut Shorts'),
      el('button', {
        class: 'btn btn-primary btn-sm', style: 'flex:1',
        disabled: !d.media.video,
        onclick: wbUpload,
      }, '↑ Upload')),
    el('div', { class: 'tiny muted', style: 'margin-top:9px' },
      'Nothing leaves this machine until you press Upload.'),
  ));

  return out;
}

function wbPaintTags(box, tags) {
  clear(box);
  if (!tags.length) { box.append(el('span', { class: 'tiny muted' }, 'No tags yet.')); return; }
  tags.forEach((t, i) => box.append(el('button', {
    class: 'pill', title: 'Remove',
    onclick: () => {
      const next = tags.filter((_, j) => j !== i);
      wbPatch({ tags: next }).then(() => wbPaintTags(box, next));
    },
  }, `${t} ✕`)));
}

/* ── writes ───────────────────────────────────────────────── */
async function wbPatch(fields) {
  try {
    await api(`studio/${WB.vid}`, { method: 'PATCH', body: fields });
    Object.assign(WB.data.video, fields);
    toast('Saved', 'good', 1600);
  } catch (e) {
    toast(`Could not save: ${e.message}`, 'critical');
  }
}

async function wbPatchScene(index, fields) {
  try {
    await api(`studio/${WB.vid}/scenes/${index}`, { method: 'PATCH', body: fields });
    Object.assign(WB.data.scenes[index], fields);
    toast(`Scene ${index + 1} saved`, 'good', 1600);
  } catch (e) {
    toast(`Could not save the scene: ${e.message}`, 'critical');
  }
}

function wbDelete() {
  const v = WB.data.video;
  const wipe = el('input', { type: 'checkbox' });
  openModal('Delete this video?', el('div', { class: 'col' },
    el('div', {}, `“${v.title || v.topic || 'Untitled'}” and its script, scenes and images `
      + 'will be removed from the studio.'),
    el('label', { class: 'check' }, wipe, 'Also erase the rendered files from disk'),
    el('div', { class: 'small muted' },
      'Its job history and any insight it produced are kept — they outlive the video.'),
  ), {
    footer: frag(
      el('button', { class: 'btn', onclick: closeModal }, 'Keep it'),
      el('button', {
        class: 'btn btn-danger',
        onclick: async () => {
          closeModal();
          try {
            await api(`videos/${WB.vid}`, { method: 'DELETE', query: { files: wipe.checked } });
            toast('Deleted', 'good');
            go('library');
          } catch (e) { toast(`Could not delete: ${e.message}`, 'critical'); }
        },
      }, 'Delete'),
    ),
  });
}

async function wbAddScene() {
  await api(`studio/${WB.vid}/scenes`, { method: 'POST', body: { heading: 'New scene', narration: '' } });
  await wbLoad();
}

async function wbDeleteScene(index) {
  if (!confirm(`Delete scene ${index + 1}? The words and its picture go with it.`)) return;
  await api(`studio/${WB.vid}/scenes/${index}`, { method: 'DELETE' });
  await wbLoad();
}

/* ── running stages ───────────────────────────────────────── */
async function wbRunStage(name) {
  try {
    WB.runningStages.add(name);
    wbPaintStages();
    const { job_id } = await api(`studio/${WB.vid}/run`, { method: 'POST', body: { only: [name] } });
    toast(`Running ${name}…`, 'accent');
    await watchJob(job_id, { onLog: wbLogLine });
    toast(`${name} finished`, 'good');
  } catch (e) {
    toast(`${name} failed: ${e.message}`, 'critical', 8000);
  } finally {
    WB.runningStages.delete(name);
    await wbLoad();
  }
}

async function wbBuildRest() {
  const next = (WB.data.stages.find((s) => !s.done && !s.optional) || {}).name;
  const body = next ? { resume: true } : {};
  try {
    const { job_id } = await api(`studio/${WB.vid}/run`, { method: 'POST', body });
    toast(next ? `Building from ${next}…` : 'Rebuilding…', 'accent');
    await watchJob(job_id, { onLog: wbLogLine });
    toast('Build finished', 'good');
  } catch (e) {
    toast(`Build failed: ${e.message}`, 'critical', 8000);
  } finally {
    await wbLoad();
  }
}

async function wbRegenImage(index, button) {
  const old = button.textContent;
  button.textContent = '◐ Drawing';
  button.disabled = true;
  try {
    const { job_id } = await api(`studio/${WB.vid}/scenes/${index}/image`, {
      method: 'POST', body: { replace: true },
    });
    await watchJob(job_id, { onLog: wbLogLine });
    await wbLoad();
    toast(`Scene ${index + 1} redrawn`, 'good');
  } catch (e) {
    toast(`Could not redraw: ${e.message}`, 'critical', 7000);
    button.textContent = old;
    button.disabled = false;
  }
}

async function wbUpload() {
  if (!confirm('Upload this video to YouTube now?\n\nIt goes up as "'
      + (WB.data.video.privacy || 'private') + '".')) return;
  try {
    const r = await api(`videos/${WB.vid}/upload`, {
      method: 'POST', body: { privacy: WB.data.video.privacy, publish_short: false },
    });
    toast(`Uploading (job #${r.job_id})…`, 'accent');
    await watchJob(r.job_id, { onLog: wbLogLine });
    await wbLoad();
  } catch (e) {
    toast(`Upload failed: ${e.message}`, 'critical', 9000);
  }
}

/* ── AI actions ───────────────────────────────────────────── */
async function wbTitleIdeas() {
  const { titles } = await api(`ai/titles/${WB.vid}`, { method: 'POST', query: { n: 6 } });
  openModal('Pick a title', el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'Each one takes a different angle on the same video.'),
    ...titles.map((t) => el('button', {
      class: 'option',
      onclick: async () => {
        closeModal();
        await wbPatch({ title: t });
        wbRender();
      },
    }, el('div', {}, el('div', { class: 'option-main' }, t),
        el('div', { class: 'option-why' }, `${t.length} characters`)),
       el('span', { class: 'option-pick' }, 'use →'))),
  ));
}

async function wbThumbIdeas() {
  const { ideas } = await api(`ai/thumbnail-ideas/${WB.vid}`, { method: 'POST' });
  openModal('Thumbnail concepts', el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'Choosing one sets the prompt and the overlay words, then redraws it.'),
    ...ideas.map((i) => el('button', {
      class: 'option',
      onclick: async () => {
        closeModal();
        const { job_id } = await api(`studio/${WB.vid}/thumbnail`, {
          method: 'POST', body: { text: i.text, prompt: i.prompt },
        });
        toast('Making the thumbnail…', 'accent');
        await watchJob(job_id, { onLog: wbLogLine }).catch((e) => toast(e.message, 'critical'));
        await wbLoad();
      },
    }, el('div', {},
        el('div', { class: 'option-main' }, i.text ? `“${i.text}”` : '(no overlay text)'),
        el('div', { class: 'option-why' }, i.prompt),
        i.why ? el('div', { class: 'option-why' }, `Why: ${i.why}`) : null),
       el('span', { class: 'option-pick' }, 'use →'))),
  ), { wide: true });
}

async function wbWriteDescription(box) {
  const r = await api(`ai/description/${WB.vid}`, { method: 'POST' });
  box.value = r.description;
  await wbPatch({ description: r.description });
}

async function wbWriteTags(box) {
  const r = await api(`ai/tags/${WB.vid}`, { method: 'POST' });
  const tags = r.tags || [];
  await wbPatch({ tags });
  wbPaintTags(box, tags);
}

async function wbRewriteScene(index, textarea, instruction) {
  const current = textarea.value;
  if (!current.trim()) { toast('Write something first, then ask for a rewrite.', 'warning'); return; }
  const ask = instruction || prompt('How should this scene change?',
    'Make it more vivid and concrete. Keep it the same length.');
  if (!ask) return;
  const r = await api('ai/rewrite', {
    method: 'POST', body: { text: current, instruction: ask, video_id: WB.vid },
  });
  textarea.value = r.text;
  await wbPatchScene(index, { narration: r.text });
}

async function wbRelook() {
  const r = await api(`ai/visual-prompts/${WB.vid}`, { method: 'POST', query: { apply: true } });
  toast(`Rewrote ${r.prompts.length} image prompts — redraw the scenes to see them`, 'good', 6000);
  await wbLoad();
}

/* ── small dialogs ────────────────────────────────────────── */
function wbEditPrompt(s) {
  const box = el('textarea', { class: 'textarea', rows: 4, placeholder: 'What should this picture show?' });
  box.value = s.visual_prompt || '';
  openModal(`Scene ${s.index + 1} — the picture`, el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'Describe one concrete subject in one frame. Abstract ideas make muddy pictures.'),
    box,
  ), {
    footer: frag(
      el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
      el('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          closeModal();
          await api(`studio/${WB.vid}/scenes/${s.index}/image`, {
            method: 'POST', body: { prompt: box.value, replace: true },
          }).then(async ({ job_id }) => {
            toast('Drawing…', 'accent');
            await watchJob(job_id, { onLog: wbLogLine }).catch((e) => toast(e.message, 'critical'));
            await wbLoad();
          });
        },
      }, 'Save and redraw'),
    ),
  });
}

function wbEditThumb(v) {
  const text = el('input', { class: 'input', maxlength: 40, value: (v.meta || {}).thumbnail_text || '' });
  const promptBox = el('textarea', { class: 'textarea', rows: 3 });
  promptBox.value = (v.meta || {}).thumbnail_prompt || '';
  openModal('Thumbnail', el('div', { class: 'col' },
    el('div', { class: 'field' },
      el('label', { class: 'label' }, 'Overlay words (0–3)'),
      text,
      el('span', { class: 'hint' }, 'They must add news the title does not already give away.')),
    el('div', { class: 'field' },
      el('label', { class: 'label' }, 'What the picture shows'),
      promptBox),
  ), {
    footer: frag(
      el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
      el('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          closeModal();
          const { job_id } = await api(`studio/${WB.vid}/thumbnail`, {
            method: 'POST', body: { text: text.value, prompt: promptBox.value },
          });
          toast('Making the thumbnail…', 'accent');
          await watchJob(job_id, { onLog: wbLogLine }).catch((e) => toast(e.message, 'critical'));
          await wbLoad();
        },
      }, 'Redraw'),
    ),
  });
}

function wbPlay(src, label) {
  openModal(label, el('video', {
    src, controls: true, autoplay: true,
    style: 'width:100%;max-height:70vh;border-radius:10px;background:#000',
  }), { wide: true });
}

/* ── the log ──────────────────────────────────────────────── */
function wbLogLine(msg) {
  const box = $('#wb-log');
  if (!box) return;
  if (box.dataset.fresh !== '1') { clear(box); box.dataset.fresh = '1'; }
  box.append(el('div', { class: `log-line ${msg.level || 'info'}` },
    el('span', { class: 'log-stage' }, msg.stage || ''),
    el('span', { class: 'log-msg' }, msg.message || '')));
  while (box.children.length > 200) box.firstChild.remove();
  box.scrollTop = box.scrollHeight;
}
