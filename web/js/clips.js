/* ============================================================
   clips.js — paste a link, get the best moments as finished shorts.

   The engine finds complete moments (setup → payoff), frames them 9:16 with
   face tracking and burns layered captions. Every clip card then offers the
   three things that happen next: watch it, research its words, post it.
   Hunt and Live reuse clipCard / openPost / openPackage from here.
   ============================================================ */
'use strict';

const CLIP_ORIGIN = {
  url:    { label: 'Link',   icon: '🔗' },
  import: { label: 'Import', icon: '⇪' },
  studio: { label: 'Studio', icon: '▣' },
  live:   { label: 'Live',   icon: '●' },
  remix:  { label: 'Remix',  icon: '✦' },
  flow:   { label: 'Flow',   icon: '⇪' },
};
const PLATFORMS = [
  { id: 'youtube',   label: 'YouTube Shorts' },
  { id: 'tiktok',    label: 'TikTok' },
  { id: 'instagram', label: 'Instagram Reels' },
  { id: 'facebook',  label: 'Facebook Reels' },
];
let CLIP_TAB = 'all';
let CLIP_ENGINE = null;

ROUTES.clips = async function renderClips() {
  const host = clear($('#clips-panel'));
  host.append(el('div', { class: 'skeleton', style: 'height:180px' }));
  CLIP_ENGINE = await api('clips/engine').catch(() => null);
  const sources = await api('clips/sources').catch(() => []);
  clear(host).append(
    clipComposer(sources),
    el('div', { id: 'clips-jobs', class: 'col', style: 'margin-top:14px' }),
    el('div', { class: 'tabs', style: 'margin-top:22px' },
      [['all', 'All'], ['ready', 'Ready'], ['live', 'Live moments'], ['remix', 'Remixes'], ['draft', 'Drafts']]
        .map(([k, label]) => el('button', {
          class: `tab ${CLIP_TAB === k ? 'active' : ''}`,
          onclick: (e) => { CLIP_TAB = k; $$('.tab', e.currentTarget.parentNode).forEach((t) => t.classList.toggle('active', t === e.currentTarget)); paintClipGrid(); },
        }, label))),
    el('div', { id: 'clips-grid' }));
  clipsJobs();
  await paintClipGrid();
  if (!renderClips._bound) {
    renderClips._bound = true;
    onWs((msg) => {
      if (STATE.route !== 'clips') return;
      if (msg.type === 'job_update' || msg.type === 'job') clipsJobs();
      if (msg.type === 'entity_update' && msg.entity === 'clip') debounce(paintClipGrid, 800)();
    });
  }
};

