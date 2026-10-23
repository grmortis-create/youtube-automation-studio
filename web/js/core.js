/* ============================================================
   core.js — the pieces every view uses.
   No framework, no build step: the studio is served straight off disk.
   ============================================================ */
'use strict';

/* ── tiny DOM helpers ─────────────────────────────────────── */
const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function el(tag, attrs = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'html') node.innerHTML = v;
    else if (k === 'text') node.textContent = v;
    else if (k === 'dataset') Object.assign(node.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(9)) {
    if (kid == null || kid === false) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

const frag = (...kids) => { const f = document.createDocumentFragment(); f.append(...kids.flat(9).filter(Boolean)); return f; };
const clear = (node) => { while (node && node.firstChild) node.removeChild(node.firstChild); return node; };
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ── formatting ───────────────────────────────────────────── */
/* Big standalone numbers use the font's proportional figures on purpose;
   tabular-nums is reserved for columns that must align vertically. */
function fmtNum(n) {
  n = Number(n) || 0;
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
  if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
  return n.toLocaleString();
}

function fmtDur(sec) {
  sec = Math.max(0, Math.round(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
           : `${m}:${String(s).padStart(2, '0')}`;
}

/* The backend writes naive UTC timestamps; mark them so the browser converts. */
const asUTC = (iso) => (typeof iso === 'string' && iso && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)) ? iso + 'Z' : iso;

function fmtAgo(iso) {
  if (!iso) return '';
  const then = new Date(asUTC(iso)).getTime();
  if (Number.isNaN(then)) return '';
  const s = Math.max(0, (Date.now() - then) / 1000);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 604800) return `${Math.floor(s / 86400)}d ago`;
  return new Date(asUTC(iso)).toLocaleDateString();
}

const fmtTime = (iso) => iso ? new Date(asUTC(iso)).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '';

/* ── the API ──────────────────────────────────────────────── */
async function api(path, { method = 'GET', body, query, timeout = 180000 } = {}) {
  let url = '/api/' + String(path).replace(/^\/+/, '');
  if (query) {
    const q = new URLSearchParams(Object.entries(query).filter(([, v]) => v != null && v !== ''));
    if (q.toString()) url += '?' + q;
  }
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  try {
    const res = await fetch(url, {
      method,
      headers: body ? { 'content-type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!res.ok) {
      const detail = data && (data.detail || data.message);
      throw new Error(typeof detail === 'string' ? detail : `${res.status} ${res.statusText}`);
    }
    return data;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('the studio took too long to answer');
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

/* ── toast ────────────────────────────────────────────────── */
function toast(message, kind = 'accent', ms = 4500) {
  const node = el('div', { class: `toast ${kind}` }, el('span', { class: 'dot' }), String(message));
  $('#toasts').append(node);
  setTimeout(() => {
    node.style.transition = 'opacity .2s, transform .2s';
    node.style.opacity = '0';
    node.style.transform = 'translateX(12px)';
    setTimeout(() => node.remove(), 220);
  }, ms);
  return node;
}

/* ── modal ────────────────────────────────────────────────── */
function openModal(title, bodyNode, { wide = false, footer = null } = {}) {
  const modal = $('#modal');
  modal.className = 'modal' + (wide ? ' wide' : '');
  clear(modal).append(
    el('div', { class: 'modal-head' },
      el('div', { class: 'modal-title' }, title),
      el('div', { class: 'spacer' }),
      el('button', { class: 'btn btn-ghost btn-sm', onclick: closeModal }, '✕')),
    el('div', { class: 'modal-body' }, bodyNode),
    footer ? el('div', { class: 'modal-foot' }, footer) : null,
  );
  $('#modal-back').classList.add('open');
  return modal;
}
function closeModal() { $('#modal-back').classList.remove('open'); }

/* ── shared state ─────────────────────────────────────────── */
const STATE = {
  features: null,           // {groups, pages: {create, clips, hunt, live}}
  channels: [],
  jobs: new Map(),          // id -> job row
  route: 'home',
  routeArg: null,
  brain: null,
};

const VIDEO_STATE = {
  idea:      { kind: 'muted',    icon: '○', label: 'Idea' },
  scripted:  { kind: 'accent',   icon: '✎', label: 'Scripted' },
  voiced:    { kind: 'accent',   icon: '♪', label: 'Voiced' },
  assembled: { kind: 'accent',   icon: '▣', label: 'Assembled' },
  ready:     { kind: 'good',     icon: '✓', label: 'Ready' },
  scheduled: { kind: 'accent',   icon: '⏱', label: 'Scheduled' },
  uploading: { kind: 'warning',  icon: '↑', label: 'Uploading' },
  published: { kind: 'good',     icon: '▶', label: 'Published' },
  failed:    { kind: 'critical', icon: '!', label: 'Failed' },
};

/* A status is never colour alone: every pill carries an icon and a word too. */
function statePill(status, extra = '') {
  const s = VIDEO_STATE[status] || { kind: '', icon: '·', label: status || 'unknown' };
  return el('span', { class: `pill ${s.kind}`, title: extra || s.label },
    el('span', { class: 'dot' }), `${s.icon} ${s.label}`);
}

function livePill(text) {
  return el('span', { class: 'pill accent live' }, el('span', { class: 'dot' }), `◐ ${text}`);
}

/* ── channels ─────────────────────────────────────────────── */
async function loadChannels(force = false) {
  if (STATE.channels.length && !force) return STATE.channels;
  try {
    STATE.channels = await api('channels');
  } catch (e) {
    toast(`Could not load channels: ${e.message}`, 'critical');
    STATE.channels = [];
  }
  return STATE.channels;
}

function fillChannelSelect(node, { selected = null, allOption = false } = {}) {
  if (!node) return;
  const prev = selected ?? node.value;
  clear(node);
  if (allOption) node.append(el('option', { value: '' }, 'All channels'));
  for (const c of STATE.channels) {
    node.append(el('option', { value: c.id }, `${c.name}`));
  }
  if (prev && $$(`option`, node).some((o) => o.value === String(prev))) node.value = String(prev);
  else if (!allOption && STATE.channels.length) {
    const def = STATE.channels.find((c) => c.is_default) || STATE.channels[0];
    node.value = String(def.id);
  }
}

const channelName = (id) => (STATE.channels.find((c) => c.id === id) || {}).name || '—';

/* ── routing ──────────────────────────────────────────────── */
/* Hash routes look like #library or #video/42 — a video is a first-class place
   you can bookmark, not a modal that vanishes on refresh. */
function parseHash() {
  const raw = (location.hash || '#home').slice(1);
  const [route, arg] = raw.split('/');
  return { route: route || 'home', arg: arg || null };
}

function go(route, arg = null) {
  location.hash = arg ? `${route}/${arg}` : route;
}

const ROUTES = {};   // name -> async render(arg)

async function renderRoute() {
  const { route, arg } = parseHash();
  const view = route === 'video' ? 'workbench' : route;
  STATE.route = route;
  STATE.routeArg = arg;

  $$('.view').forEach((v) => v.classList.toggle('active', v.dataset.view === view));
  const navFor = route === 'video' ? 'library' : route;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.route === navFor));
  $('#main').scrollTop = 0;

  const fn = ROUTES[route];
  if (!fn) { go('home'); return; }
  /* A page whose feature is switched off says so, with the switch right there. */
  const pages = (STATE.features || {}).pages || {};
  if (pages[route] === false) { featureOffNotice(view, route); return; }
  try {
    await fn(arg);
  } catch (e) {
    console.error(e);
    toast(e.message || 'something went wrong', 'critical');
  }
}

/* ── websocket ────────────────────────────────────────────── */
const WS_LISTENERS = new Set();
let ws = null, wsRetry = 0;

function onWs(fn) { WS_LISTENERS.add(fn); return () => WS_LISTENERS.delete(fn); }

function connectWs() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen = () => { wsRetry = 0; };
  ws.onclose = () => {
    wsRetry += 1;
    setTimeout(connectWs, Math.min(15000, 800 * wsRetry));
  };
  ws.onmessage = (ev) => {
    let msg; try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.type === 'job') {
      const job = msg.job || msg.data || msg;
      if (job && job.id != null) STATE.jobs.set(job.id, job);
    }
    WS_LISTENERS.forEach((fn) => { try { fn(msg); } catch (e) { console.error(e); } });
  };
}

/* Wait for a job to finish, reporting each log line as it arrives.
   Falls back to polling so a dropped socket never leaves a spinner forever. */
function watchJob(jobId, { onLog = null } = {}) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (fn, val) => { if (settled) return; settled = true; off(); clearInterval(poll); fn(val); };
    const off = onWs((msg) => {
      const id = msg.job_id ?? (msg.job && msg.job.id);
      if (id !== jobId) return;
      if (msg.type === 'log' && onLog) onLog(msg);
      const job = msg.job || msg.data;
      if (job && job.status && job.status !== 'running' && job.status !== 'queued') {
        finish(job.status === 'succeeded' ? resolve : reject,
               job.status === 'succeeded' ? job : new Error(job.error || `job ${job.status}`));
      }
    });
    const poll = setInterval(async () => {
      try {
        const { job } = await api(`jobs/${jobId}`);
        if (job.status !== 'running' && job.status !== 'queued') {
          finish(job.status === 'succeeded' ? resolve : reject,
                 job.status === 'succeeded' ? job : new Error(job.error || `job ${job.status}`));
        }
      } catch { /* keep waiting */ }
    }, 2500);
  });
}

