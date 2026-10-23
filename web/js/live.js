/* ============================================================
   live.js — watch streams, clip the moment chat explodes.

   Each card is one channel: its state (waiting for the stream, live, error),
   the live "something happened" signal against its threshold, and the moments
   already cut. "Clip that!" cuts the last 45 seconds on demand.
   ============================================================ */
'use strict';

let LIVE_TIMER = null;

ROUTES.live = async function renderLive() {
  const host = clear($('#live-panel'));
  const input = el('input', { class: 'input', style: 'flex:1;min-width:280px',
    placeholder: 'twitch.tv/name · kick.com/name · youtube.com/@channel  (or twitch:name)' });
  const add = el('button', { class: 'btn btn-primary', onclick: async (e) => {
    const v = input.value.trim();
    if (!v) return;
    e.currentTarget.disabled = true;
    try {
      await api('live', { method: 'POST', body: { channel: v } });
      input.value = ''; toast('Watching — it starts when the stream goes live', 'good'); paintLive();
    } catch (err) { toast(err.message, 'critical'); }
    finally { e.currentTarget.disabled = false; }
  } }, '+ Watch');
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') add.click(); });
  host.append(
    el('div', { class: 'card' },
      el('div', { class: 'row' }, input, add),
      el('div', { class: 'tiny muted', style: 'margin-top:10px' },
        'The studio buffers the stream, reads the chat (Twitch, Kick, YouTube) and measures the sound. When the last 5 seconds jump far above the stream\'s own normal, it cuts from ~30 s before to ~12 s after and renders a vertical clip. Twitch shows ads to anonymous viewers at the start; those minutes are skipped.')),
    el('div', { id: 'live-grid', class: 'grid grid-2', style: 'margin-top:16px' }));
  await paintLive();
  clearInterval(LIVE_TIMER);
  LIVE_TIMER = setInterval(() => {
    if (STATE.route !== 'live') { clearInterval(LIVE_TIMER); return; }
    paintLive(true);
  }, 3000);
};

async function paintLive(quiet = false) {
  const host = $('#live-grid');
  if (!host) return;
  const rows = await api('live').catch(() => null);
  if (!rows) return;
  if (!rows.length) {
    clear(host).append(el('div', { class: 'empty', style: 'grid-column:1/-1' },
      el('div', { class: 'empty-icon' }, '●'),
      el('div', { class: 'empty-title' }, 'No channels yet'),
      el('div', { class: 'small' }, 'Add a streamer above. Watching costs about one HD stream of bandwidth per live channel.')));
    return;
  }
  // keep open moment lists stable during the 3 s refresh
  const moments = await Promise.all(rows.map((w) => api(`live/${w.id}/moments`, { query: { limit: 4 } }).catch(() => [])));
  clear(host).append(...rows.map((w, i) => liveCard(w, moments[i])));
}

const LIVE_STATE = {
  live:    { kind: 'critical live', label: '● LIVE' },
  waiting: { kind: '',              label: '○ waiting for the stream' },
  starting:{ kind: 'accent',        label: '◐ starting' },
  error:   { kind: 'warning',       label: '! error' },
  idle:    { kind: '',              label: '○ off' },
};