/* ── the composer: a link, or something already in the library ───────────── */
function clipComposer(sources) {
  const eng = CLIP_ENGINE || {};
  const presets = eng.caption_presets || [];
  const d = eng.defaults || {};
  const url = el('input', { class: 'composer-input', style: 'min-height:auto', id: 'clip-url',
    placeholder: 'Paste a link — YouTube video or stream VOD, Twitch / Kick VOD or clip, TikTok, X…' });
  const count = el('select', { class: 'select', style: 'max-width:140px' },
    [['', 'Auto count'], ['3', '3 clips'], ['5', '5 clips'], ['8', '8 clips'], ['12', '12 clips']]
      .map(([v, t]) => el('option', { value: v }, t)));
  const length = el('select', { class: 'select', style: 'max-width:150px' },
    [['xshort', '10–30 s'], ['short', '30–60 s'], ['medium', '1–2 min']]
      .map(([v, t]) => el('option', { value: v, selected: v === 'short' }, t)));
  const style = el('select', { class: 'select', style: 'max-width:170px', title: 'Caption style' },
    presets.length ? presets.map((p) => el('option', { value: p.id, selected: p.id === d.caption_preset, title: p.description }, `Captions: ${p.name}`))
                   : [el('option', { value: '' }, 'Captions: default')]);
  const layout = el('select', { class: 'select', style: 'max-width:160px', title: 'Framing' },
    (eng.layouts || []).map((l) => el('option', { value: l.id, selected: l.id === d.layout, title: l.description }, `Frame: ${l.name}`)));
  const pacing = el('select', { class: 'select', style: 'max-width:150px', title: 'Pacing' },
    [['tight', 'Cut dead air'], ['natural', 'Keep timing']].map(([v, t]) => el('option', { value: v, selected: v === d.pacing }, t)));
  const ask = el('input', { class: 'input', style: 'max-width:340px',
    placeholder: 'Optional: what to look for (e.g. "the funniest stories")' });

  const opts = () => ({
    count: count.value ? Number(count.value) : null, ranges: [length.value],
    caption_preset: style.value || null, layout: layout.value || null, pacing: pacing.value,
    clip_request: ask.value.trim() || null,
  });

  const go = el('button', {
    class: 'btn btn-primary btn-lg',
    onclick: async (e) => {
      const link = url.value.trim();
      if (!/^https?:\/\//.test(link)) { toast('Paste a full link first (https://…)', 'warning'); return; }
      e.currentTarget.disabled = true;
      try {
        const r = await api('clips/fetch', { method: 'POST', body: { url: link, ...opts() } });
        url.value = '';
        toast('Downloading and finding the best moments…', 'accent');
        trackClipJob(r.job_id);
      } catch (err) { toast(err.message, 'critical'); }
      finally { e.currentTarget.disabled = false; }
    },
  }, 'Find the best clips →');
  url.addEventListener('keydown', (e) => { if (e.key === 'Enter') go.click(); });

  const src = el('select', { class: 'select', style: 'max-width:420px' },
    el('option', { value: '' }, sources.length ? 'Or cut from the library…' : 'No library sources yet'),
    sources.map((s) => el('option', { value: JSON.stringify({ video_id: s.video_id, source_path: s.source_path }) },
      `${s.kind === 'studio' ? '▣' : '⇪'} ${s.title} (${fmtDur(s.duration)})`)));
  const libGo = el('button', {
    class: 'btn',
    onclick: async (e) => {
      if (!src.value) { toast('Pick a source first', 'warning'); return; }
      e.currentTarget.disabled = true;
      try {
        const r = await api('clips/smart', { method: 'POST', body: { ...JSON.parse(src.value), ...opts() } });
        toast('Finding the best moments…', 'accent');
        trackClipJob(r.job_id);
      } catch (err) { toast(err.message, 'critical'); }
      finally { e.currentTarget.disabled = false; }
    },
  }, '✦ AI clips');

  return el('div', { class: 'composer' },
    el('div', { class: 'composer-title' }, 'Turn any video into finished shorts'),
    el('div', { class: 'composer-sub' },
      eng.available
        ? 'The AI reads every word, picks complete moments (setup → payoff), follows faces into 9:16 and adds word-by-word captions.'
        : `The smart engine is not available (${eng.reason || 'unknown'}) — clips use the classic finder.`),
    url,
    el('div', { class: 'composer-row' }, count, length, style, layout, pacing),
    el('div', { class: 'composer-row' }, ask, el('div', { class: 'spacer' }), go),
    el('div', { class: 'row', style: 'margin-top:12px' }, src, libGo,
      el('span', { class: 'tiny muted' },
        eng.whisper ? `Speech-to-text: ${eng.whisper.model} on ${eng.whisper.device}` : '')));
}

/* ── running clip jobs, with their newest log line ─────────────────────── */
const CLIP_JOB_LOG = new Map();

function trackClipJob(jobId) {
  CLIP_JOB_LOG.set(jobId, 'Starting…');
  clipsJobs();
  watchJob(jobId, {
    onLog: (m) => { if (m.message) { CLIP_JOB_LOG.set(jobId, m.message); paintClipJobLine(jobId); } },
  }).then((job) => {
    CLIP_JOB_LOG.delete(jobId);
    const n = (job.result || {}).count;
    toast(n ? `${n} clip${n === 1 ? '' : 's'} ready` : 'Done', 'good');
    if (STATE.route === 'clips') { clipsJobs(); paintClipGrid(); }
  }).catch((err) => {
    CLIP_JOB_LOG.delete(jobId);
    toast(`Clips failed: ${err.message}`, 'critical', 10000);
    if (STATE.route === 'clips') clipsJobs();
  });
}

async function clipsJobs() {
  const host = $('#clips-jobs');
  if (!host) return;
  let jobs = [];
  try { jobs = await api('jobs', { query: { limit: 30 } }); } catch { return; }
  const live = jobs.filter((j) => ['clip', 'fetch', 'remix'].includes(j.type) && ['running', 'queued'].includes(j.status));
  clear(host);
  live.forEach((j) => {
    const pct = Math.round((j.progress || 0) * 100);
    host.append(el('div', { class: 'card', style: 'padding:12px 14px;background:var(--surface-2)' },
      el('div', { class: 'row', style: 'gap:9px' },
        livePill(j.current_stage || j.status),
        el('span', { class: 'truncate', style: 'flex:1;font-size:14px' }, j.title || j.type),
        el('span', { class: 'tiny muted', id: `cjl-${j.id}` }, CLIP_JOB_LOG.get(j.id) || ''),
        el('button', { class: 'btn btn-ghost btn-sm', title: 'Stop',
          onclick: async () => { await api(`jobs/${j.id}/cancel`, { method: 'POST' }); clipsJobs(); } }, '✕')),
      el('div', { class: 'meter', style: 'margin-top:8px' }, el('div', { class: 'meter-fill', style: `width:${Math.max(4, pct)}%` }))));
  });
}

function paintClipJobLine(jobId) {
  const node = $(`#cjl-${jobId}`);
  if (node) node.textContent = CLIP_JOB_LOG.get(jobId) || '';
}

/* ── the grid ─────────────────────────────────────────────────────────── */
async function paintClipGrid() {
  const host = $('#clips-grid');
  if (!host) return;
  let rows = [];
  try { rows = await api('clips', { query: { limit: 300 } }); } catch (e) { toast(e.message, 'critical'); return; }
  const pick = {
    all: () => true,
    ready: (c) => c.status === 'ready',
    live: (c) => c.origin === 'live',
    remix: (c) => c.origin === 'remix',
    draft: (c) => c.status !== 'ready',
  }[CLIP_TAB] || (() => true);
  rows = rows.filter(pick);
  clear(host);
  if (!rows.length) {
    host.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-icon' }, '✂'),
      el('div', { class: 'empty-title' }, 'No clips here yet'),
      el('div', { class: 'small' }, 'Paste a link above. The studio downloads it, finds the best moments and renders them.')));
    return;
  }
  host.append(el('div', { class: 'small muted', style: 'margin-bottom:12px' }, `${rows.length} clip${rows.length === 1 ? '' : 's'}`),
    el('div', { class: 'clipgrid' }, rows.map((c) => clipCard(c, { onChange: paintClipGrid }))));
}