/* ── the brain badge ──────────────────────────────────────── */
async function refreshBrain() {
  try {
    const s = await api('ai/status');
    STATE.brain = s;
    const badge = $('#brain');
    badge.classList.toggle('degraded', !!s.degraded);
    clear($('#brain-text')).append(
      s.degraded
        ? 'No AI connected'
        : frag(el('b', {}, s.primary), s.chain.length > 1 ? ` +${s.chain.length - 1}` : ''),
    );
    badge.title = s.degraded
      ? 'No language model is reachable — scripts fall back to the offline template writer. Open Settings.'
      : `Answering in order: ${s.chain.join(' → ')}`;
  } catch {
    $('#brain-text').textContent = 'AI status unknown';
  }
}

/* ── AI button wrapper ────────────────────────────────────── */
/* Every "ask the AI" button shares one behaviour: it shows it is thinking,
   it cannot be double-fired, and a failure explains itself. */
async function withAI(button, fn) {
  if (!button) return fn();
  const label = button.textContent;
  button.classList.add('busy');
  button.disabled = true;
  try {
    return await fn();
  } catch (e) {
    toast(e.message || 'the AI could not answer', 'critical', 7000);
    throw e;
  } finally {
    button.classList.remove('busy');
    button.disabled = false;
    button.textContent = label;
  }
}

