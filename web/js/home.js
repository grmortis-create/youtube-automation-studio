/* ============================================================
   home.js — the front door.

   One question at the top ("what are we making?"), then the three things a
   person actually wants to know: what is running, what is waiting on me, and
   what did I make recently.
   ============================================================ */
'use strict';

ROUTES.home = async function renderHome() {
  await loadChannels();
  fillChannelSelect($('#home-channel'));
  homeBind();
  await Promise.all([homeStats(), homeJobs(), homeAttention(), homeRecent()]);
};

let homeBound = false;
function homeBind() {
  if (homeBound) return;
  homeBound = true;

  const idea = $('#home-idea');
  idea.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); homeGo(); }
  });
  $('#home-go').addEventListener('click', homeGo);
  $('#home-ideas').addEventListener('click', (e) => withAI(e.currentTarget, homeIdeas));

  onWs((msg) => {
    if (STATE.route !== 'home') return;
    if (msg.type === 'job') { homeJobs(); homeStats(); }
  });
}

/* Start a video and stop at the script, so the first thing you see is words. */
async function homeGo() {
  const topic = $('#home-idea').value.trim();
  const channel_id = Number($('#home-channel').value);
  const fmt = $('#home-fmt').value;
  if (!channel_id) { toast('Pick a channel first', 'warning'); return; }

  const btn = $('#home-go');
  btn.disabled = true;
  btn.textContent = 'Starting…';
  try {
    /* Stop at the script on purpose: reading words costs seconds, rendering a
       whole video costs minutes, and most ideas die at the first read. */
    const r = await api('videos', {
      method: 'POST',
      body: { channel_id, fmt, topic: topic || null, publish: false,
              make_short: false, stop_after: 'script' },
    });
    $('#home-idea').value = '';
    toast('Writing the script…', 'accent');
    go('video', r.video_id);
    watchJob(r.job_id).then(() => {
      toast('Script ready — read it, then build the rest', 'good', 6000);
      if (STATE.route === 'video' && Number(STATE.routeArg) === r.video_id) wbLoad();
    }).catch((e) => toast(`Script failed: ${e.message}`, 'critical', 9000));
  } catch (e) {
    toast(e.message, 'critical');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Write the script →';
  }
}

async function homeIdeas() {
  const channel_id = Number($('#home-channel').value);
  if (!channel_id) { toast('Pick a channel first', 'warning'); return; }
  const brief = $('#home-idea').value.trim();
  const { ideas } = await api('ai/ideas', { method: 'POST', body: { channel_id, n: 8, brief } });
  openModal('Ideas for ' + channelName(channel_id), el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'Choosing one drops it into the box. Nothing is built until you say so.'),
    ...ideas.map((i) => el('button', {
      class: 'option',
      onclick: () => { closeModal(); $('#home-idea').value = i.title; $('#home-idea').focus(); },
    },
      el('div', {},
        el('div', { class: 'option-main' }, i.title),
        i.why ? el('div', { class: 'option-why' }, i.why) : null),
      el('span', { class: 'option-pick' }, 'use →'))),
  ), { wide: true });
}

/* ── KPI row ──────────────────────────────────────────────── */
/* Stat tiles, not charts: five headline numbers, each with a label in sentence
   case and a note that names what the number is measured against. */
async function homeStats() {
  const host = $('#home-kpis');
  if (!host) return;
  let s;
  try { s = await api('stats'); } catch { return; }

  const tile = (label, value, note, dot) => el('div', { class: 'stat' },
    el('div', { class: 'stat-label' }, label),
    el('div', { class: 'stat-value' }, value),
    el('div', { class: 'stat-note' },
      dot ? el('span', { class: `stat-dot ${dot}` }) : null, note));

  clear(host).append(
    tile('Videos made', fmtNum(s.videos), `${fmtNum(s.published)} published`,
         s.published ? 'good' : null),
    tile('Ready to publish', fmtNum((s.videos_by_status || {}).ready || 0),
         'waiting on your approval', ((s.videos_by_status || {}).ready ? 'warning' : null)),
    tile('Running now', fmtNum(s.jobs_running), s.jobs_running ? 'in the studio' : 'idle',
         s.jobs_running ? 'accent' : null),
    tile('Channels', fmtNum(s.channels), `${fmtNum(s.topic_ideas)} ideas banked`),
  );
}