function clipSeconds(c) {
  return (c.meta && c.meta.seconds) || Math.max(0, (c.end_sec || 0) - (c.start_sec || 0));
}

function clipCard(c, { onChange = null } = {}) {
  const o = CLIP_ORIGIN[c.origin] || { label: c.origin || 'clip', icon: '·' };
  const ready = c.status === 'ready' && c.out_path;
  const thumb = el('div', { class: `ccard-thumb ${c.aspect === '16:9' ? 'wide' : ''}`, onclick: () => ready ? openClipPreview(c) : null },
    ready ? el('img', { src: `/api/clips/${c.id}/thumb?v=${encodeURIComponent(c.updated_at || '')}`, loading: 'lazy', alt: '' })
          : el('span', {}, c.status === 'rendering' ? '◐' : c.status === 'failed' ? '!' : '▭'),
    el('span', { class: `badge tl ${c.origin === 'live' ? 'live' : ''}` }, `${o.icon} ${o.label}`),
    c.score ? el('span', { class: 'badge bl score' }, `${Math.round(c.score)}`) : null,
    el('span', { class: 'badge br' }, fmtDur(clipSeconds(c))));
  const pkg = (c.meta || {}).package;
  return el('div', { class: 'ccard' },
    thumb,
    el('div', { class: 'ccard-body' },
      el('div', { class: 'ccard-title', title: c.title }, c.title || `Clip ${c.id}`),
      el('div', { class: 'ccard-meta' },
        ready ? el('span', { class: 'pill good' }, el('span', { class: 'dot' }), '✓ Ready')
              : el('span', { class: `pill ${c.status === 'failed' ? 'critical' : 'accent'}` }, el('span', { class: 'dot' }), c.status),
        pkg ? el('span', { class: 'tiny', title: 'Titles and tags researched' }, '✦ words') : null,
        ((c.meta || {}).source || {}).creator ? el('span', { class: 'truncate tiny', title: 'Source credit' }, `via ${(c.meta.source.creator)}`) : null),
      el('div', { class: 'ccard-actions' },
        el('button', { class: 'btn btn-sm', disabled: !ready, onclick: () => openClipPreview(c), title: 'Watch' }, '▶'),
        el('button', { class: 'btn btn-ai btn-sm', onclick: (e) => openPackage(c, e.currentTarget, onChange), title: 'Research titles, captions and tags' }, '✦'),
        el('button', { class: 'btn btn-primary btn-sm', disabled: !ready, onclick: () => openPost(c), title: 'Post or schedule' }, '↑ Post'),
        el('button', { class: 'btn btn-ghost btn-sm', onclick: () => openClipMore(c, onChange), title: 'More' }, '⋯'))));
}