/* ── misc ─────────────────────────────────────────────────── */
function debounce(fn, ms = 500) {
  let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

const thumbUrl = (v) => v.thumbnail_path ? `/api/videos/${v.id}/file?kind=thumbnail` : null;

/* ── feature switches ─────────────────────────────────────── */
const FEATURE_KEY = { create: 'feature_create', clips: 'feature_clips', hunt: 'feature_hunt', live: 'feature_live' };

async function loadFeatures() {
  try { STATE.features = await api('features'); } catch { STATE.features = { groups: [], pages: {} }; }
  applyNavFeatures();
  return STATE.features;
}

function applyNavFeatures() {
  const pages = (STATE.features || {}).pages || {};
  $$('.nav-item[data-feature]').forEach((b) => b.classList.toggle('hidden', pages[b.dataset.feature] === false));
}

async function setFeature(key, on) {
  STATE.features = await api('features', { method: 'POST', body: { key, on } });
  applyNavFeatures();
  return STATE.features;
}

function featureOffNotice(view, route) {
  const sec = $(`.view[data-view="${view}"]`);
  if (!sec) return;
  const host = sec.querySelector('[id$="-panel"]') || sec;
  clear(host).append(el('div', { class: 'empty' },
    el('div', { class: 'empty-icon' }, '○'),
    el('div', { class: 'empty-title' }, 'This feature is switched off'),
    el('div', { class: 'small' }, 'Switch it on to use this page. You can change it any time in Settings → Features.'),
    el('div', { class: 'row', style: 'justify-content:center;margin-top:14px' },
      el('button', { class: 'btn btn-primary', onclick: async () => {
        await setFeature(FEATURE_KEY[route], true); toast('Switched on', 'good'); renderRoute();
      } }, 'Switch on'),
      el('button', { class: 'btn', onclick: () => go('settings') }, 'All features'))));
}

/* A toggle switch: label + description on the left, the switch on the right. */
function switchRow({ label, description = '', on = false, onChange }) {
  const input = el('input', { type: 'checkbox', checked: on });
  const row = el('label', { class: `feature-row ${on ? 'on' : ''}` },
    el('div', { style: 'flex:1;min-width:0' },
      el('div', { class: 'feature-label' }, label),
      description ? el('div', { class: 'tiny muted' }, description) : null),
    el('span', { class: 'switch' }, input, el('span', { class: 'switch-knob' })));
  input.addEventListener('change', async () => {
    input.disabled = true;
    try { await onChange(input.checked); row.classList.toggle('on', input.checked); }
    catch (e) { input.checked = !input.checked; toast(e.message, 'critical'); }
    finally { input.disabled = false; }
  });
  return row;
}