function liveCard(w, moments) {
  const st = LIVE_STATE[w.status] || { kind: '', label: w.status };
  const rt = w.runtime || {};
  const sig = rt.signal || (w.stats || {}).signal || null;
  const thr = Number((w.settings || {}).threshold || 3);
  const score = sig ? Math.max(0, Number(sig.score) || 0) : 0;
  const scale = Math.max(thr * 1.6, score, 1);
  const fill = Math.min(100, (score / scale) * 100);
  const mark = Math.min(100, (thr / scale) * 100);
  const live = w.status === 'live';
  return el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { style: 'min-width:0' },
        el('div', { class: 'card-title' }, w.name || w.channel),
        el('div', { class: 'tiny muted truncate' }, `${w.platform} · ${(w.stats || {}).title || w.url}`)),
      el('div', { class: 'spacer' }),
      el('span', { class: `pill ${st.kind}` }, el('span', { class: 'dot' }), st.label)),
    w.status === 'error' && (w.stats || {}).error ? el('div', { class: 'tiny', style: 'color:var(--warning);margin-bottom:8px' }, w.stats.error) : null,
    el('div', { class: 'row', style: 'gap:8px;margin-bottom:6px' },
      el('span', { class: 'tiny muted' }, 'Moment signal'),
      el('div', { class: 'spacer' }),
      el('span', { class: 'tiny tabular' }, sig ? (sig.warming_up ? 'learning the stream\'s normal…' : `${score.toFixed(1)} / ${thr}`) : '—')),
    el('div', { class: 'signal' },
      el('div', { class: `signal-fill ${score >= thr ? 'hot' : ''}`, style: `width:${fill}%` }),
      el('div', { class: 'signal-mark', style: `left:${mark}%`, title: 'threshold' })),
    el('div', { class: 'kv', style: 'margin:12px 0' },
      el('div', {}, el('div', { class: 'tiny muted' }, 'Buffered'), el('div', { class: 'bold small tabular' }, fmtDur(rt.buffered_seconds || 0))),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Moments'), el('div', { class: 'bold small' }, String(rt.moments || (w.stats || {}).moments || 0))),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Chat'), el('div', { class: 'bold small' }, sig ? `${sig.rate}/s` : '—')),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Ads skipped'), el('div', { class: 'bold small' }, String(rt.ads_skipped || 0))),
      sig && (sig.top_words || []).length ? el('div', {}, el('div', { class: 'tiny muted' }, 'Chat says'), el('div', { class: 'small' }, sig.top_words.slice(0, 4).join(' · '))) : null),
    el('div', { class: 'row' },
      el('button', { class: 'btn btn-primary', disabled: !live, title: live ? 'Cut the last 45 seconds now' : 'only while live',
        onclick: async (e) => {
          e.currentTarget.disabled = true;
          try { const r = await api(`live/${w.id}/clip`, { method: 'POST', body: { seconds: 45 } }); toast(`Clipped: ${r.title}`, 'good', 6000); paintLive(); }
          catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
        } }, '✂ Clip that!'),
      el('button', { class: 'btn', onclick: async () => {
        await api(`live/${w.id}`, { method: 'PATCH', body: { enabled: !w.enabled } }).catch((e) => toast(e.message, 'critical'));
        paintLive();
      } }, w.enabled ? 'Stop watching' : 'Watch'),
      el('button', { class: 'btn btn-ghost btn-sm', onclick: () => openLiveSettings(w) }, 'Settings'),
      el('div', { class: 'spacer' }),
      el('button', { class: 'btn btn-ghost btn-sm', title: 'Remove', onclick: async () => {
        if (!confirm(`Stop watching ${w.channel} and remove it?`)) return;
        await api(`live/${w.id}`, { method: 'DELETE' }).catch((e) => toast(e.message, 'critical'));
        paintLive();
      } }, '✕')),
    moments.length ? el('div', { style: 'margin-top:14px' },
      el('div', { class: 'tiny muted', style: 'margin-bottom:8px' }, 'Latest moments'),
      el('div', { class: 'clipgrid', style: 'grid-template-columns:repeat(auto-fill,minmax(130px,1fr))' },
        moments.map((c) => clipCard(c, { onChange: paintLive })))) : null);
}

function openLiveSettings(w) {
  const s = w.settings || {};
  const num = (v, d) => el('input', { class: 'input', type: 'number', step: '0.5', value: v ?? d });
  const thr = num(s.threshold, 3);
  const pre = num(s.pre_seconds, 32);
  const post = num(s.post_seconds, 12);
  const cool = num(s.cooldown_seconds, 90);
  const auto = el('input', { type: 'checkbox', checked: s.auto_render !== false });
  const words = el('input', { class: 'input', value: (s.keywords || []).join(', '), placeholder: 'extra chat words that mean "moment" (emotes of this channel)' });
  openModal(`${w.name || w.channel} — settings`, el('div', { class: 'col' },
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Threshold (lower = more clips)'), thr),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Gap between moments (s)'), cool),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Seconds before the reaction'), pre),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Seconds after'), post)),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Channel emotes'), words),
    el('label', { class: 'check' }, auto, 'Render the vertical clip as soon as a moment is cut'),
  ), { footer: el('div', { class: 'row' }, el('div', { class: 'spacer' }),
    el('button', { class: 'btn btn-primary', onclick: async () => {
      await api(`live/${w.id}`, { method: 'PATCH', body: { settings: {
        threshold: Number(thr.value) || 3, pre_seconds: Number(pre.value) || 32, post_seconds: Number(post.value) || 12,
        cooldown_seconds: Number(cool.value) || 90, auto_render: auto.checked,
        keywords: words.value.split(',').map((x) => x.trim()).filter(Boolean) } } }).catch((e) => toast(e.message, 'critical'));
      closeModal(); paintLive();
    } }, 'Save')) });
}