function openClipPreview(c) {
  const m = c.meta || {};
  const src = m.source || {};
  const lines = m.voiceover_lines || [];
  openModal(c.title || `Clip ${c.id}`, el('div', { class: 'col' },
    el('video', { class: 'preview-video', src: `/api/clips/${c.id}/file`, controls: true, autoplay: true, playsinline: true }),
    c.caption ? el('div', { class: 'small', style: 'white-space:pre-wrap' }, c.caption) : null,
    (c.hashtags || []).length ? el('div', { class: 'tiny muted' }, (c.hashtags || []).join(' ')) : null,
    src.creator ? el('div', { class: 'tiny muted' }, `Source: ${src.creator}${src.platform ? ' on ' + src.platform : ''}`,
      src.webpage_url || src.source_url ? el('a', { href: src.webpage_url || src.source_url, target: '_blank', style: 'margin-left:8px' }, 'open ↗') : null) : null,
    lines.length ? el('div', { class: 'tiny muted' }, `Voice-over: ${lines.map((l) => l.text).join(' … ')}`) : null,
    m.burned_captions ? el('div', { class: 'tiny muted' }, 'The source already had captions burned in, so no second layer was added.') : null,
  ), { wide: true, footer: el('div', { class: 'row' },
    el('a', { class: 'btn', href: `/api/clips/${c.id}/file`, download: '' }, '⬇ Download'),
    el('div', { class: 'spacer' }),
    el('button', { class: 'btn btn-primary', onclick: () => { closeModal(); openPost(c); } }, '↑ Post…')) });
}