/* ── running jobs ─────────────────────────────────────────── */
async function homeJobs() {
  const host = $('#home-jobs');
  if (!host) return;
  let jobs = [];
  try { jobs = await api('jobs', { query: { limit: 30 } }); } catch { return; }
  const live = jobs.filter((j) => j.status === 'running' || j.status === 'queued');
  $('#home-jobs-count').textContent = live.length ? `${live.length} active` : '';

  clear(host);
  if (!live.length) {
    host.append(el('div', { class: 'empty', style: 'padding:28px 10px' },
      el('div', { class: 'empty-icon' }, '○'),
      el('div', { class: 'small' }, 'Nothing is running.')));
    return;
  }
  live.forEach((j) => host.append(homeJobRow(j)));
}

function homeJobRow(j) {
  const pct = Math.round((j.progress || 0) * 100);
  return el('div', { class: 'card', style: 'padding:13px 15px;background:var(--surface-2)' },
    el('div', { class: 'row', style: 'gap:9px' },
      livePill(j.current_stage || j.status),
      el('span', { class: 'truncate', style: 'flex:1;font-size:14px' }, j.title || j.type),
      el('span', { class: 'tiny muted tabular' }, `${pct}%`),
      j.video_id ? el('button', {
        class: 'btn btn-ghost btn-sm', onclick: () => go('video', j.video_id),
      }, 'Open') : null,
      el('button', {
        class: 'btn btn-ghost btn-sm', title: 'Stop this job',
        onclick: async () => { await api(`jobs/${j.id}/cancel`, { method: 'POST' }); homeJobs(); },
      }, '✕')),
    el('div', { class: 'meter', style: 'margin-top:9px' },
      el('div', { class: 'meter-fill', style: `width:${pct}%` })));
}

/* ── needs you ────────────────────────────────────────────── */
async function homeAttention() {
  const host = $('#home-attention');
  if (!host) return;
  let vids = [];
  try { vids = await api('videos', { query: { limit: 200 } }); } catch { return; }

  const ready = vids.filter((v) => v.status === 'ready' && !v.approved);
  const stalled = vids.filter((v) => ['scripted', 'voiced', 'assembled'].includes(v.status));
  const failed = vids.filter((v) => v.status === 'failed');

  clear(host);
  const group = (list, icon, label, action, kind) => {
    if (!list.length) return null;
    return el('div', { class: 'card', style: 'padding:13px 15px;background:var(--surface-2)' },
      el('div', { class: 'row' },
        el('span', { class: `pill ${kind}` }, el('span', { class: 'dot' }), `${icon} ${list.length}`),
        el('span', { style: 'flex:1;font-size:14px' }, label),
        el('button', { class: 'btn btn-sm', onclick: () => go('video', list[0].id) }, action)));
  };

  const rows = [
    group(failed, '!', failed.length === 1 ? 'video failed' : 'videos failed', 'Fix', 'critical'),
    group(stalled, '◐', stalled.length === 1 ? 'video is half built' : 'videos are half built', 'Finish', 'warning'),
    group(ready, '✓', ready.length === 1 ? 'video is ready to publish' : 'videos are ready to publish', 'Review', 'good'),
  ].filter(Boolean);

  if (!rows.length) {
    host.append(el('div', { class: 'empty', style: 'padding:28px 10px' },
      el('div', { class: 'empty-icon' }, '✓'),
      el('div', { class: 'small' }, 'Nothing needs you right now.')));
    return;
  }
  rows.forEach((r) => host.append(r));
}

/* ── recent ───────────────────────────────────────────────── */
async function homeRecent() {
  const host = $('#home-recent');
  if (!host) return;
  let vids = [];
  try { vids = await api('videos', { query: { limit: 8 } }); } catch { return; }
  clear(host);
  if (!vids.length) {
    host.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-icon' }, '▭'),
      el('div', { class: 'empty-title' }, 'No videos yet'),
      el('div', { class: 'small' }, 'Describe one in the box above to begin.')));
    return;
  }
  vids.slice(0, 8).forEach((v) => host.append(videoCard(v)));
}

/* Shared by Home and Library. */
function videoCard(v) {
  const thumb = thumbUrl(v);
  return el('div', { class: 'vcard', onclick: () => go('video', v.id) },
    el('div', { class: 'vcard-thumb' },
      thumb ? el('img', { src: thumb, loading: 'lazy', alt: '' }) : el('span', {}, '▭'),
      v.duration_sec ? el('span', { class: 'vcard-dur tabular' }, fmtDur(v.duration_sec)) : null),
    el('div', { class: 'vcard-body' },
      el('div', { class: 'vcard-title' }, v.title || v.topic || `Video ${v.id}`),
      el('div', { class: 'vcard-meta' },
        statePill(v.status),
        el('span', { class: 'truncate' }, channelName(v.channel_id)),
        el('span', { class: 'spacer' }),
        el('span', { class: 'nowrap' }, fmtAgo(v.created_at)))));
}