/* ── research the words: titles, captions and tags for every platform ───── */
async function openPackage(c, button = null, onChange = null) {
  const existing = (c.meta || {}).package;
  const show = (pkg) => {
    const fields = {};
    const yt = pkg.youtube || {};
    const block = (id, label, body) => el('div', { class: 'pkg-plat' }, el('div', { class: 'label', style: 'margin-bottom:8px' }, label), body);
    fields.yt_title = el('input', { class: 'input', value: yt.title || '' });
    fields.yt_desc = el('textarea', { class: 'textarea', rows: 3 }, yt.description || '');
    fields.yt_tags = el('input', { class: 'input', value: (yt.tags || []).join(', ') });
    fields.yt_hash = el('input', { class: 'input', value: (yt.hashtags || []).join(' ') });
    const others = PLATFORMS.filter((p) => p.id !== 'youtube' && pkg[p.id]).map((p) => {
      fields[`${p.id}_cap`] = el('textarea', { class: 'textarea', rows: 3 }, pkg[p.id].caption || '');
      fields[`${p.id}_hash`] = el('input', { class: 'input', value: (pkg[p.id].hashtags || []).join(' ') });
      return block(p.id, p.label, el('div', { class: 'col', style: 'gap:8px' }, fields[`${p.id}_cap`], fields[`${p.id}_hash`]));
    });
    const rs = pkg.research || {};
    openModal('Titles, captions and tags', el('div', { class: 'pkg' },
      el('div', { class: 'small muted' },
        `Researched for “${pkg.subject || ''}”.`,
        (rs.suggestions || []).length ? ` People search: ${rs.suggestions.slice(0, 6).join(' · ')}` : ''),
      pkg.hook ? el('div', { class: 'small' }, el('b', {}, 'On-screen hook: '), pkg.hook) : null,
      block('youtube', 'YouTube Shorts', el('div', { class: 'col', style: 'gap:8px' },
        fields.yt_title, fields.yt_desc,
        el('span', { class: 'hint' }, 'Search tags'), fields.yt_tags,
        el('span', { class: 'hint' }, 'Hashtags'), fields.yt_hash)),
      ...others,
    ), { wide: true, footer: el('div', { class: 'row' },
      el('button', { class: 'btn btn-ai', onclick: (e) => { closeModal(); openPackage({ ...c, meta: { ...(c.meta || {}), package: null } }, null, onChange); } }, '✦ Research again'),
      el('div', { class: 'spacer' }),
      el('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          const split = (s, sep) => s.split(sep).map((x) => x.trim()).filter(Boolean);
          const next = { ...pkg, youtube: { ...yt, title: fields.yt_title.value.trim(), description: fields.yt_desc.value.trim(),
            tags: split(fields.yt_tags.value, ','), hashtags: split(fields.yt_hash.value, /\s+/) } };
          PLATFORMS.filter((p) => p.id !== 'youtube' && pkg[p.id]).forEach((p) => {
            next[p.id] = { caption: fields[`${p.id}_cap`].value.trim(), hashtags: split(fields[`${p.id}_hash`].value, /\s+/) };
          });
          try {
            await api(`clips/${c.id}`, { method: 'PATCH', body: { package: next, title: next.youtube.title,
              caption: (next.tiktok || {}).caption || next.youtube.description, hashtags: next.youtube.hashtags } });
            c.meta = { ...(c.meta || {}), package: next };
            toast('Saved', 'good'); closeModal();
            if (onChange) onChange();
          } catch (err) { toast(err.message, 'critical'); }
        },
      }, 'Save')) });
  };
  if (existing) { show(existing); return; }
  const run = async () => {
    const pkg = await api(`clips/${c.id}/package`, { method: 'POST', body: { research: true }, timeout: 240000 });
    c.meta = { ...(c.meta || {}), package: pkg };
    show(pkg);
    if (onChange) onChange();
  };
  if (button) { await withAI(button, run).catch(() => {}); }
  else {
    toast('Researching titles and tags…', 'accent');
    await run().catch((e) => toast(e.message, 'critical'));
  }
}

/* ── post: platforms + when ─────────────────────────────────────────────── */
async function openPost(c) {
  const status = await api('social/status').catch(() => ({}));
  const cfg = await api('settings').catch(() => ({}));
  const st = status.platforms || status || {};
  const chosen = new Set(['youtube', 'tiktok', 'instagram', 'facebook']);
  const chips = el('div', { class: 'chips' }, PLATFORMS.map((p) => {
    const conn = (st[p.id] || {}).connected;
    const chip = el('button', { class: 'chip on', title: conn ? 'connected — posts by API' : 'not connected — a ready-to-upload bundle is saved' },
      `${p.label} ${conn ? '✓' : '⇩'}`);
    chip.addEventListener('click', () => {
      if (chosen.has(p.id)) chosen.delete(p.id); else chosen.add(p.id);
      chip.classList.toggle('on', chosen.has(p.id));
    });
    return chip;
  }));
  const when = el('select', { class: 'select', style: 'max-width:260px' },
    el('option', { value: 'best' }, 'At each platform\'s best time'),
    el('option', { value: 'now' }, 'Now'),
    el('option', { value: 'pick' }, 'At a time I pick…'));
  const at = el('input', { class: 'input hidden', type: 'datetime-local', style: 'max-width:260px' });
  when.addEventListener('change', () => at.classList.toggle('hidden', when.value !== 'pick'));
  const auto = !!cfg.social_autopublish;
  openModal('Post this clip', el('div', { class: 'col' },
    el('div', { class: 'small muted' }, c.title || ''),
    (c.meta || {}).package ? null : el('div', { class: 'small', style: 'color:var(--warning)' },
      'Tip: research the titles and tags first (✦) — otherwise the clip title and caption are used as they are.'),
    el('div', { class: 'label' }, 'Where'), chips,
    el('div', { class: 'label' }, 'When'), el('div', { class: 'row' }, when, at),
    el('div', { class: 'tiny muted' },
      '✓ = connected (posted through the API).  ⇩ = not connected: a folder with the video and its caption is saved in data/exports for a manual upload.',
      auto ? '' : '  Scheduled posts go out automatically only when “Post scheduled posts automatically” is on in Settings.'),
  ), { footer: el('div', { class: 'row' }, el('div', { class: 'spacer' }),
    el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
    el('button', {
      class: 'btn btn-primary',
      onclick: async (e) => {
        if (!chosen.size) { toast('Pick at least one platform', 'warning'); return; }
        let w = when.value;
        if (w === 'pick') {
          if (!at.value) { toast('Pick a date and time', 'warning'); return; }
          w = new Date(at.value).toISOString();
        }
        e.currentTarget.disabled = true;
        try {
          const r = await api(`clips/${c.id}/post`, { method: 'POST', body: { platforms: [...chosen], when: w } });
          closeModal();
          toast(w === 'now' ? `Publishing to ${r.post_ids.length} platform(s)…`
                            : `Scheduled on ${r.post_ids.length} platform(s)${r.autopublish ? '' : ' (switch on auto-posting in Settings)'}`, 'good', 7000);
        } catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
      },
    }, 'Post')) });
}

/* ── more: re-render with another look, download, delete ────────────────── */
function openClipMore(c, onChange) {
  const eng = CLIP_ENGINE || {};
  const o = c.options || {};
  const style = el('select', { class: 'select' }, (eng.caption_presets || []).map((p) =>
    el('option', { value: p.id, selected: p.id === (o.caption_preset || (eng.defaults || {}).caption_preset) }, p.name)));
  const layout = el('select', { class: 'select' }, (eng.layouts || []).map((l) =>
    el('option', { value: l.id, selected: l.id === (o.layout || (eng.defaults || {}).layout) }, l.name)));
  const caps = el('input', { type: 'checkbox', checked: o.captions !== false });
  const titleCard = el('input', { type: 'checkbox', checked: o.title_card !== false });
  const heading = el('input', { class: 'input', value: o.heading || c.title || '' });
  openModal(`Clip ${c.id}`, el('div', { class: 'col' },
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Title card text'), heading),
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Caption style'), style),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Framing'), layout)),
    el('div', { class: 'row' },
      el('label', { class: 'check' }, caps, 'Captions'),
      el('label', { class: 'check' }, titleCard, 'Title card')),
    el('div', { class: 'tiny muted' }, `${fmtDur(c.start_sec)} → ${fmtDur(c.end_sec)} of the source`),
  ), { footer: el('div', { class: 'row' },
    el('button', {
      class: 'btn btn-danger',
      onclick: async () => {
        if (!confirm('Delete this clip?')) return;
        await api(`clips/${c.id}`, { method: 'DELETE' }).catch((e) => toast(e.message, 'critical'));
        closeModal(); if (onChange) onChange();
      },
    }, 'Delete'),
    c.out_path ? el('a', { class: 'btn', href: `/api/clips/${c.id}/file`, download: '' }, '⬇') : null,
    el('div', { class: 'spacer' }),
    el('button', {
      class: 'btn btn-primary',
      onclick: async (e) => {
        e.currentTarget.disabled = true;
        try {
          await api(`clips/${c.id}`, { method: 'PATCH', body: { options: {
            caption_preset: style.value, layout: layout.value, captions: caps.checked,
            title_card: titleCard.checked, heading: heading.value.trim() } } });
          const r = await api(`clips/${c.id}/render`, { method: 'POST' });
          closeModal();
          toast('Re-rendering…', 'accent');
          trackClipJob(r.job_id);
        } catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
      },
    }, 'Re-render')) });
}
