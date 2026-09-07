/* ============================================================
   YouTube Automation Studio — control panel front-end
   Vanilla JS, no build step. Chart.js loaded via CDN.
   ============================================================ */
'use strict';

/* ── tiny DOM helpers ─────────────────────────────────────── */
const $  = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null) continue;
    if (k === 'class') n.className = v;
    else if (k === 'html') n.innerHTML = v;
    else if (k === 'dataset') Object.assign(n.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') n.addEventListener(k.slice(2), v);
    else n.setAttribute(k, v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    n.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return n;
};
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ── number / time formatting ─────────────────────────────── */
const fmtNum = (n) => {
  n = Number(n) || 0;
  if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
  if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1).replace(/\.0$/, '') + 'M';
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
  return String(n);
};
const fmtDur = (sec) => {
  sec = Math.round(Number(sec) || 0);
  if (!sec) return '–';
  const m = Math.floor(sec / 60), s = sec % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
};
// Server timestamps are naive UTC (e.g. "2026-06-30T16:03:15" with no zone). Tag
// them as UTC so the browser renders them in the VIEWER'S local time, not raw UTC.
const _utc = (iso) => (typeof iso === 'string' && iso && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(iso)) ? iso + 'Z' : iso;
const fmtTime = (iso) => {
  if (!iso) return '';
  const d = new Date(_utc(iso));
  if (isNaN(d)) return '';
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
};
const fmtDate = (iso) => {
  if (!iso) return '–';
  const d = new Date(_utc(iso));
  if (isNaN(d)) return '–';
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
};

/* ── API helper ───────────────────────────────────────────── */
async function api(path, { method = 'GET', body, query } = {}) {
  let url = path.startsWith('/') ? path : '/api/' + path;
  if (query) {
    const qs = Object.entries(query)
      .filter(([, v]) => v !== undefined && v !== null && v !== '')
      .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
      .join('&');
    if (qs) url += (url.includes('?') ? '&' : '?') + qs;
  }
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const msg = (data && (data.detail || data.error)) || res.statusText || 'Request failed';
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return data;
}

/* ── toasts ───────────────────────────────────────────────── */
function toast(message, type = 'info', ms = 4200) {
  const icon = { success: '✅', error: '⛔', warn: '⚠️', info: 'ℹ️' }[type] || 'ℹ️';
  const t = el('div', { class: `toast ${type}` }, el('span', {}, icon), el('span', {}, message));
  $('#toast-container').append(t);
  setTimeout(() => {
    t.style.animation = 'toast-out 0.3s ease forwards';
    setTimeout(() => t.remove(), 320);
  }, ms);
}

/* ── chips ────────────────────────────────────────────────── */
const chip = (val, cls) => el('span', { class: `chip ${cls || 'chip-' + val}` }, val || '–');

/* ── empty state ──────────────────────────────────────────── */
const emptyState = (icon, text, sub) =>
  el('div', { class: 'empty-state' },
    el('div', { class: 'empty-icon' }, icon),
    el('div', { class: 'empty-text' }, text),
    sub ? el('div', { class: 'empty-sub' }, sub) : null);

const spinner = () => el('div', { class: 'empty-state' }, el('span', { class: 'loading-spinner' }));

/* ── global state ─────────────────────────────────────────── */
const STATE = {
  channels: [],
  jobs: {},          // id -> job data (live)
  charts: {},        // id -> Chart instance
  stats: {},
  logBuffer: [],
};

const VIDEO_STATUSES = ['idea', 'scripted', 'voiced', 'assembled', 'ready', 'scheduled', 'uploading', 'published', 'failed'];
const CHANNEL_STATUSES = ['experimental', 'active', 'scaling', 'paused', 'archived'];
const DECISIONS = ['watch', 'keep', 'scale', 'pivot', 'kill'];

/* ============================================================
   ROUTER
   ============================================================ */
const ROUTES = {
  dashboard: renderDashboard,
  channels:  renderChannels,
  create:    renderCreate,
  videos:    renderVideos,
  kids:      renderKids,
  clips:     renderClipStudio,
  publish:   renderPublish,
  social:    renderSocial,
  research:  renderResearch,
  queue:     renderQueue,
  calendar:  renderCalendar,
  insights:  renderInsights,
  analytics: renderAnalytics,
  strategy:  renderStrategy,
  settings:  renderSettings,
};

function currentRoute() {
  const h = (location.hash || '#/dashboard').replace(/^#\/?/, '');
  const r = h.split('/')[0] || 'dashboard';
  return ROUTES[r] ? r : 'dashboard';
}

function navigate() {
  const route = currentRoute();
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.route === route));
  $$('.view').forEach((v) => v.classList.toggle('active', v.dataset.view === route));
  $('#main').scrollTop = 0;
  try { ROUTES[route](); } catch (e) { console.error(e); toast('Render error: ' + e.message, 'error'); }
}

window.addEventListener('hashchange', navigate);

/* ============================================================
   WEBSOCKET — live events
   ============================================================ */
let ws = null, wsRetry = 0;

function setWsState(state, label) {
  const dot = $('#ws-dot');
  dot.className = 'ws-dot ' + state;
  $('#ws-label').textContent = label;
}

function connectWs() {
  setWsState('connecting', 'connecting…');
  try { ws = new WebSocket('ws://' + location.host + '/ws'); }
  catch { scheduleReconnect(); return; }

  ws.onopen = () => { wsRetry = 0; setWsState('connected', 'live'); };
  ws.onclose = () => { setWsState('error', 'reconnecting…'); scheduleReconnect(); };
  ws.onerror = () => { setWsState('error', 'error'); };
  ws.onmessage = (ev) => {
    let msg; try { msg = JSON.parse(ev.data); } catch { return; }
    handleWsEvent(msg);
  };
}
function scheduleReconnect() {
  wsRetry = Math.min(wsRetry + 1, 6);
  setTimeout(connectWs, 600 * wsRetry);
}

function handleWsEvent(msg) {
  switch (msg.type) {
    case 'hello':
    case 'ping':
      break;
    case 'log':
      pushLog(msg);
      pushTicker(msg);
      break;
    case 'job_update':
      onJobUpdate(msg.data || {});
      break;
    case 'entity_update':
      onEntityUpdate(msg);
      break;
  }
}

/* ── live log console ─────────────────────────────────────── */
function pushLog(msg) {
  const entry = {
    ts: fmtTime(msg.ts),
    level: (msg.level || 'info').toLowerCase(),
    stage: msg.stage || '',
    message: msg.message || '',
  };
  STATE.logBuffer.push(entry);
  if (STATE.logBuffer.length > 400) STATE.logBuffer.shift();
  const box = $('#dash-log');
  if (box) {
    appendLogRow(box, entry);
    const rows = box.querySelectorAll('.log-entry');
    if (rows.length > 400) rows[0].remove();
    box.scrollTop = box.scrollHeight;
  }
}
function appendLogRow(box, e) {
  box.append(el('div', { class: 'log-entry' },
    el('span', { class: 'log-ts' }, e.ts),
    el('span', { class: 'log-level ' + e.level }, e.level.toUpperCase()),
    el('span', { class: 'log-stage' }, e.stage),
    el('span', { class: 'log-msg' }, e.message)));
}

/* ── live activity / notifications panel (topbar) ─────────── */
const NOTIF = { unseen: 0, pinned: false };

function pushTicker(msg) {
  const box = $('#activity-ticker');
  if (!box) return;
  const lvl = (msg.level || 'info').toLowerCase();
  const row = el('div', { class: 'notif-row' },
    el('span', { class: 'log-ts' }, fmtTime(msg.ts)),
    el('span', { class: 'log-level ' + lvl }, (msg.stage || lvl).toUpperCase()),
    el('span', { class: 'log-msg' }, msg.message || ''));
  box.prepend(row);
  while (box.children.length > 250) box.lastChild.remove();
  const panel = $('#notif-panel');
  if (panel && panel.hidden) {
    NOTIF.unseen = Math.min(99, NOTIF.unseen + 1);
    const b = $('#notif-badge');
    if (b) { b.textContent = String(NOTIF.unseen); b.hidden = false; }
  }
}

// On page load the WebSocket only streams brand-NEW events, so the Live Activity
// panel and log console would start empty after a refresh. Re-hydrate from history.
async function loadRecentActivity() {
  let evs;
  try { evs = await api('activity', { query: { limit: 200 } }); } catch (_) { return; }
  if (!Array.isArray(evs) || !evs.length) return;
  // Log console — chronological (oldest first), newest at the bottom.
  STATE.logBuffer = evs.map((e) => ({
    ts: fmtTime(e.ts), level: (e.level || 'info').toLowerCase(),
    stage: e.stage || '', message: e.message || '',
  })).slice(-400);
  const logBox = $('#dash-log');
  if (logBox) {
    logBox.innerHTML = '';
    STATE.logBuffer.forEach((e) => appendLogRow(logBox, e));
    logBox.scrollTop = logBox.scrollHeight;
  }
  // Activity ticker — newest on top (prepend in chronological order).
  const tbox = $('#activity-ticker');
  if (tbox) {
    tbox.innerHTML = '';
    evs.forEach((e) => {
      const lvl = (e.level || 'info').toLowerCase();
      tbox.prepend(el('div', { class: 'notif-row' },
        el('span', { class: 'log-ts' }, fmtTime(e.ts)),
        el('span', { class: 'log-level ' + lvl }, (e.stage || lvl).toUpperCase()),
        el('span', { class: 'log-msg' }, e.message || '')));
    });
    while (tbox.children.length > 250) tbox.lastChild.remove();
  }
}

function openNotif() {
  const p = $('#notif-panel'); if (!p) return;
  p.hidden = false; p.style.display = 'flex'; NOTIF.unseen = 0;
  const b = $('#notif-badge'); if (b) b.hidden = true;
}

// Fully close the panel (minimise to the 🔔 button) AND un-pin so it stays closed.
// Inline display:none is required because the panel's CSS sets display:flex, which
// overrides the [hidden] attribute on its own.
function closeNotif() {
  const panel = $('#notif-panel'); if (!panel) return;
  panel.hidden = true;
  panel.style.display = 'none';
  NOTIF.pinned = false;
  panel.classList.remove('pinned');
  const pin = $('#notif-pin'); if (pin) pin.classList.remove('active');
  try { localStorage.setItem('notifPinned', '0'); } catch (_) {}
}

function setupNotifications() {
  const panel = $('#notif-panel'); if (!panel) return;
  try { NOTIF.pinned = localStorage.getItem('notifPinned') === '1'; } catch (e) {}
  if (NOTIF.pinned) { panel.classList.add('pinned'); const pb = $('#notif-pin'); if (pb) pb.classList.add('active'); openNotif(); }
  else { panel.hidden = true; panel.style.display = 'none'; }

  const toggle = $('#notif-toggle');
  if (toggle) toggle.addEventListener('click', () => { if (panel.hidden) openNotif(); else closeNotif(); });
  const closeB = $('#notif-close');
  if (closeB) closeB.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); closeNotif(); });
  const clearB = $('#notif-clear');
  if (clearB) clearB.addEventListener('click', () => { const b = $('#activity-ticker'); if (b) b.innerHTML = ''; });
  const maxB = $('#notif-max');
  if (maxB) maxB.addEventListener('click', () => panel.classList.toggle('maximized'));
  const pinB = $('#notif-pin');
  if (pinB) pinB.addEventListener('click', (e) => {
    NOTIF.pinned = !NOTIF.pinned;
    panel.classList.toggle('pinned', NOTIF.pinned);
    e.currentTarget.classList.toggle('active', NOTIF.pinned);
    try { localStorage.setItem('notifPinned', NOTIF.pinned ? '1' : '0'); } catch (_) {}
    if (NOTIF.pinned) openNotif();
  });

  // drag the panel by its header
  const head = $('#notif-head');
  let drag = null;
  if (head) head.addEventListener('mousedown', (e) => {
    if (e.target.closest('.notif-btn')) return;
    const r = panel.getBoundingClientRect();
    drag = { x: e.clientX, y: e.clientY, left: r.left, top: r.top };
    e.preventDefault();
  });
  window.addEventListener('mousemove', (e) => {
    if (!drag) return;
    panel.style.left = Math.max(0, drag.left + (e.clientX - drag.x)) + 'px';
    panel.style.top = Math.max(0, drag.top + (e.clientY - drag.y)) + 'px';
    panel.style.right = 'auto';
  });
  window.addEventListener('mouseup', () => { drag = null; });
}

/* ── job updates ──────────────────────────────────────────── */
function onJobUpdate(job) {
  if (!job || job.id == null) return;
  const prev = STATE.jobs[job.id];
  STATE.jobs[job.id] = job;

  // update any rendered job cards
  updateJobCard(job);

  // running counter
  const running = Object.values(STATE.jobs).filter((j) => j.status === 'running').length;
  $('#kpi-jobs').textContent = running;

  // toast on transition to terminal
  const terminal = ['succeeded', 'failed', 'cancelled'];
  if (job.status && terminal.includes(job.status) && (!prev || prev.status !== job.status)) {
    if (job.status === 'succeeded') toast(`✓ ${job.title || 'Job'} completed`, 'success');
    else if (job.status === 'failed') toast(`${job.title || 'Job'} failed: ${job.error || 'unknown'}`, 'error', 6000);
    // refresh data lists when production jobs finish
    if (['pipeline', 'upload'].includes(job.type)) { refreshIfVisible('videos'); refreshIfVisible('dashboard'); refreshIfVisible('queue'); refreshIfVisible('calendar'); }
    if (job.type === 'research') refreshIfVisible('research');
    if (job.type === 'learn') refreshIfVisible('insights');
    if (job.type === 'portfolio') { refreshIfVisible('channels'); refreshIfVisible('dashboard'); }
    if (job.type === 'analytics') refreshIfVisible('analytics');
    loadStats();
  }

  if (currentRoute() === 'dashboard' || currentRoute() === 'create') renderJobsLists();
}

function jobCardEl(job) {
  const pct = Math.round((job.progress || 0) * 100);
  const fillCls = job.status === 'succeeded' ? 'success' : job.status === 'failed' ? 'error' : '';
  const card = el('div', { class: `job-card ${job.status || ''}`, dataset: { jobId: job.id } },
    el('div', { class: 'job-header' },
      el('span', { class: 'job-title' }, job.title || `Job #${job.id}`),
      chip(job.status, 'chip-' + (job.status || 'queued'))),
    el('div', { class: 'job-stage', dataset: { role: 'stage' } }, job.current_stage || (job.error ? job.error : '…')),
    el('div', { class: 'progress-bar' },
      el('div', { class: `progress-fill ${fillCls}`, dataset: { role: 'fill' }, style: `width:${pct}%` })));
  // Stop button on active jobs so an accidental Create/Re-run/Autopilot can be cancelled.
  if (job.status === 'running' || job.status === 'queued') {
    const hdr = card.querySelector('.job-header');
    if (hdr) {
      const btn = el('button', { class: 'btn job-stop',
        style: 'background:#c0392b;color:#fff;padding:2px 10px;font-size:12px;margin-left:auto' }, '⏹ Stop');
      btn.addEventListener('click', (e) => { e.stopPropagation(); cancelJob(job.id); });
      hdr.appendChild(btn);
    }
  }
  return card;
}

async function cancelJob(id) {
  try {
    const r = await api(`jobs/${id}/cancel`, { method: 'POST' });
    toast(r && r.ok ? `Stopping job #${id}… (finishes the current step, then aborts)` : `Job #${id} already finished`, 'info');
  } catch (e) { toast('Stop failed: ' + e.message, 'error'); }
}

function updateJobCard(job) {
  $$(`.job-card[data-job-id="${job.id}"]`).forEach((card) => {
    card.className = `job-card ${job.status || ''}`;
    const pct = Math.round((job.progress || 0) * 100);
    const fill = card.querySelector('[data-role="fill"]');
    if (fill) {
      fill.style.width = pct + '%';
      fill.className = 'progress-fill ' + (job.status === 'succeeded' ? 'success' : job.status === 'failed' ? 'error' : '');
    }
    const stage = card.querySelector('[data-role="stage"]');
    if (stage) stage.textContent = job.current_stage || (job.error || '…');
    const chipEl = card.querySelector('.chip');
    if (chipEl) { chipEl.className = 'chip chip-' + (job.status || 'queued'); chipEl.textContent = job.status || 'queued'; }
  });
}

function onEntityUpdate(msg) {
  const route = currentRoute();
  if (msg.entity === 'channel') {
    loadChannels().then(() => { if (route === 'channels') renderChannels(); });
  } else if (msg.entity === 'video') {
    if (route === 'videos') renderVideos();
    if (route === 'dashboard') loadStats();
  }
}

function refreshIfVisible(route) {
  if (currentRoute() === route && ROUTES[route]) {
    try { ROUTES[route](); } catch (e) { console.error(e); }
  }
}

/* ============================================================
   GLOBAL DATA LOADERS
   ============================================================ */
async function loadStats() {
  try {
    const s = await api('stats');
    STATE.stats = s;
    $('#kpi-channels').textContent = s.channels ?? 0;
    $('#kpi-videos').textContent = s.videos ?? 0;
    $('#kpi-published').textContent = s.published ?? 0;
    $('#kpi-jobs').textContent = s.jobs_running ?? 0;
    setBadge('badge-videos', s.videos);
    setBadge('badge-topics', s.topic_ideas);
    loadQueueCount();
    return s;
  } catch (e) { console.error(e); }
}

// Count of videos awaiting approval (drives the sidebar badge + dashboard funnel).
async function loadQueueCount() {
  try {
    const q = await api('queue');
    const n = (q || []).length;
    STATE.queueCount = n;
    setBadge('badge-queue', n);
    const sched = (q || []).filter((v) => v.status === 'scheduled' || v.scheduled_at).length;
    setBadge('badge-calendar', sched);
  } catch (e) { /* ignore */ }
}
function setBadge(id, n) {
  const b = $('#' + id);
  if (!b) return;
  if (n && n > 0) { b.textContent = n > 99 ? '99+' : n; b.hidden = false; }
  else b.hidden = true;
}

async function loadChannels() {
  try { STATE.channels = await api('channels') || []; }
  catch (e) { console.error(e); STATE.channels = []; }
  setBadge('badge-channels', STATE.channels.length);
  populateChannelSelects();
  updateMainChannelPill();
  return STATE.channels;
}

// The main/default channel (is_default flag) — falls back to the first channel.
function defaultChannel() {
  return STATE.channels.find((c) => c.is_default) || STATE.channels[0] || null;
}

function updateMainChannelPill() {
  const pill = $('#main-channel-pill'); if (!pill) return;
  const c = defaultChannel();
  if (!c) { pill.hidden = true; return; }
  pill.hidden = false;
  const name = $('#main-channel-name'); if (name) name.textContent = c.name;
  pill.onclick = () => openChannelDrawer(c.id);
}

function populateChannelSelects() {
  const opts = STATE.channels.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  const withAll = `<option value="">All channels</option>` + opts;
  [['#create-channel', opts], ['#autopilot-channel', opts],
   ['#vid-filter-channel', withAll], ['#research-channel', opts || ''],
   ['#queue-channel', withAll], ['#settings-channel', opts || ''],
   ['#insights-channel', `<option value="">All channels</option>` + opts],
   ['#analytics-channel', opts]].forEach(([sel, html]) => {
    const node = $(sel);
    if (!node) return;
    const cur = node.value;
    node.innerHTML = html;
    if (cur) node.value = cur;
  });
}

/* ============================================================
   CHART HELPERS
   ============================================================ */
const CHART_COLORS = { accent: '#4f8ef7', purple: '#7c3aed', green: '#22c55e', amber: '#f59e0b', red: '#ef4444', info: '#38bdf8', muted: '#64748b' };

function lineChart(canvasId, labels, datasets, opts = {}) {
  const ctx = $('#' + canvasId);
  if (!ctx || !window.Chart) return;
  if (STATE.charts[canvasId]) STATE.charts[canvasId].destroy();
  STATE.charts[canvasId] = new Chart(ctx, {
    type: opts.type || 'line',
    data: { labels, datasets },
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: datasets.length > 1, labels: { color: '#94a3b8', boxWidth: 12, font: { size: 11 } } },
        tooltip: { backgroundColor: '#161b28', borderColor: 'rgba(255,255,255,0.1)', borderWidth: 1, titleColor: '#e2e8f0', bodyColor: '#94a3b8' },
      },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { color: '#64748b', font: { size: 10 } } },
        y: { grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { color: '#64748b', font: { size: 10 } }, beginAtZero: true },
      },
      ...opts.chartOptions,
    },
  });
}

const ds = (label, data, color, fill = true) => ({
  label, data,
  borderColor: color, backgroundColor: fill ? color + '22' : color,
  fill, tension: 0.3, pointRadius: 2, pointHoverRadius: 4, borderWidth: 2,
});

/* ============================================================
   1. DASHBOARD
   ============================================================ */
async function renderDashboard() {
  // KPI cards
  const s = STATE.stats || {};
  const kpis = [
    ['Channels', s.channels ?? 0, '📺', `${s.active_channels ?? 0} active`],
    ['Videos', s.videos ?? 0, '🎞️', `${s.published ?? 0} published`],
    ['Running Jobs', s.jobs_running ?? 0, '⚙️', 'in pipeline'],
    ['Insights', s.insights ?? 0, '💡', `${s.topic_ideas ?? 0} topic ideas`],
  ];
  const grid = $('#dash-kpis');
  grid.innerHTML = '';
  kpis.forEach(([name, num, icon, sub]) => grid.append(
    el('div', { class: 'kpi-card' },
      el('div', { class: 'kpi-top' }, el('span', { class: 'kpi-name' }, name), el('span', { class: 'kpi-icon-big' }, icon)),
      el('div', { class: 'kpi-num' }, fmtNum(num)),
      el('div', { class: 'kpi-sub' }, sub))));

  // rebuild log from buffer
  const logBox = $('#dash-log');
  logBox.innerHTML = '';
  if (!STATE.logBuffer.length) logBox.append(el('div', { class: 'log-entry' }, el('span', { class: 'log-msg text-muted' }, 'Waiting for pipeline activity…')));
  else STATE.logBuffer.forEach((e) => appendLogRow(logBox, e));
  logBox.scrollTop = logBox.scrollHeight;

  renderJobsLists();
  loadDashPortfolio();
  loadDashChart();
  loadPipelineFunnel();
}

/* ── production pipeline funnel (idea → published) + queue count ── */
async function loadPipelineFunnel() {
  let host = $('#dash-funnel');
  if (!host) {
    // inject the funnel card right after the KPI grid, once
    const card = el('div', { class: 'card', id: 'dash-funnel-card' },
      el('div', { class: 'card-header' },
        el('div', { class: 'card-title' }, 'Production Pipeline'),
        el('a', { class: 'text-sm', href: '#/queue', id: 'dash-funnel-queue' }, '')),
      el('div', { class: 'funnel', id: 'dash-funnel' }));
    const kpis = $('#dash-kpis');
    if (kpis && kpis.parentNode) kpis.parentNode.insertBefore(card, kpis.nextSibling);
    host = $('#dash-funnel');
  }
  if (!host) return;
  try {
    const vids = await api('videos', { query: { limit: 1000 } });
    const counts = {};
    (vids || []).forEach((v) => { counts[v.status] = (counts[v.status] || 0) + 1; });
    const approved = (vids || []).filter((v) => v.approved).length;
    const stages = [
      ['idea', 'Idea', '💭', ['idea']],
      ['scripted', 'Scripted', '📝', ['scripted', 'voiced']],
      ['ready', 'Ready', '🎬', ['ready', 'assembled']],
      ['approved', 'Approved', '✅', null],
      ['scheduled', 'Scheduled', '📅', ['scheduled']],
      ['published', 'Published', '🚀', ['published']],
    ];
    host.innerHTML = '';
    const total = (vids || []).length || 1;
    stages.forEach(([key, label, icon, statuses]) => {
      const n = statuses ? statuses.reduce((a, s) => a + (counts[s] || 0), 0) : approved;
      const pct = Math.round((n / total) * 100);
      host.append(el('div', { class: 'funnel-step' },
        el('div', { class: 'funnel-icon' }, icon),
        el('div', { class: 'funnel-num' }, fmtNum(n)),
        el('div', { class: 'funnel-label' }, label),
        el('div', { class: 'funnel-bar' }, el('div', { class: 'funnel-fill', style: `width:${pct}%` }))));
    });
    const ql = $('#dash-funnel-queue');
    if (ql) ql.textContent = (STATE.queueCount || 0) + ' awaiting approval →';
  } catch (e) { host.innerHTML = ''; host.append(emptyState('⛔', 'Failed to load pipeline', e.message)); }
}

function renderJobsLists() {
  const jobs = Object.values(STATE.jobs).sort((a, b) => (b.id || 0) - (a.id || 0));
  const active = jobs.filter((j) => ['queued', 'running'].includes(j.status));
  const recent = jobs.slice(0, 8);

  const dj = $('#dash-jobs');
  if (dj) {
    dj.innerHTML = '';
    const show = active.length ? active : recent;
    if (!show.length) dj.append(emptyState('💤', 'No active jobs', 'Produce a video to see live progress'));
    else show.forEach((j) => dj.append(jobCardEl(j)));
    const c = $('#dash-jobs-count'); if (c) c.textContent = `${active.length} active`;
  }
  const cj = $('#create-jobs');
  if (cj) {
    cj.innerHTML = '';
    if (!recent.length) cj.append(emptyState('💤', 'No jobs yet'));
    else recent.forEach((j) => cj.append(jobCardEl(j)));
  }
}

async function loadDashPortfolio() {
  const tbody = $('#dash-portfolio');
  try {
    const { channels } = await api('portfolio');
    tbody.innerHTML = '';
    if (!channels || !channels.length) {
      tbody.append(el('tr', {}, el('td', { colspan: '7' }, emptyState('📭', 'No channels yet'))));
      return;
    }
    channels.forEach((c) => {
      const stats = c.stats || {};
      tbody.append(el('tr', {},
        el('td', {}, el('strong', {}, c.name)),
        el('td', { class: 'text-muted text-sm' }, c.niche || '–'),
        el('td', {}, chip(c.status, 'chip-' + c.status)),
        el('td', {}, healthBadge(c.health_score)),
        el('td', {}, chip(c.decision, 'chip-' + c.decision)),
        el('td', {}, fmtNum(stats.videos)),
        el('td', {}, fmtNum(stats.total_views))));
    });
  } catch (e) { tbody.innerHTML = ''; tbody.append(el('tr', {}, el('td', { colspan: '7' }, 'Failed to load portfolio'))); }
}

function healthBadge(score) {
  const v = Math.round(Number(score) || 0);
  const color = v >= 70 ? CHART_COLORS.green : v >= 40 ? CHART_COLORS.amber : CHART_COLORS.red;
  return el('div', { class: 'flex-row', style: 'gap:6px;' },
    el('span', { class: 'fw-700', style: `color:${color}` }, v),
    el('div', { class: 'health-bar', style: 'width:60px;' },
      el('div', { class: 'health-fill', style: `width:${v}%;background:${color}` })));
}

async function loadDashChart() {
  // Build a cumulative published-over-time series from all videos
  try {
    const videos = await api('videos', { query: { limit: 500 } });
    const pub = (videos || []).filter((v) => v.published_at).sort((a, b) => new Date(a.published_at) - new Date(b.published_at));
    if (!pub.length) {
      // fall back to created videos for a sense of growth
      const created = (videos || []).slice().reverse();
      const labels = created.map((v) => fmtDate(v.created_at));
      const data = created.map((_, i) => i + 1);
      lineChart('dash-chart', labels.length ? labels : ['—'], [ds('Videos created', data.length ? data : [0], CHART_COLORS.accent)]);
      return;
    }
    const labels = pub.map((v) => fmtDate(v.published_at));
    const data = pub.map((_, i) => i + 1);
    lineChart('dash-chart', labels, [ds('Published', data, CHART_COLORS.green)]);
  } catch (e) { console.error(e); }
}

/* ============================================================
   2. CHANNELS / PORTFOLIO
   ============================================================ */
async function renderChannels() {
  const grid = $('#channels-grid');
  grid.innerHTML = '';
  grid.append(spinner());
  await loadChannels();
  grid.innerHTML = '';
  if (!STATE.channels.length) {
    grid.append(emptyState('📺', 'No channels yet', 'Create your first channel to start producing'));
    return;
  }
  STATE.channels.forEach((c) => grid.append(channelCard(c)));
}

function channelCard(c) {
  const stats = c.stats || {};
  const health = Math.round(Number(c.health_score) || 0);
  const hColor = health >= 70 ? CHART_COLORS.green : health >= 40 ? CHART_COLORS.amber : CHART_COLORS.red;
  const initial = (c.name || '?').trim().charAt(0).toUpperCase();

  const card = el('div', { class: 'channel-card' },
    el('div', { class: 'flex-row' },
      el('div', { class: 'channel-avatar' }, initial),
      el('div', { style: 'flex:1;min-width:0;' },
        el('div', { class: 'channel-name', style: 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' }, c.name),
        el('div', { class: 'channel-niche' }, c.niche || 'no niche')),
      chip(c.status, 'chip-' + c.status)),
    el('div', { class: 'flex-row', style: 'gap:8px;' },
      chip(c.decision, 'chip-' + c.decision),
      el('span', { class: 'text-sm text-muted ml-auto' }, `Health ${health}`)),
    el('div', { class: 'health-bar' }, el('div', { class: 'health-fill', style: `width:${health}%;background:${hColor}` })),
    el('div', { class: 'channel-stats' },
      stat(stats.videos, 'Videos'),
      stat(stats.published, 'Published'),
      stat(fmtNum(stats.total_views), 'Views')),
    el('div', { class: 'video-actions' },
      actBtn('🎬 Autopilot', 'btn-success', (e) => { e.stopPropagation(); openAutopilotModal(c); }),
      actBtn('🔍 Research', 'btn-secondary', (e) => { e.stopPropagation(); runResearch(c.id, 8); }),
      actBtn('✎ Edit', 'btn-secondary', (e) => { e.stopPropagation(); openChannelEdit(c); })));

  card.addEventListener('click', () => openChannelDrawer(c.id));
  return card;
}

const stat = (num, label) => el('div', { class: 'channel-stat' },
  el('div', { class: 'stat-num' }, num == null ? '0' : num),
  el('div', { class: 'stat-label' }, label));

const actBtn = (label, cls, onClick) => el('button', { class: `btn ${cls} btn-sm`, onclick: onClick }, label);

/* ── channel detail drawer ────────────────────────────────── */
async function openChannelDrawer(cid) {
  const overlay = $('#drawer-overlay'), drawer = $('#drawer');
  overlay.classList.add('open'); drawer.classList.add('open');
  $('#drawer-title').textContent = 'Loading…';
  const body = $('#drawer-body');
  body.innerHTML = ''; body.append(spinner());
  try {
    const d = await api(`channels/${cid}`);
    const c = d.channel, st = d.stats || {};
    $('#drawer-title').textContent = c.name;
    body.innerHTML = '';

    body.append(el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:8px;' },
      chip(c.status, 'chip-' + c.status), chip(c.decision, 'chip-' + c.decision),
      el('span', { class: 'text-sm text-muted' }, `Health ${Math.round(c.health_score || 0)} · ${c.cadence_per_week}/wk · priority ${c.priority}`)));

    if (c.concept) body.append(el('div', { class: 'card' }, el('div', { class: 'card-title', style: 'margin-bottom:6px;' }, 'Concept'), el('div', { class: 'text-sm' }, c.concept)));
    if (c.decision_reason) body.append(el('div', { class: 'insight-rec text-sm' }, '💬 ' + c.decision_reason));

    // Identity: handle + default flag
    const cs = c.settings || {};
    const handle = cs.handle || c.handle || '';
    if (handle || c.is_default || c.language) {
      body.append(el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:8px;' },
        handle ? el('span', { class: 'chip chip-scale' }, handle.startsWith('@') ? handle : '@' + handle) : null,
        c.is_default ? el('span', { class: 'chip chip-keep' }, '★ default channel') : null,
        c.language ? el('span', { class: 'chip chip-archived' }, c.language) : null));
    }

    body.append(el('div', { class: 'grid-3' },
      miniStat(st.videos, 'Videos'), miniStat(st.published, 'Published'), miniStat(fmtNum(st.total_views), 'Views')));

    // Bulk operations
    body.append(sectionTitle('Bulk Operations'));
    body.append(el('div', { class: 'video-actions' },
      actBtn('🎬 Autopilot', 'btn-success', () => openAutopilotModal(c)),
      actBtn('🔢 Produce N from ideas', 'btn-success', () => openProduceTopicsModal(c)),
      actBtn('🔍 Research more', 'btn-secondary', () => runResearch(c.id, 12)),
      actBtn('♻ Regenerate all', 'btn-secondary', () => regenerateChannel(c.id)),
      actBtn('✎ Edit', 'btn-secondary', () => openChannelEdit(c)),
      actBtn('🗄️ Archive', 'btn-danger', () => archiveChannel(c.id))));

    // Evergreen tags (per-channel, editable)
    const tags = cs.tags || c.tags || [];
    body.append(sectionTitle(`Evergreen Tags (${tags.length})`));
    const tagsBox = el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:5px;' });
    if (tags.length) tags.forEach((t) => tagsBox.append(el('span', { class: 'chip chip-queued' }, t)));
    else tagsBox.append(el('span', { class: 'text-sm text-muted' }, 'No evergreen tags — set them in Settings → Channel Configuration.'));
    body.append(tagsBox);

    // Description template
    const dtpl = cs.description_template || c.description_template || c.description || '';
    body.append(sectionTitle('Description Template'));
    body.append(el('pre', { class: 'queue-desc' }, dtpl || '(none set yet)'));

    // Videos
    body.append(sectionTitle(`Recent Videos (${(d.videos || []).length})`));
    if (!d.videos || !d.videos.length) body.append(emptyState('🎞️', 'No videos yet'));
    else d.videos.slice(0, 12).forEach((v) => body.append(drawerVideoRow(v)));

    // Insights
    body.append(sectionTitle(`Insights (${(d.insights || []).length})`));
    if (!d.insights || !d.insights.length) body.append(el('div', { class: 'text-sm text-muted' }, 'No insights learned yet.'));
    else d.insights.slice(0, 8).forEach((i) => body.append(insightCard(i, false)));

    // Reviews
    if (d.reviews && d.reviews.length) {
      body.append(sectionTitle(`Portfolio Reviews (${d.reviews.length})`));
      d.reviews.slice(0, 6).forEach((r) => body.append(
        el('div', { class: 'topic-card' },
          el('div', { class: 'flex-row' }, chip(r.decision, 'chip-' + r.decision), el('span', { class: 'text-sm text-muted ml-auto' }, `Health ${Math.round(r.health_score || 0)} · ${fmtDate(r.ts)}`)),
          r.reason ? el('div', { class: 'text-sm', style: 'margin-top:6px;' }, r.reason) : null,
          (r.recommended_actions || []).length ? el('ul', { class: 'text-sm text-muted', style: 'margin:6px 0 0 16px;' }, ...r.recommended_actions.map((a) => el('li', {}, a))) : null)));
    }

    // Analytics
    if (d.analytics && d.analytics.length) {
      body.append(sectionTitle('Channel Analytics'));
      const a = d.analytics.slice().reverse();
      const wrap = el('div', { class: 'chart-container' }, el('canvas', { id: 'drawer-an-chart' }));
      body.append(el('div', { class: 'card' }, wrap));
      setTimeout(() => lineChart('drawer-an-chart', a.map((x) => fmtDate(x.ts)),
        [ds('Subscribers', a.map((x) => x.subscribers), CHART_COLORS.accent), ds('Total views', a.map((x) => x.total_views), CHART_COLORS.green, false)]), 30);
    }
  } catch (e) {
    body.innerHTML = ''; body.append(emptyState('⛔', 'Failed to load', e.message));
  }
}

const miniStat = (num, label) => el('div', { class: 'channel-stat' },
  el('div', { class: 'stat-num' }, num == null ? '0' : num), el('div', { class: 'stat-label' }, label));
const sectionTitle = (t) => el('div', { class: 'card-title', style: 'margin-top:6px;' }, t);

function drawerVideoRow(v) {
  return el('div', { class: 'topic-card', style: 'cursor:pointer;', onclick: () => openVideoModal(v.id) },
    el('div', { class: 'flex-row' },
      el('span', { class: 'topic-title', style: 'flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' }, v.title || v.topic || 'Untitled'),
      chip(v.status, 'chip-' + v.status)),
    el('div', { class: 'topic-scores' },
      el('span', {}, v.fmt), v.duration_sec ? el('span', {}, fmtDur(v.duration_sec)) : null, el('span', {}, '#' + v.id)));
}

function closeDrawer() { $('#drawer-overlay').classList.remove('open'); $('#drawer').classList.remove('open'); }

/* ── channel create / edit ────────────────────────────────── */
function openChannelCreate() {
  openModal('New Channel', channelForm(), false);
}
function openChannelEdit(c) {
  openModal('Edit Channel', channelForm(c), false);
}

function channelForm(c) {
  const isEdit = !!c;
  c = c || {};
  const f = el('form', { class: 'flex-col', style: 'gap:12px;' },
    field('Name', el('input', { class: 'form-control', name: 'name', value: c.name || '', required: 'required' })),
    el('div', { class: 'form-row' },
      field('Niche', el('input', { class: 'form-control', name: 'niche', value: c.niche || '' })),
      field('Language', el('input', { class: 'form-control', name: 'language', value: c.language || 'en' }))),
    field('Concept', el('textarea', { class: 'form-control', name: 'concept' }, c.concept || '')),
    field('Persona', el('input', { class: 'form-control', name: 'persona', value: c.persona || '', placeholder: 'e.g. calm documentary narrator' })),
    field('Target Audience', el('input', { class: 'form-control', name: 'target_audience', value: c.target_audience || '' })),
    el('div', { class: 'form-row cols-3' },
      field('Cadence/wk', el('input', { class: 'form-control', type: 'number', name: 'cadence_per_week', value: c.cadence_per_week ?? 3, min: '0' })),
      field('Priority', el('input', { class: 'form-control', type: 'number', name: 'priority', value: c.priority ?? 1, min: '1' })),
      field('Trial videos', el('input', { class: 'form-control', type: 'number', name: 'trial_target_videos', value: c.trial_target_videos ?? 8, min: '1' }))));

  if (isEdit) {
    f.append(el('div', { class: 'form-row' },
      field('Status', selectFrom('status', CHANNEL_STATUSES, c.status)),
      field('Decision', selectFrom('decision', DECISIONS, c.decision))));
    f.append(field('Decision reason', el('input', { class: 'form-control', name: 'decision_reason', value: c.decision_reason || '' })));
  }
  f.append(el('button', { class: 'btn btn-primary btn-lg', type: 'submit' }, isEdit ? 'Save Changes' : 'Create Channel'));

  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const data = formData(f);
    ['cadence_per_week', 'priority', 'trial_target_videos'].forEach((k) => { if (data[k] != null) data[k] = parseInt(data[k], 10) || 0; });
    try {
      if (isEdit) { await api(`channels/${c.id}`, { method: 'PATCH', body: data }); toast('Channel updated', 'success'); }
      else { await api('channels', { method: 'POST', body: data }); toast('Channel created', 'success'); }
      closeModal();
      await loadChannels(); await loadStats();
      if (currentRoute() === 'channels') renderChannels();
      if ($('#drawer').classList.contains('open') && isEdit) openChannelDrawer(c.id);
    } catch (err) { toast(err.message, 'error'); }
  });
  return f;
}

const field = (label, control) => el('div', { class: 'form-group' }, el('label', { class: 'form-label' }, label), control);
const selectFrom = (name, options, selected) =>
  el('select', { class: 'form-control', name },
    ...options.map((o) => el('option', { value: o, ...(o === selected ? { selected: 'selected' } : {}) }, o)));

function formData(form) {
  const out = {};
  new FormData(form).forEach((v, k) => { out[k] = v; });
  // checkboxes not in FormData when unchecked — handle explicitly
  $$('input[type="checkbox"]', form).forEach((cb) => { out[cb.name] = cb.checked; });
  return out;
}

async function archiveChannel(cid) {
  if (!confirm('Archive this channel? It will be marked archived & killed.')) return;
  try {
    await api(`channels/${cid}`, { method: 'DELETE' });
    toast('Channel archived', 'success');
    closeDrawer();
    await loadChannels(); await loadStats();
    if (currentRoute() === 'channels') renderChannels();
  } catch (e) { toast(e.message, 'error'); }
}

async function runPortfolioReview() {
  try { const r = await api('portfolio/review', { method: 'POST' }); toast('Portfolio review started (job #' + r.job_id + ')', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}

async function regenerateChannel(cid) {
  if (!confirm('Regenerate (re-render) EVERY video on this channel?\n\nThis re-runs voice/visuals/render for each video and uses time. Existing scripts are reused.')) return;
  try { const r = await api(`channels/${cid}/regenerate`, { method: 'POST' }); toast(`Regenerating ${r.count || 0} video${r.count === 1 ? '' : 's'}…`, 'info'); loadStats(); }
  catch (e) { toast(e.message, 'error'); }
}

function openProduceTopicsModal(c) {
  const f = el('form', { class: 'flex-col', style: 'gap:14px;' },
    el('p', { class: 'text-sm text-muted' }, `Produce videos from ${esc(c.name)}'s top suggested research topics.`),
    el('div', { class: 'form-row cols-3' },
      field('Count', el('input', { class: 'form-control', type: 'number', name: 'count', value: '3', min: '1', max: '50' })),
      field('Format', selectFrom('fmt', ['long', 'short'], 'long')),
      field('Publish', el('label', { class: 'form-check', style: 'margin-top:24px;' }, el('input', { type: 'checkbox', name: 'publish' }), ' Yes'))),
    el('button', { class: 'btn btn-success btn-lg', type: 'submit' }, '🔢 Produce from ideas'));
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(f);
    try {
      const r = await api(`channels/${c.id}/produce_topics`, { method: 'POST', body: { count: parseInt(d.count, 10) || 1, fmt: d.fmt, publish: !!d.publish } });
      toast(`Producing ${r.count || 0} video${r.count === 1 ? '' : 's'} from ideas`, 'success');
      closeModal(); loadStats();
    } catch (err) { toast(err.message, 'error'); }
  });
  openModal(`Produce from ideas — ${c.name}`, f, false);
}

async function runResearch(channelId, n) {
  if (!channelId) { toast('Pick a channel first', 'warn'); return; }
  try { const r = await api('research', { method: 'POST', body: { channel_id: Number(channelId), n: Number(n) || 10 } }); toast('Research started (job #' + r.job_id + ')', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}

/* ── autopilot modal ──────────────────────────────────────── */
function openAutopilotModal(c) {
  const f = el('form', { class: 'flex-col', style: 'gap:14px;' },
    el('p', { class: 'text-sm text-muted' }, `Auto-produce a batch of videos for ${esc(c.name)}.`),
    el('div', { class: 'form-row cols-3' },
      field('Count', el('input', { class: 'form-control', type: 'number', name: 'count', value: '3', min: '1', max: '20' })),
      field('Format', selectFrom('fmt', ['long', 'short'], 'long')),
      field('Publish', el('label', { class: 'form-check', style: 'margin-top:24px;' }, el('input', { type: 'checkbox', name: 'publish' }), ' Yes'))),
    el('button', { class: 'btn btn-success btn-lg', type: 'submit' }, '🚀 Launch Autopilot'));
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(f);
    try {
      const r = await api('autopilot', { method: 'POST', body: { channel_id: c.id, count: parseInt(d.count, 10) || 1, fmt: d.fmt, publish: !!d.publish } });
      toast(`Autopilot launched — ${(r.job_ids || []).length} jobs queued`, 'success');
      closeModal();
    } catch (err) { toast(err.message, 'error'); }
  });
  openModal(`Autopilot — ${c.name}`, f, false);
}

/* ============================================================
   3. CREATE
   ============================================================ */
function renderCreate() {
  loadChannels();
  renderJobsLists();

  const cf = $('#create-form');
  if (cf && !cf.dataset.bound) {
    cf.dataset.bound = '1';
    cf.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(cf);
      if (!d.channel_id) { toast('Pick a channel', 'warn'); return; }
      const body = {
        channel_id: Number(d.channel_id), fmt: d.fmt, privacy: d.privacy,
        topic: d.topic || null, title: d.title || null,
        publish: !!d.publish, make_short: !!d.make_short,
      };
      try {
        const r = await api('videos', { method: 'POST', body });
        toast(`Video #${r.video_id} queued (job #${r.job_id})`, 'success');
        cf.reset();
        await loadStats();
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  const af = $('#autopilot-form');
  if (af && !af.dataset.bound) {
    af.dataset.bound = '1';
    af.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(af);
      if (!d.channel_id) { toast('Pick a channel', 'warn'); return; }
      try {
        const r = await api('autopilot', { method: 'POST', body: { channel_id: Number(d.channel_id), count: parseInt(d.count, 10) || 1, fmt: d.fmt, publish: !!d.publish } });
        toast(`Autopilot launched — ${(r.job_ids || []).length} jobs`, 'success');
      } catch (err) { toast(err.message, 'error'); }
    });
  }
}

/* ============================================================
   4. VIDEOS
   ============================================================ */
function renderVideos() {
  loadChannels();
  // populate status filter once
  const sf = $('#vid-filter-status');
  if (sf && sf.options.length <= 1) VIDEO_STATUSES.forEach((s) => sf.append(el('option', { value: s }, s)));

  ['vid-filter-channel', 'vid-filter-status', 'vid-filter-fmt'].forEach((id) => {
    const n = $('#' + id);
    if (n && !n.dataset.bound) { n.dataset.bound = '1'; n.addEventListener('change', loadVideos); }
  });
  const search = $('#vid-search');
  if (search && !search.dataset.bound) {
    search.dataset.bound = '1';
    let t = null;
    search.addEventListener('input', () => { clearTimeout(t); t = setTimeout(renderVideoGrid, 180); });
  }
  const rb = $('#vid-refresh');
  if (rb && !rb.dataset.bound) { rb.dataset.bound = '1'; rb.addEventListener('click', loadVideos); }
  loadVideos();
}

async function loadVideos() {
  const grid = $('#videos-grid');
  grid.innerHTML = ''; grid.append(spinner());
  const query = {
    channel_id: $('#vid-filter-channel').value || undefined,
    status: $('#vid-filter-status').value || undefined,
    fmt: $('#vid-filter-fmt').value || undefined,
    limit: 200,
  };
  try {
    STATE.videos = await api('videos', { query }) || [];
    renderVideoGrid();
  } catch (e) { grid.innerHTML = ''; grid.append(emptyState('⛔', 'Failed to load', e.message)); }
}

// Render the cached video list with the current client-side search filter applied.
function renderVideoGrid() {
  const grid = $('#videos-grid');
  if (!grid) return;
  const q = ($('#vid-search') && $('#vid-search').value || '').trim().toLowerCase();
  let vids = STATE.videos || [];
  if (q) vids = vids.filter((v) => (v.title || v.topic || '').toLowerCase().includes(q));
  grid.innerHTML = '';
  if (!vids.length) { grid.append(emptyState('🎞️', q ? 'No videos match your search' : 'No videos match', 'Adjust filters or produce a new video')); return; }
  vids.forEach((v) => grid.append(videoCard(v)));
}

/* ── Kids Studio ───────────────────────────────────────────── */
const KIDS = { channelId: 9 };
async function renderKids() {
  if (!STATE.channels || !STATE.channels.length) { try { await loadChannels(); } catch (_) {} }
  const ch = (STATE.channels || []).find((c) => c.kind === 'kids_song');
  KIDS.channelId = ch ? ch.id : 9;
  const m = $('#kids-mascot');
  if (m) {
    m.innerHTML = '';
    const img = el('img', { src: `/api/kids/${KIDS.channelId}/mascot?ts=${Date.now()}`, alt: 'mascot',
      style: 'max-width:230px;max-height:230px;border-radius:14px;background:#0e1726;padding:6px;' });
    img.addEventListener('error', () => img.replaceWith(el('div', { class: 'text-sm text-muted' }, 'No mascot set — click “New mascot”.')));
    m.append(img);
  }
  const rm = $('#kids-render-mode');
  if (rm) { const st = (ch && ch.settings) || {}; rm.textContent = `Mode: ${st.render_mode || 'slideshow'} · mascot ${st.character_png ? '✓' : '—'} · ${st.bpm || 112} BPM`; }
  const f = $('#kids-form');
  if (f && !f.dataset.bound) { f.dataset.bound = '1'; f.addEventListener('submit', (e) => { e.preventDefault(); produceKidsSong((formData(f).topic || '').trim()); }); }
  [['#kids-refresh', () => loadKidsVideos()], ['#kids-regen-char', () => regenKids('character')],
   ['#kids-regen-scene', () => regenKids('scene')]].forEach(([sel, fn]) => {
    const n = $(sel); if (n && !n.dataset.bound) { n.dataset.bound = '1'; n.addEventListener('click', fn); }
  });
  loadKidsVideos();
}
async function loadKidsVideos() {
  const grid = $('#kids-grid'); if (!grid) return;
  grid.innerHTML = ''; grid.append(spinner());
  try {
    const vids = await api('videos', { query: { channel_id: KIDS.channelId, limit: 100 } }) || [];
    grid.innerHTML = '';
    if (!vids.length) grid.append(emptyState('🎵', 'No kids videos yet', 'Create one above — the mascot will sing it'));
    else vids.forEach((v) => grid.append(videoCard(v)));
  } catch (e) { grid.innerHTML = ''; grid.append(emptyState('⛔', 'Failed to load', e.message)); }
}
async function produceKidsSong(topic) {
  if (!topic) { toast('Type a song idea first', 'warn'); return; }
  try {
    const r = await api('videos', { method: 'POST', body: { channel_id: KIDS.channelId, fmt: 'long', topic, publish: false } });
    toast('🎬 Producing “' + topic + '” — the mascot is recording (job #' + r.job_id + ')', 'info');
    const f = $('#kids-form'); if (f) f.reset();
    setTimeout(loadKidsVideos, 1500);
  } catch (e) { toast(e.message, 'error'); }
}
async function regenKids(kind) {
  try { await api(`kids/${KIDS.channelId}/regen?kind=${kind}`, { method: 'POST' }); toast('🎨 Regenerating ' + kind + '… hit Refresh in ~30s', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}

async function approveVideoQuick(vid) {
  try {
    const r = await api(`videos/${vid}/approve`, { method: 'POST', body: { publish_short: true } });
    toast((r && r.note) || 'Approved', 'success', 4500);
    loadVideos(); loadStats();
  } catch (e) { toast(e.message, 'error'); }
}
async function rejectVideoQuick(vid) {
  try { await api(`videos/${vid}/reject`, { method: 'POST' }); toast('Video rejected', 'info'); loadVideos(); loadStats(); }
  catch (e) { toast(e.message, 'error'); }
}

function videoCard(v) {
  const hasThumb = ['ready', 'published', 'scheduled', 'uploading', 'assembled'].includes(v.status) || v.thumbnail_path;
  const playable = ['ready', 'published', 'scheduled', 'uploading', 'assembled'].includes(v.status) || v.video_path;

  const thumb = el('div', { class: 'video-thumb' });
  if (hasThumb) {
    const img = el('img', { src: `/api/videos/${v.id}/file?kind=thumbnail`, alt: '', loading: 'lazy' });
    img.addEventListener('error', () => { img.remove(); thumb.append(document.createTextNode('🎬')); });
    thumb.append(img);
  } else thumb.append(document.createTextNode(v.fmt === 'short' ? '📱' : '🎬'));
  if (v.duration_sec) thumb.append(el('div', { class: 'video-duration' }, fmtDur(v.duration_sec)));

  const ch = STATE.channels.find((c) => c.id === v.channel_id);

  const reviewable = ['ready', 'assembled', 'scheduled'].includes(v.status) && !v.youtube_video_id;
  // Unfinished videos (script/voice done but not fully rendered) can be CONTINUED
  // from where they stopped instead of re-running the whole pipeline.
  const resumable = ['scripted', 'voiced', 'assembled', 'failed'].includes(v.status) && !v.youtube_video_id;
  const actions = el('div', { class: 'video-actions' },
    actBtn('▶ View', 'btn-secondary', () => openVideoModal(v.id)));
  if (resumable) actions.append(actBtn('⏭ Continue', 'btn-primary', () => resumeVideo(v.id)));
  actions.append(actBtn('↻ Re-run', 'btn-secondary', () => rerunVideo(v.id)));
  if (reviewable && !v.approved) actions.append(actBtn('✓ Approve', 'btn-success', () => approveVideoQuick(v.id)));
  if (reviewable) actions.append(actBtn('✗ Reject', 'btn-danger', () => rejectVideoQuick(v.id)));
  if (['ready', 'assembled', 'failed', 'published'].includes(v.status))
    actions.append(actBtn('⬆ Upload', 'btn-success', () => openUploadModal(v)));
  actions.append(actBtn('🗑', 'btn-danger', () => deleteVideo(v.id)));

  return el('div', { class: 'video-card', dataset: { videoId: v.id } },
    thumb,
    el('div', { class: 'video-info' },
      el('div', { class: 'flex-row', style: 'margin-bottom:6px;flex-wrap:wrap;gap:6px;' },
        chip(v.status, 'chip-' + v.status),
        v.approved ? el('span', { class: 'chip chip-keep' }, '✓ approved') : null,
        v.scheduled_at ? el('span', { class: 'chip chip-scheduled' }, '📅') : null,
        el('span', { class: 'text-sm text-muted ml-auto' }, v.fmt)),
      el('div', { class: 'video-title' }, v.title || v.topic || 'Untitled'),
      el('div', { class: 'text-sm text-muted' }, ch ? ch.name : '—'),
      actions));
}

async function rerunVideo(vid) {
  if (!confirm('Re-run this video?\n\nThis starts a NEW full generation job (script → voice → images → render) and uses time + image generations. You can press ⏹ Stop on the job to cancel.')) return;
  try { const r = await api(`videos/${vid}/rerun`, { method: 'POST' }); toast('Re-run started (job #' + r.job_id + ')', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}
async function resumeVideo(vid) {
  // No confirm — this is a safe, cheap action: it only runs the stages that are still missing.
  try {
    const r = await api(`videos/${vid}/resume`, { method: 'POST' });
    toast('Continuing video — finishing the missing stages (job #' + r.job_id + ')', 'info');
    setTimeout(loadVideos, 800);
  } catch (e) { toast(e.message, 'error'); }
}
async function deleteVideo(vid) {
  if (!confirm('Delete this video permanently?')) return;
  try { await api(`videos/${vid}`, { method: 'DELETE' }); toast('Video deleted', 'success'); loadVideos(); loadStats(); }
  catch (e) { toast(e.message, 'error'); }
}

function openUploadModal(v) {
  const f = el('form', { class: 'flex-col', style: 'gap:14px;' },
    field('Privacy', selectFrom('privacy', ['private', 'unlisted', 'public'], v.privacy || 'private')),
    field('Publish derived Short', el('label', { class: 'form-check' }, el('input', { type: 'checkbox', name: 'publish_short', checked: 'checked' }), ' Yes')),
    el('button', { class: 'btn btn-success btn-lg', type: 'submit' }, '⬆ Upload to YouTube'));
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(f);
    try { const r = await api(`videos/${v.id}/upload`, { method: 'POST', body: { privacy: d.privacy, publish_short: !!d.publish_short } }); toast('Upload started (job #' + r.job_id + ')', 'info'); closeModal(); }
    catch (err) { toast(err.message, 'error'); }
  });
  openModal('Upload — ' + (v.title || v.topic || 'Video'), f, false);
}

/* ── video detail modal (script + assets + player) ────────── */
async function openVideoModal(vid) {
  openModal('Loading…', spinner(), true);
  try {
    const d = await api(`videos/${vid}`);
    const v = d.video;
    $('#modal-title').textContent = v.title || v.topic || 'Video #' + vid;
    const body = $('#modal-body');
    body.innerHTML = '';

    body.append(el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:8px;margin-bottom:14px;' },
      chip(v.status, 'chip-' + v.status), el('span', { class: 'text-sm text-muted' }, v.fmt),
      v.duration_sec ? el('span', { class: 'text-sm text-muted' }, fmtDur(v.duration_sec)) : null,
      v.youtube_video_id ? el('a', { href: 'https://youtu.be/' + v.youtube_video_id, target: '_blank' }, '↗ YouTube') : null));

    // players
    const playable = v.video_path || ['ready', 'published', 'uploading', 'scheduled', 'assembled'].includes(v.status);
    if (playable) {
      body.append(el('div', { class: 'video-player-wrap', style: 'margin-bottom:14px;' },
        el('video', { controls: 'controls', preload: 'metadata', poster: `/api/videos/${vid}/file?kind=thumbnail` },
          el('source', { src: `/api/videos/${vid}/file?kind=video`, type: 'video/mp4' }))));
    }
    if (v.short_path) {
      body.append(el('div', { class: 'card-title', style: 'margin-bottom:6px;' }, 'Derived Short'));
      body.append(el('div', { class: 'video-player-wrap', style: 'margin-bottom:14px;max-width:280px;' },
        el('video', { controls: 'controls', preload: 'metadata' }, el('source', { src: `/api/videos/${vid}/file?kind=short`, type: 'video/mp4' }))));
    }

    // ── SEO: the exact title / description / tags that will be uploaded ──
    const seoTags = v.tags || [];
    const hashtags = (d.script && d.script.hashtags) || [];
    const tagsText = seoTags.join(', ');
    const copyBtn = (label, text) => {
      const b = el('button', { class: 'btn btn-secondary', style: 'padding:2px 9px;font-size:11px;margin-left:8px;' }, label);
      b.addEventListener('click', () => { try { navigator.clipboard.writeText(text); toast('Copied', 'info', 1200); } catch (_) {} });
      return b;
    };
    body.append(el('div', { class: 'card-title', style: 'margin:10px 0 6px;' }, '🔎 SEO — verify before upload'));
    body.append(el('div', { class: 'topic-card', style: 'margin-bottom:12px;' },
      el('div', { class: 'text-sm', style: 'margin-bottom:8px;' }, el('strong', {}, 'Title: '), v.title || '—'),
      el('div', { class: 'flex-row', style: 'align-items:center;margin-bottom:4px;' },
        el('strong', { class: 'text-sm' }, 'Description'), copyBtn('Copy', v.description || '')),
      el('pre', { style: 'white-space:pre-wrap;word-break:break-word;background:var(--bg-input,#0e1219);padding:10px;border-radius:8px;max-height:280px;overflow:auto;font-size:12px;line-height:1.55;margin:0 0 10px;color:var(--text-secondary,#94a3b8);' },
        v.description || '(description is generated at the Script stage — re-run to populate)'),
      hashtags.length ? el('div', { class: 'text-sm', style: 'margin-bottom:8px;' }, el('strong', {}, 'Hashtags: '), hashtags.join('  ')) : null,
      el('div', { class: 'flex-row', style: 'align-items:center;margin-bottom:6px;' },
        el('strong', { class: 'text-sm' }, `Tags (${seoTags.length})`), copyBtn('Copy tags', tagsText)),
      el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:5px;' },
        ...(seoTags.length ? seoTags.map((t) => el('span', { class: 'chip chip-queued' }, t))
                           : [el('span', { class: 'text-sm text-muted' }, 'no tags yet')]))));

    // script
    if (d.script) {
      const sc = d.script;
      body.append(el('div', { class: 'card-title', style: 'margin:10px 0 6px;' }, 'Script'));
      if (sc.hook) body.append(el('div', { class: 'hook-card' }, el('div', { class: 'hook-name' }, 'HOOK'), el('div', { class: 'hook-template' }, sc.hook)));
      if (sc.title_options && sc.title_options.length)
        body.append(el('div', { class: 'text-sm', style: 'margin-bottom:8px;' }, el('strong', {}, 'Title options: '), sc.title_options.join(' · ')));
      (sc.sections || []).forEach((s, i) => body.append(
        el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
          el('div', { class: 'topic-title' }, `${i + 1}. ${s.heading || 'Section'}` + (s.seconds ? ` · ${s.seconds}s` : '')),
          s.narration ? el('div', { class: 'text-sm', style: 'margin-top:4px;' }, s.narration) : null,
          s.visual_prompt ? el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, '🎨 ' + s.visual_prompt) : null)));
      if (sc.cta) body.append(el('div', { class: 'insight-rec text-sm' }, '📣 ' + sc.cta));
    }

    // assets
    if (d.assets && d.assets.length) {
      body.append(el('div', { class: 'card-title', style: 'margin:10px 0 6px;' }, `Assets (${d.assets.length})`));
      const counts = {};
      d.assets.forEach((a) => { counts[a.kind] = (counts[a.kind] || 0) + 1; });
      body.append(el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:6px;' },
        ...Object.entries(counts).map(([k, n]) => el('span', { class: 'chip chip-scripted' }, `${k} × ${n}`))));
    }

    // analytics
    if (d.analytics && d.analytics.length) {
      body.append(el('div', { class: 'card-title', style: 'margin:14px 0 6px;' }, 'Performance'));
      const wrap = el('div', { class: 'chart-container' }, el('canvas', { id: 'modal-vid-chart' }));
      body.append(wrap);
      const a = d.analytics;
      setTimeout(() => lineChart('modal-vid-chart', a.map((x) => fmtDate(x.ts)),
        [ds('Views', a.map((x) => x.views), CHART_COLORS.accent), ds('Likes', a.map((x) => x.likes), CHART_COLORS.green, false)]), 30);
    }
  } catch (e) {
    $('#modal-body').innerHTML = ''; $('#modal-body').append(emptyState('⛔', 'Failed to load', e.message));
  }
}

/* ============================================================
   5. RESEARCH
   ============================================================ */
async function renderResearch() {
  await loadChannels();
  const ch = $('#research-channel');
  // Default to the main/default channel so the user always sees a populated list.
  if (ch && !ch.value) { const d = defaultChannel(); if (d) ch.value = d.id; }
  const gen = $('#research-generate');
  if (gen && !gen.dataset.bound) {
    gen.dataset.bound = '1';
    gen.addEventListener('click', () => {
      const n = parseInt($('#research-n').value, 10) || 12;
      runResearch($('#research-channel').value, n);
    });
  }
  if (ch && !ch.dataset.bound) { ch.dataset.bound = '1'; ch.addEventListener('change', loadTopics); }
  loadTopics();
}

async function loadTopics() {
  const cid = $('#research-channel').value || undefined;
  const ch = STATE.channels.find((c) => String(c.id) === String(cid));
  const nm = $('#research-ch-name'); if (nm) nm.textContent = ch ? ch.name : (cid ? '#' + cid : 'all channels');
  const cols = { suggested: $('#topics-suggested'), used: $('#topics-used'), rejected: $('#topics-rejected') };
  Object.values(cols).forEach((c) => { c.innerHTML = ''; c.append(spinner()); });
  try {
    // Fetch the SELECTED channel's suggested topics explicitly (no client-side cap — render ALL).
    const [suggested, all] = await Promise.all([
      api('topics', { query: { channel_id: cid, status: 'suggested' } }),
      api('topics', { query: { channel_id: cid } }),
    ]);
    const groups = { suggested: [], used: [], rejected: [] };
    // Use the dedicated suggested fetch for completeness; fold the rest from the full list.
    (suggested || []).forEach((t) => groups.suggested.push(t));
    const suggestedIds = new Set(groups.suggested.map((t) => t.id));
    (all || []).forEach((t) => {
      if (t.status === 'used') groups.used.push(t);
      else if (t.status === 'rejected') groups.rejected.push(t);
      else if (!suggestedIds.has(t.id)) groups.suggested.push(t); // suggested/queued/new not in first list
    });
    const total = groups.suggested.length + groups.used.length + groups.rejected.length;
    const tot = $('#research-total');
    if (tot) tot.textContent = `${total} topics · ${groups.suggested.length} suggested · ${groups.used.length} used · ${groups.rejected.length} rejected`;
    Object.entries(cols).forEach(([k, node]) => {
      node.innerHTML = '';
      $('#topics-' + k + '-n').textContent = groups[k].length;
      if (!groups[k].length) node.append(emptyState('—', 'Empty', k === 'suggested' ? 'Generate ideas to fill this column' : null));
      else groups[k].forEach((t) => node.append(topicCard(t, k)));
    });
  } catch (e) { Object.values(cols).forEach((c) => { c.innerHTML = ''; c.append(emptyState('⛔', 'Failed', e.message)); }); }
}

function topicCard(t, group) {
  const card = el('div', { class: 'topic-card' },
    el('div', { class: 'topic-title' }, t.title || 'Untitled'),
    t.angle ? el('div', { class: 'topic-angle' }, t.angle) : null,
    el('div', { class: 'topic-scores' },
      scoreItem('Opp', Math.round(t.opportunity || 0)),
      scoreItem('Trend', Math.round(t.trend_score || 0)),
      scoreItem('Comp', Math.round(t.competition || 0)),
      el('span', { class: 'topic-score-item' }, t.fmt)));

  const acts = el('div', { class: 'video-actions' });
  if (group === 'suggested') {
    acts.append(actBtn('🎬 Produce', 'btn-success', () => produceTopic(t)));
    acts.append(actBtn('✓ Approve', 'btn-secondary', () => setTopicStatus(t.id, 'queued')));
    acts.append(actBtn('✕ Reject', 'btn-danger', () => setTopicStatus(t.id, 'rejected')));
  } else {
    acts.append(actBtn('↩ Re-suggest', 'btn-secondary', () => setTopicStatus(t.id, 'suggested')));
    if (group === 'rejected') acts.append(actBtn('🎬 Produce', 'btn-success', () => produceTopic(t)));
  }
  card.append(acts);
  return card;
}
const scoreItem = (label, val) => el('span', { class: 'topic-score-item' }, label + ' ', el('strong', {}, val));

async function setTopicStatus(tid, status) {
  try { await api(`topics/${tid}`, { method: 'PATCH', query: { status } }); toast(`Topic → ${status}`, 'info'); loadTopics(); }
  catch (e) { toast(e.message, 'error'); }
}
function produceTopic(t) {
  const f = el('form', { class: 'flex-col', style: 'gap:14px;' },
    el('div', { class: 'text-sm text-muted' }, esc(t.title)),
    el('div', { class: 'form-row' },
      field('Format', selectFrom('fmt', ['long', 'short'], t.fmt || 'long')),
      field('Publish', el('label', { class: 'form-check', style: 'margin-top:24px;' }, el('input', { type: 'checkbox', name: 'publish' }), ' Yes'))),
    el('button', { class: 'btn btn-success btn-lg', type: 'submit' }, '🎬 Produce'));
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(f);
    try { const r = await api(`topics/${t.id}/produce`, { method: 'POST', body: { fmt: d.fmt, publish: !!d.publish } }); toast(`Producing #${r.video_id} (job #${r.job_id})`, 'success'); closeModal(); loadTopics(); loadStats(); }
    catch (err) { toast(err.message, 'error'); }
  });
  openModal('Produce from Topic', f, false);
}

/* ============================================================
   5b. APPROVAL QUEUE  (human-in-the-loop)
   ============================================================ */
const QUEUE = { selected: new Set(), items: [] };

async function renderQueue() {
  await loadChannels();
  const ch = $('#queue-channel');
  if (ch && !ch.dataset.bound) { ch.dataset.bound = '1'; ch.addEventListener('change', loadQueue); }
  const rb = $('#queue-refresh');
  if (rb && !rb.dataset.bound) { rb.dataset.bound = '1'; rb.addEventListener('click', loadQueue); }
  const sa = $('#queue-select-all');
  if (sa && !sa.dataset.bound) {
    sa.dataset.bound = '1';
    sa.addEventListener('change', () => {
      QUEUE.selected = new Set(sa.checked ? QUEUE.items.map((v) => v.id) : []);
      $$('#queue-list input[data-qsel]').forEach((cb) => { cb.checked = sa.checked; });
      updateQueueSelCount();
    });
  }
  const ba = $('#queue-bulk-approve');
  if (ba && !ba.dataset.bound) { ba.dataset.bound = '1'; ba.addEventListener('click', bulkApproveQueue); }
  loadQueueBanner();
  loadQueue();
}

async function loadQueueBanner() {
  const box = $('#queue-yt-banner'); if (!box) return;
  box.innerHTML = '';
  try {
    const s = await api('youtube/status');
    if (!s.authorized) {
      box.append(el('div', { class: 'banner banner-warn' },
        el('span', {}, '⚠️'),
        el('div', { style: 'flex:1;' },
          el('div', { class: 'fw-700' }, 'YouTube is not connected'),
          el('div', { class: 'text-sm' }, 'You can approve & schedule videos now, but uploads won’t run until you connect YouTube in Settings.')),
        actBtn('Connect YouTube', 'btn-primary', () => { location.hash = '#/settings'; })));
    }
  } catch (e) { /* ignore */ }
}

async function loadQueue() {
  const list = $('#queue-list');
  list.innerHTML = ''; list.append(spinner());
  QUEUE.selected = new Set();
  const cid = $('#queue-channel').value || undefined;
  try {
    const items = await api('queue', { query: { channel_id: cid } });
    QUEUE.items = items || [];
    list.innerHTML = '';
    const sa = $('#queue-select-all'); if (sa) sa.checked = false;
    const bulk = $('#queue-bulkbar');
    if (!QUEUE.items.length) {
      if (bulk) bulk.hidden = true;
      list.append(emptyState('🎉', 'Queue is clear', 'No videos awaiting review. Produce some, then approve them here.'));
      return;
    }
    if (bulk) bulk.hidden = false;
    QUEUE.items.forEach((v) => list.append(queueCard(v)));
    updateQueueSelCount();
  } catch (e) { list.innerHTML = ''; list.append(emptyState('⛔', 'Failed to load queue', e.message)); }
}

function updateQueueSelCount() {
  const c = $('#queue-selcount'); if (c) c.textContent = `${QUEUE.selected.size} selected`;
}

function queueCard(v) {
  const ch = STATE.channels.find((c) => c.id === v.channel_id);
  const tags = v.tags || [];

  const sel = el('input', { type: 'checkbox', 'data-qsel': '1' });
  sel.addEventListener('change', () => {
    sel.checked ? QUEUE.selected.add(v.id) : QUEUE.selected.delete(v.id);
    updateQueueSelCount();
  });

  const player = el('div', { class: 'video-player-wrap' },
    el('video', { controls: 'controls', preload: 'metadata', poster: `/api/videos/${v.id}/file?kind=thumbnail` },
      el('source', { src: `/api/videos/${v.id}/file?kind=video`, type: 'video/mp4' })));

  const seo = el('div', { class: 'queue-seo' },
    el('div', { class: 'text-sm', style: 'margin-bottom:6px;' }, el('strong', {}, 'Title: '), v.title || '—'),
    el('div', { class: 'card-title', style: 'margin:6px 0 4px;font-size:11px;' }, 'Description'),
    el('pre', { class: 'queue-desc' }, v.description || '(no description yet — re-run to populate)'),
    el('div', { class: 'card-title', style: 'margin:8px 0 4px;font-size:11px;' }, `Tags (${tags.length})`),
    el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:5px;' },
      ...(tags.length ? tags.map((t) => el('span', { class: 'chip chip-queued' }, t))
                      : [el('span', { class: 'text-sm text-muted' }, 'no tags')])));

  const actions = el('div', { class: 'video-actions', style: 'margin-top:0;' },
    actBtn('✓ Approve', 'btn-success', () => openApproveModal(v)),
    actBtn('📅 Schedule…', 'btn-secondary', () => openApproveModal(v)),
    actBtn('✗ Reject', 'btn-danger', () => rejectQueueVideo(v.id)),
    actBtn('▶ Details', 'btn-secondary', () => openVideoModal(v.id)));

  return el('div', { class: 'card queue-card' },
    el('div', { class: 'queue-head' },
      el('label', { class: 'form-check' }, sel),
      el('div', { style: 'flex:1;min-width:0;' },
        el('div', { class: 'video-title', style: 'margin:0;' }, v.title || v.topic || 'Untitled'),
        el('div', { class: 'text-sm text-muted' }, `${ch ? ch.name : '—'} · ${v.fmt} · ${fmtDur(v.duration_sec)} · #${v.id}`)),
      chip(v.status, 'chip-' + v.status),
      v.approved ? el('span', { class: 'chip chip-keep' }, '✓ approved') : null,
      v.scheduled_at ? el('span', { class: 'chip chip-scheduled' }, '📅 ' + fmtDateTime(v.scheduled_at)) : null),
    el('div', { class: 'queue-body' }, player, seo),
    actions);
}

async function rejectQueueVideo(vid) {
  try { await api(`videos/${vid}/reject`, { method: 'POST' }); toast('Video rejected', 'info'); loadQueue(); loadStats(); }
  catch (e) { toast(e.message, 'error'); }
}

async function bulkApproveQueue() {
  if (!QUEUE.selected.size) { toast('Select videos first', 'warn'); return; }
  const privacy = $('#queue-bulk-privacy').value || 'private';
  const ids = [...QUEUE.selected];
  let ok = 0;
  for (const id of ids) {
    try { await api(`videos/${id}/approve`, { method: 'POST', body: { privacy, publish_short: true } }); ok++; }
    catch (e) { /* continue */ }
  }
  toast(`Approved ${ok}/${ids.length} video${ids.length === 1 ? '' : 's'}`, ok ? 'success' : 'error');
  loadQueue(); loadStats();
}

function openApproveModal(v) {
  let scheduleIso = null;
  const privacySel = selectFrom('privacy', ['private', 'unlisted', 'public'], v.privacy || 'private');
  const schedLabel = el('div', { class: 'text-sm text-muted' }, 'No schedule — upload as soon as approved (if auto-publish on).');
  // Inline picker panel (kept inside this modal so other fields aren't lost).
  const pickerPanel = el('div', { style: 'display:none;margin-top:10px;' });
  let pickerLoaded = false;
  const setSchedule = (iso, human) => { scheduleIso = iso; schedLabel.textContent = '📅 ' + human; pickerPanel.style.display = 'none'; };

  const togglePicker = async () => {
    if (pickerPanel.style.display === 'block') { pickerPanel.style.display = 'none'; return; }
    pickerPanel.style.display = 'block';
    if (!pickerLoaded) { pickerLoaded = true; await fillSchedulePicker(pickerPanel, setSchedule); }
  };

  const f = el('form', { class: 'flex-col', style: 'gap:14px;' },
    el('div', { class: 'text-sm text-muted' }, esc(v.title || v.topic || 'Video')),
    field('Privacy', privacySel),
    field('Publish derived Short', el('label', { class: 'form-check' }, el('input', { type: 'checkbox', name: 'publish_short', checked: 'checked' }), ' Yes')),
    el('div', { class: 'form-group' },
      el('label', { class: 'form-label' }, 'Schedule'),
      el('div', { class: 'flex-row', style: 'gap:8px;flex-wrap:wrap;' },
        actBtn('📅 Pick a time…', 'btn-secondary', togglePicker),
        actBtn('Clear', 'btn-secondary', () => { scheduleIso = null; schedLabel.textContent = 'No schedule — upload immediately on approve.'; pickerPanel.style.display = 'none'; })),
      schedLabel,
      pickerPanel),
    el('button', { class: 'btn btn-success btn-lg', type: 'submit' }, '✓ Approve'));

  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(f);
    const body = { privacy: d.privacy, publish_short: !!d.publish_short };
    if (scheduleIso) body.schedule_at = scheduleIso;
    try {
      const r = await api(`videos/${v.id}/approve`, { method: 'POST', body });
      toast((r && r.note) || 'Approved', 'success', 5000);
      closeModal(); loadQueue(); loadStats();
    } catch (err) { toast(err.message, 'error'); }
  });
  openModal('Approve — ' + (v.title || v.topic || 'Video'), f, false);
}

/* ── fill a container with the date-time picker + best-time quick-picks ── */
async function fillSchedulePicker(host, onPick) {
  host.innerHTML = ''; host.append(spinner());
  let sug = null;
  try { sug = await api('schedule/suggest', { query: { count: 8 } }); } catch (e) { /* ignore */ }
  host.innerHTML = '';

  if (sug && sug.why) {
    host.append(el('div', { class: 'insight-rec text-sm' }, '💡 ' + sug.why));
    if (sug.best_days || sug.best_hours) {
      host.append(el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' },
        `Best days: ${(sug.best_days || []).join(', ') || '—'} · best hours: ${(sug.best_hours || []).map((h) => h + ':00').join(', ') || '—'} (${sug.timezone || ''})`));
    }
  }

  if (sug && (sug.slots || []).length) {
    host.append(el('div', { class: 'card-title', style: 'margin-top:8px;' }, 'Recommended slots'));
    const chips = el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:6px;' });
    sug.slots.forEach((s) => {
      const c = el('button', { type: 'button', class: 'chip chip-scale schedule-chip' }, s.local);
      c.addEventListener('click', () => onPick(s.iso, s.local));
      chips.append(c);
    });
    host.append(chips);
  }

  host.append(el('div', { class: 'card-title', style: 'margin-top:10px;' }, 'Or pick a custom time'));
  const input = el('input', { class: 'form-control', type: 'datetime-local' });
  input.value = toLocalInput(new Date(Date.now() + 24 * 3600 * 1000));
  const useBtn = actBtn('Use this time', 'btn-primary', () => {
    if (!input.value) { toast('Pick a date & time', 'warn'); return; }
    const d = new Date(input.value);
    if (isNaN(d)) { toast('Invalid time', 'warn'); return; }
    onPick(d.toISOString(), d.toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }));
  });
  host.append(el('div', { class: 'flex-row', style: 'gap:8px;margin-top:6px;' }, input, useBtn));
}

function toLocalInput(d) {
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const fmtDateTime = (iso) => {
  if (!iso) return '–';
  const d = new Date(_utc(iso));
  if (isNaN(d)) return '–';
  return d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
};

/* ============================================================
   5c. CALENDAR / SCHEDULER
   ============================================================ */
const CAL = { ref: new Date() };

async function renderCalendar() {
  await loadChannels();
  ['cal-prev', 'cal-next', 'cal-today'].forEach((id) => {
    const b = $('#' + id);
    if (b && !b.dataset.bound) {
      b.dataset.bound = '1';
      b.addEventListener('click', () => {
        if (id === 'cal-prev') CAL.ref = new Date(CAL.ref.getFullYear(), CAL.ref.getMonth() - 1, 1);
        else if (id === 'cal-next') CAL.ref = new Date(CAL.ref.getFullYear(), CAL.ref.getMonth() + 1, 1);
        else CAL.ref = new Date();
        loadCalendar();
      });
    }
  });
  loadCalStrategy();
  loadCalendar();
}

async function loadCalStrategy() {
  const box = $('#cal-strategy'); if (!box) return;
  box.innerHTML = '';
  try {
    const s = await api('schedule/strategy');
    box.append(el('div', { class: 'flex-row', style: 'gap:12px;flex-wrap:wrap;align-items:flex-start;' },
      el('span', { style: 'font-size:22px;' }, '🗓️'),
      el('div', { style: 'flex:1;min-width:0;' },
        el('div', { class: 'fw-700', style: 'margin-bottom:4px;' }, 'Best-time strategy'),
        el('div', { class: 'text-sm text-muted' }, s.why || 'Publish during high-CPM overlap windows.'),
        el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:6px;margin-top:8px;' },
          ...(s.best_days || []).map((d) => el('span', { class: 'chip chip-scale' }, d)),
          ...(s.best_hours || []).map((h) => el('span', { class: 'chip chip-scheduled' }, h + ':00')),
          s.timezone ? el('span', { class: 'chip chip-archived' }, s.timezone) : null))));
  } catch (e) { box.append(el('div', { class: 'text-sm text-muted' }, 'Strategy unavailable')); }
}

async function loadCalendar() {
  const grid = $('#cal-grid'), upcoming = $('#cal-upcoming');
  const label = $('#cal-month-label');
  const ref = CAL.ref;
  if (label) label.textContent = ref.toLocaleDateString([], { month: 'long', year: 'numeric' });
  grid.innerHTML = ''; if (upcoming) { upcoming.innerHTML = ''; upcoming.append(spinner()); }

  let videos = [];
  try { videos = await api('videos', { query: { limit: 1000 } }); } catch (e) { videos = []; }
  const scheduled = (videos || []).filter((v) => v.scheduled_at);
  // map: YYYY-MM-DD -> [videos]
  const byDay = {};
  scheduled.forEach((v) => {
    const d = new Date(v.scheduled_at);
    if (isNaN(d)) return;
    const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    (byDay[key] = byDay[key] || []).push(v);
  });

  // Build month grid (Mon-first)
  const year = ref.getFullYear(), month = ref.getMonth();
  const first = new Date(year, month, 1);
  let startOffset = (first.getDay() + 6) % 7; // Mon=0
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const today = new Date();
  const isToday = (dn) => today.getFullYear() === year && today.getMonth() === month && today.getDate() === dn;

  for (let i = 0; i < startOffset; i++) grid.append(el('div', { class: 'cal-cell cal-empty' }));
  for (let dn = 1; dn <= daysInMonth; dn++) {
    const key = `${year}-${month}-${dn}`;
    const vids = byDay[key] || [];
    const cell = el('div', { class: 'cal-cell' + (isToday(dn) ? ' cal-today' : '') },
      el('div', { class: 'cal-daynum' }, String(dn)));
    vids.slice(0, 3).forEach((v) => {
      const d = new Date(v.scheduled_at);
      const ev = el('div', { class: 'cal-event', title: v.title || v.topic },
        el('span', { class: 'cal-event-time' }, d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })),
        ' ' + (v.title || v.topic || 'Video'));
      ev.addEventListener('click', () => openVideoModal(v.id));
      cell.append(ev);
    });
    if (vids.length > 3) cell.append(el('div', { class: 'text-sm text-muted' }, `+${vids.length - 3} more`));
    grid.append(cell);
  }

  // Upcoming list (sorted)
  if (upcoming) {
    upcoming.innerHTML = '';
    const future = scheduled.filter((v) => new Date(v.scheduled_at) >= new Date(Date.now() - 3600 * 1000))
      .sort((a, b) => new Date(a.scheduled_at) - new Date(b.scheduled_at));
    if (!future.length) { upcoming.append(emptyState('📭', 'Nothing scheduled', 'Approve a video with a schedule time to see it here')); return; }
    future.forEach((v) => {
      const ch = STATE.channels.find((c) => c.id === v.channel_id);
      upcoming.append(el('div', { class: 'topic-card', style: 'cursor:pointer;', onclick: () => openVideoModal(v.id) },
        el('div', { class: 'flex-row' },
          el('span', { class: 'chip chip-scheduled' }, fmtDateTime(v.scheduled_at)),
          el('span', { class: 'topic-title', style: 'flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' }, v.title || v.topic || 'Untitled'),
          chip(v.status, 'chip-' + v.status)),
        el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, `${ch ? ch.name : '—'} · ${v.fmt} · ${v.privacy}`)));
    });
  }
}

/* ============================================================
   6. INSIGHTS
   ============================================================ */
function renderInsights() {
  loadChannels();
  const ch = $('#insights-channel');
  if (ch && !ch.dataset.bound) { ch.dataset.bound = '1'; ch.addEventListener('change', loadInsights); }
  const lb = $('#insights-learn');
  if (lb && !lb.dataset.bound) { lb.dataset.bound = '1'; lb.addEventListener('click', () => runLearn($('#insights-channel').value)); }
  loadInsights();
}

async function loadInsights() {
  const cid = $('#insights-channel').value || undefined;
  const wrap = $('#insights-groups');
  wrap.innerHTML = ''; wrap.append(spinner());
  try {
    const ins = await api('insights', { query: { channel_id: cid, limit: 300 } });
    wrap.innerHTML = '';
    if (!ins || !ins.length) { wrap.append(emptyState('💡', 'No insights yet', 'Run Learn after pulling analytics to populate the loop')); return; }
    const byCat = {};
    ins.forEach((i) => { (byCat[i.category] = byCat[i.category] || []).push(i); });
    Object.entries(byCat).forEach(([cat, items]) => {
      const card = el('div', { class: 'card' },
        el('div', { class: 'card-header' }, el('div', { class: 'card-title' }, `${cat} (${items.length})`)));
      const list = el('div', { class: 'flex-col' });
      items.forEach((i) => list.append(insightCard(i, true)));
      card.append(list);
      wrap.append(card);
    });
  } catch (e) { wrap.innerHTML = ''; wrap.append(emptyState('⛔', 'Failed', e.message)); }
}

function insightCard(i, withToggle) {
  const conf = Math.round((i.confidence || 0) * 100);
  const icon = { hook: '🎣', title: '🔤', topic: '🧭', length: '📏', thumbnail: '🖼️', timing: '⏰', pacing: '⏩', cta: '📣' }[i.category] || '💡';
  const card = el('div', { class: 'insight-card' + (i.active ? '' : ' inactive') },
    el('div', { class: 'insight-icon' }, icon),
    el('div', { class: 'insight-body' },
      el('div', { class: 'insight-category' }, i.category),
      el('div', { class: 'insight-statement' }, i.statement || '—'),
      i.recommendation ? el('div', { class: 'insight-rec' }, '→ ' + i.recommendation) : null,
      el('div', { class: 'insight-confidence' }, `Confidence ${conf}% · weight ${i.weight} · applied ${i.applied_count}×`),
      el('div', { class: 'confidence-bar' }, el('div', { class: 'confidence-fill', style: `width:${conf}%` }))));
  if (withToggle) {
    const btn = actBtn(i.active ? 'Active' : 'Inactive', i.active ? 'btn-success' : 'btn-secondary', async () => {
      try { await api(`insights/${i.id}`, { method: 'PATCH', body: { active: !i.active } }); i.active = !i.active; loadInsights(); }
      catch (e) { toast(e.message, 'error'); }
    });
    btn.style.alignSelf = 'flex-start';
    card.append(btn);
  }
  return card;
}

async function runLearn(channelId) {
  try { const r = await api('learn', { method: 'POST', query: { channel_id: channelId || undefined } }); toast('Learn started (job #' + r.job_id + ')', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}

/* ============================================================
   7. ANALYTICS
   ============================================================ */
function renderAnalytics() {
  loadChannels().then(() => {
    const ch = $('#analytics-channel');
    if (ch && !ch.value && STATE.channels.length) ch.value = STATE.channels[0].id;
    loadChannelAnalytics();
  });
  const ch = $('#analytics-channel');
  if (ch && !ch.dataset.bound) { ch.dataset.bound = '1'; ch.addEventListener('change', loadChannelAnalytics); }
  const vsel = $('#analytics-video');
  if (vsel && !vsel.dataset.bound) { vsel.dataset.bound = '1'; vsel.addEventListener('change', () => loadVideoAnalytics(vsel.value)); }
  const pull = $('#analytics-pull');
  if (pull && !pull.dataset.bound) { pull.dataset.bound = '1'; pull.addEventListener('click', () => pullAnalytics($('#analytics-channel').value)); }
  const learn = $('#analytics-learn');
  if (learn && !learn.dataset.bound) { learn.dataset.bound = '1'; learn.addEventListener('click', () => runLearn($('#analytics-channel').value)); }
}

async function loadChannelAnalytics() {
  const cid = $('#analytics-channel').value;
  if (!cid) return;
  try {
    const snaps = await api(`analytics/channel/${cid}`);
    if (!snaps || !snaps.length) {
      ['an-subs-chart', 'an-views-chart'].forEach((id) => lineChart(id, ['—'], [ds('No data', [0], CHART_COLORS.muted)]));
    } else {
      const labels = snaps.map((x) => fmtDate(x.ts));
      lineChart('an-subs-chart', labels, [ds('Subscribers', snaps.map((x) => x.subscribers), CHART_COLORS.accent)]);
      lineChart('an-views-chart', labels, [ds('Total views', snaps.map((x) => x.total_views), CHART_COLORS.green)]);
    }
  } catch (e) { console.error(e); }
  // populate video selector
  try {
    const vids = await api('videos', { query: { channel_id: cid, limit: 200 } });
    const sel = $('#analytics-video');
    sel.innerHTML = '<option value="">Select a video…</option>' + (vids || []).map((v) => `<option value="${v.id}">${esc(v.title || v.topic || ('Video #' + v.id))}</option>`).join('');
  } catch (e) { /* ignore */ }
}

async function loadVideoAnalytics(vid) {
  if (!vid) { lineChart('an-video-chart', ['—'], [ds('No video', [0], CHART_COLORS.muted)]); return; }
  try {
    const snaps = await api(`analytics/video/${vid}`);
    if (!snaps || !snaps.length) { lineChart('an-video-chart', ['—'], [ds('No data', [0], CHART_COLORS.muted)]); return; }
    const labels = snaps.map((x) => fmtDate(x.ts));
    lineChart('an-video-chart', labels, [
      ds('Views', snaps.map((x) => x.views), CHART_COLORS.accent),
      ds('Likes', snaps.map((x) => x.likes), CHART_COLORS.green, false),
      ds('CTR %', snaps.map((x) => x.ctr), CHART_COLORS.amber, false),
    ]);
  } catch (e) { console.error(e); }
}

async function pullAnalytics(cid) {
  try { const r = await api('analytics/pull', { method: 'POST', body: { channel_id: cid ? Number(cid) : null } }); toast('Pulling analytics (job #' + r.job_id + ')', 'info'); }
  catch (e) { toast(e.message, 'error'); }
}

/* ============================================================
   8. STRATEGY (playbook)
   ============================================================ */
async function renderStrategy() {
  const wrap = $('#strategy-content');
  wrap.innerHTML = ''; wrap.append(spinner());
  try {
    const { playbook: pb, targets } = await api('playbook');
    wrap.innerHTML = '';

    // Niche recommendation
    const nr = pb.niche_recommendation || {};
    const top = nr.top_pick || {};
    const nicheCard = el('div', { class: 'card' },
      el('div', { class: 'playbook-section' },
        el('h3', {}, '🎯 Recommended Niche'),
        el('div', { class: 'hook-card' },
          el('div', { class: 'hook-name', style: 'font-size:15px;' }, top.name || '—'),
          top.why ? el('div', { class: 'text-sm', style: 'margin-top:6px;' }, top.why) : null,
          top.comment_driver ? el('div', { class: 'text-sm text-muted', style: 'margin-top:8px;' }, '💬 ' + top.comment_driver) : null)));
    if ((nr.alternatives || []).length) {
      const alts = el('div', { class: 'playbook-section' }, el('h3', {}, 'Alternatives'));
      nr.alternatives.forEach((a) => alts.append(el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
        el('div', { class: 'topic-title' }, a.name), a.why ? el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, a.why) : null)));
      nicheCard.append(alts);
    }
    wrap.append(nicheCard);

    // Targets
    if (targets) {
      const tcard = el('div', { class: 'card' }, el('div', { class: 'card-title', style: 'margin-bottom:12px;' }, '🎯 Performance Targets'), el('div', { class: 'grid-4' }));
      const tgrid = tcard.lastChild;
      Object.entries(targets).forEach(([k, v]) => tgrid.append(
        el('div', { class: 'kpi-card' },
          el('div', { class: 'kpi-name' }, k.replace(/_/g, ' ')),
          el('div', { class: 'kpi-num', style: 'font-size:20px;' }, String(v)))));
      wrap.append(tcard);
    }

    // Algorithm signals (weighted bars)
    if ((pb.algorithm_signals || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '📡 Algorithm Signals (2026 weights)')));
      const sec = card.lastChild;
      pb.algorithm_signals.forEach((sig) => {
        const w = Number(sig.weight) || 0;
        sec.append(el('div', { class: 'algo-signal' },
          el('span', { class: 'algo-signal-name', title: sig.signal }, (sig.signal || '').split('(')[0].slice(0, 60)),
          el('div', { class: 'algo-signal-bar' }, el('div', { class: 'algo-signal-fill', style: `width:${Math.round(w * 100)}%` })),
          el('span', { class: 'algo-signal-val' }, w.toFixed(2))));
      });
      wrap.append(card);
    }

    // Hook formulas
    if ((pb.hook_formulas || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '🎣 Hook Formulas')));
      const sec = card.lastChild;
      pb.hook_formulas.forEach((h) => sec.append(el('div', { class: 'hook-card' },
        el('div', { class: 'hook-name' }, h.name || ''),
        h.template ? el('div', { class: 'hook-template' }, h.template) : null,
        h.when_to_use ? el('div', { class: 'hook-when' }, '⏱ ' + h.when_to_use) : null)));
      wrap.append(card);
    }

    // Retention + Engagement side by side
    const grid = el('div', { class: 'grid-2' });
    if ((pb.retention_tactics || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '⏳ Retention Tactics')));
      const sec = card.lastChild;
      pb.retention_tactics.forEach((r) => sec.append(el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
        el('div', { class: 'topic-title' }, r.tactic),
        r.how ? el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, r.how) : null,
        r.cadence ? el('div', { class: 'insight-confidence' }, '🔁 ' + r.cadence) : null)));
      grid.append(card);
    }
    if ((pb.engagement_tactics || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '💬 Engagement CTAs')));
      const sec = card.lastChild;
      pb.engagement_tactics.forEach((eg) => sec.append(el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
        el('div', { class: 'flex-row' }, chip(eg.goal, 'chip-scale'), el('span', { class: 'text-sm text-muted ml-auto' }, eg.placement || '')),
        eg.tactic ? el('div', { class: 'text-sm', style: 'margin-top:4px;' }, eg.tactic) : null,
        eg.example_cta ? el('div', { class: 'hook-template', style: 'margin-top:4px;' }, '“' + eg.example_cta + '”') : null)));
      grid.append(card);
    }
    if (grid.children.length) wrap.append(grid);

    // Title & Thumbnail rules
    const grid2 = el('div', { class: 'grid-2' });
    if ((pb.title_ctr || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '🔤 Title Rules')));
      const sec = card.lastChild;
      pb.title_ctr.forEach((t) => sec.append(el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
        el('div', { class: 'topic-title' }, t.pattern), t.example ? el('div', { class: 'hook-template', style: 'margin-top:4px;' }, '“' + t.example + '”') : null)));
      grid2.append(card);
    }
    if ((pb.thumbnail_ctr || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '🖼️ Thumbnail Rules')));
      const sec = card.lastChild;
      pb.thumbnail_ctr.forEach((t) => sec.append(el('div', { class: 'topic-card', style: 'margin-bottom:8px;' },
        el('div', { class: 'topic-title' }, t.principle), t.how ? el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, t.how) : null)));
      grid2.append(card);
    }
    if (grid2.children.length) wrap.append(grid2);

    // Mistakes to avoid
    if ((pb.mistakes_to_avoid || []).length) {
      const card = el('div', { class: 'card' }, el('div', { class: 'playbook-section' }, el('h3', {}, '🚫 Mistakes to Avoid')));
      const list = el('div', { class: 'flex-col' });
      pb.mistakes_to_avoid.forEach((m) => list.append(el('div', { class: 'insight-card' },
        el('div', { class: 'insight-icon' }, '⚠️'), el('div', { class: 'insight-body' }, el('div', { class: 'text-sm' }, m)))));
      card.append(list);
      wrap.append(card);
    }
  } catch (e) { wrap.innerHTML = ''; wrap.append(emptyState('⛔', 'Failed to load playbook', e.message)); }
}

/* ============================================================
   9. SETTINGS
   ============================================================ */
let SETTINGS_CACHE = {};

async function renderSettings() {
  await loadChannels();
  loadSettingsAll();         // checklist + automation (needs settings + youtube + channels)
  loadProviders();
  loadYouTubeStatusCard();
  loadSettingsKeys();
  loadChannelConfig();

  const scSel = $('#settings-channel');
  if (scSel) {
    if (!scSel.value) { const d = defaultChannel(); if (d) scSel.value = d.id; }
    if (!scSel.dataset.bound) { scSel.dataset.bound = '1'; scSel.addEventListener('change', loadChannelConfig); }
  }

  const kf = $('#keys-form');
  if (kf && !kf.dataset.bound) {
    kf.dataset.bound = '1';
    kf.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(kf);
      try { await api('settings/keys', { method: 'POST', body: { provider: d.provider, value: d.value } }); toast('Key saved', 'success'); kf.reset(); loadProviders(); loadSettingsKeys(); loadSettingsAll(); }
      catch (err) { toast(err.message, 'error'); }
    });
  }
  const sf = $('#settings-form');
  if (sf && !sf.dataset.bound) {
    sf.dataset.bound = '1';
    sf.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(sf);
      let val = d.value;
      try { val = JSON.parse(d.value); } catch { /* keep as string */ }
      try { await api('settings', { method: 'POST', body: { values: { [d.key]: val } } }); toast('Setting saved', 'success'); sf.reset(); loadSettingsAll(); }
      catch (err) { toast(err.message, 'error'); }
    });
  }
}

/* ── checklist + automation toggles ── */
async function loadSettingsAll() {
  let settings = {}, yt = { authorized: false };
  try { settings = await api('settings'); } catch (e) {}
  try { yt = await api('youtube/status'); } catch (e) {}
  SETTINGS_CACHE = settings;
  renderChecklist(settings, yt);
  renderAutomation(settings, yt);
}

function renderChecklist(settings, yt) {
  const box = $('#settings-checklist'); if (!box) return;
  const keys = settings.keys || {};
  const anyKey = Object.values(keys).some((v) => v === 'set');
  const items = [
    [anyKey, 'At least one provider API key set', 'Add a key below (e.g. an LLM or stock-image key) for higher-quality output.'],
    [!!yt.authorized, 'YouTube connected', 'Connect YouTube to enable uploads & analytics.'],
    [STATE.channels.length > 0, 'A channel exists', 'Create a channel in Portfolio to start producing.'],
    [!!defaultChannel(), 'A default channel is set', 'Mark one channel as default for one-click research/produce.'],
  ];
  box.innerHTML = '';
  items.forEach(([ok, label, hint]) => {
    box.append(el('div', { class: 'check-row ' + (ok ? 'check-ok' : 'check-no') },
      el('span', { class: 'check-mark' }, ok ? '✓' : '○'),
      el('div', { style: 'flex:1;min-width:0;' },
        el('div', { class: 'fw-700 text-sm' }, label),
        ok ? null : el('div', { class: 'text-sm text-muted' }, hint))));
  });
}

function renderAutomation(settings, yt) {
  const box = $('#settings-automation'); if (!box) return;
  box.innerHTML = '';
  const toggle = (key, label, sub, val) => {
    const input = el('input', { type: 'checkbox' });
    input.checked = !!val;
    input.addEventListener('change', async () => {
      try { await api('settings', { method: 'POST', body: { values: { [key]: input.checked } } }); toast(`${label} ${input.checked ? 'on' : 'off'}`, 'success', 2000); }
      catch (e) { toast(e.message, 'error'); input.checked = !input.checked; }
    });
    return el('label', { class: 'toggle-row' },
      el('div', { style: 'flex:1;min-width:0;' },
        el('div', { class: 'fw-700 text-sm' }, label),
        el('div', { class: 'text-sm text-muted' }, sub)),
      el('span', { class: 'switch' }, input, el('span', { class: 'slider' })));
  };
  box.append(toggle('autopilot_enabled', 'Autopilot', 'Let the studio research & produce on its own cadence.', settings.autopilot_enabled));
  box.append(toggle('scheduler_enabled', 'Scheduler', 'Upload scheduled videos automatically at their chosen time.', settings.scheduler_enabled));
  box.append(toggle('auto_publish_approved', 'Auto-publish approved', 'When you approve a video, upload it immediately.', settings.auto_publish_approved));

  box.append(el('div', { class: 'form-group' },
    el('label', { class: 'form-label' }, 'Default privacy for uploads'),
    (() => {
      const sel = selectFrom('default_privacy', ['private', 'unlisted', 'public'], settings.default_privacy || 'private');
      sel.addEventListener('change', async () => {
        try { await api('settings', { method: 'POST', body: { values: { default_privacy: sel.value } } }); toast('Default privacy: ' + sel.value, 'success', 2000); }
        catch (e) { toast(e.message, 'error'); }
      });
      return sel;
    })()));

  if (!yt.authorized) {
    box.append(el('div', { class: 'text-sm text-muted', style: 'margin-top:4px;' }, '⚠️ Connect YouTube above to make auto-publish & scheduler actually upload.'));
  }
}

/* ── YouTube connect onboarding card ── */
async function loadYouTubeStatusCard() {
  const box = $('#settings-youtube'); if (!box) return;
  box.innerHTML = ''; box.append(spinner());
  let s = { authorized: false };
  try { s = await api('youtube/status'); } catch (e) { s = { authorized: false, reason: e.message }; }
  box.innerHTML = '';
  const ok = !!s.authorized;
  box.append(el('div', { class: 'provider-row' },
    el('div', { class: 'provider-name' }, 'YouTube Data + Analytics API'),
    el('div', { class: 'provider-avail' }, el('span', { class: 'provider-dot ' + (ok ? 'ok' : 'no') }), el('span', {}, ok ? 'connected' : 'not connected'))));
  const title = s.channel_title || s.channel || (s.channel && s.channel.title);
  if (ok) {
    box.append(el('div', { class: 'text-sm', style: 'margin-top:8px;' }, '✅ Connected', title ? el('span', {}, ' as ', el('strong', {}, typeof title === 'string' ? title : (title.title || ''))) : null));
    box.append(actBtn('↻ Refresh status', 'btn-secondary', loadYouTubeStatusCard));
    return;
  }

  box.append(el('div', { class: 'hook-card', style: 'margin-top:10px;' },
    el('div', { class: 'fw-700 text-sm', style: 'margin-bottom:6px;' }, 'Connect in 3 steps'),
    el('ol', { class: 'text-sm text-muted', style: 'margin:0 0 0 16px;line-height:1.7;' },
      el('li', {}, 'In Google Cloud, enable ', el('strong', {}, 'YouTube Data API v3'), ' + ', el('strong', {}, 'YouTube Analytics API'), '.'),
      el('li', {}, 'Create an OAuth client of type ', el('strong', {}, 'Desktop app'), ' and download the JSON.'),
      el('li', {}, 'Save it as ', el('span', { class: 'font-mono' }, 'config/client_secret.json'), ', then click Connect.'))));
  if (s.reason) box.append(el('div', { class: 'text-sm', style: 'margin-top:8px;color:var(--color-warn);' }, '⚠️ ' + s.reason));

  const connectBtn = el('button', { class: 'btn btn-primary btn-lg', style: 'margin-top:12px;' }, '🔗 Connect YouTube');
  connectBtn.addEventListener('click', async () => {
    connectBtn.disabled = true; connectBtn.textContent = 'Opening browser…';
    try {
      const r = await api('youtube/connect', { method: 'POST' });
      toast(r.message || (r.already ? 'Already connected' : 'OAuth started — authorize in the browser, then refresh.'), 'info', 7000);
      startYouTubePoll();
    } catch (e) {
      toast(e.message, 'error', 8000);
    } finally { connectBtn.disabled = false; connectBtn.textContent = '🔗 Connect YouTube'; }
  });
  box.append(connectBtn);
  box.append(actBtn('↻ Refresh status', 'btn-secondary', loadYouTubeStatusCard));
}

let YT_POLL = null;
function startYouTubePoll() {
  if (YT_POLL) clearInterval(YT_POLL);
  let n = 0;
  YT_POLL = setInterval(async () => {
    n++;
    try {
      const s = await api('youtube/status');
      if (s.authorized) { clearInterval(YT_POLL); YT_POLL = null; toast('✅ YouTube connected', 'success'); if (currentRoute() === 'settings') { loadYouTubeStatusCard(); loadSettingsAll(); } }
    } catch (e) { /* ignore */ }
    if (n > 60) { clearInterval(YT_POLL); YT_POLL = null; }
  }, 3000);
}

/* ── per-channel configuration (voice / image order / tts_rate / tags) ── */
async function loadChannelConfig() {
  const box = $('#settings-channel-cfg'); if (!box) return;
  const cid = $('#settings-channel') && $('#settings-channel').value;
  if (!cid) { box.innerHTML = ''; box.append(emptyState('📺', 'No channel', 'Create a channel first')); return; }
  box.innerHTML = ''; box.append(spinner());

  let detail = null, voicesData = null;
  try { [detail, voicesData] = await Promise.all([api(`channels/${cid}`), api('voices').catch(() => null)]); }
  catch (e) { box.innerHTML = ''; box.append(emptyState('⛔', 'Failed', e.message)); return; }

  const c = detail.channel || {};
  const cs = c.settings || {};
  box.innerHTML = '';

  // voice picker
  const voices = (voicesData && voicesData.voices) || [];
  const voiceNames = voices.map((v) => (typeof v === 'string' ? v : (v.short_name || v.name || v.id || ''))).filter(Boolean);
  const curVoice = cs.voice || c.default_voice || '';
  const voiceSel = el('select', { class: 'form-control', name: 'voice' },
    el('option', { value: '' }, '(default)'),
    ...voiceNames.map((vn) => el('option', { value: vn, ...(vn === curVoice ? { selected: 'selected' } : {}) }, vn)));
  if (curVoice && !voiceNames.includes(curVoice)) voiceSel.append(el('option', { value: curVoice, selected: 'selected' }, curVoice + ' (current)'));

  // image source order
  const imgOrder = (cs.image_source_order || cs.image_sources || []).join(', ');
  const imgInput = el('input', { class: 'form-control', name: 'image_source_order', value: imgOrder, placeholder: 'e.g. pexels, openverse, wikimedia, ai' });

  // tts rate
  const ttsRate = cs.tts_rate || '';
  const rateInput = el('input', { class: 'form-control', name: 'tts_rate', value: ttsRate, placeholder: 'e.g. +0% or -10%' });

  // tags
  const tags = (cs.tags || c.tags || []).join(', ');
  const tagsInput = el('textarea', { class: 'form-control', name: 'tags', placeholder: 'comma-separated evergreen tags for this channel' }, tags);

  // description template
  const dtpl = cs.description_template || c.description_template || '';
  const dtplInput = el('textarea', { class: 'form-control', name: 'description_template', placeholder: 'Default description template appended to every upload' }, dtpl);

  // handle
  const handle = cs.handle || c.handle || '';
  const handleInput = el('input', { class: 'form-control', name: 'handle', value: handle, placeholder: '@YourChannelHandle' });

  const form = el('form', { class: 'flex-col', style: 'gap:14px;' },
    el('div', { class: 'form-row' },
      field('Voice', voiceSel),
      field('TTS rate', rateInput)),
    field('Image source order', imgInput),
    field('Channel handle', handleInput),
    field('Evergreen tags', tagsInput),
    field('Description template', dtplInput),
    el('button', { class: 'btn btn-primary', type: 'submit' }, '💾 Save channel config'));

  if (voicesData && voicesData.provider) box.append(el('div', { class: 'text-sm text-muted', style: 'margin-bottom:10px;' }, `Voice provider: ${voicesData.provider} · ${voiceNames.length} voices`));

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(form);
    const splitCsv = (s) => (s || '').split(',').map((x) => x.trim()).filter(Boolean);
    const newSettings = Object.assign({}, cs, {
      voice: d.voice || undefined,
      tts_rate: d.tts_rate || undefined,
      image_source_order: splitCsv(d.image_source_order),
      tags: splitCsv(d.tags),
      description_template: d.description_template || undefined,
      handle: d.handle || undefined,
    });
    try {
      await api(`channels/${cid}`, { method: 'PATCH', body: { settings: newSettings } });
      toast('Channel config saved', 'success');
      loadChannelConfig();
    } catch (err) { toast(err.message, 'error'); }
  });
  box.append(form);
}

async function loadProviders() {
  const box = $('#settings-providers');
  box.innerHTML = ''; box.append(spinner());
  try {
    const { providers, selected } = await api('providers');
    box.innerHTML = '';
    if (selected) {
      box.append(el('div', { class: 'flex-row', style: 'flex-wrap:wrap;gap:6px;margin-bottom:12px;' },
        ...Object.entries(selected).map(([cap, name]) => el('span', { class: 'chip chip-scale' }, `${cap}: ${name || '—'}`))));
    }
    (providers || []).forEach((p) => {
      box.append(el('div', { class: 'provider-row' },
        el('div', {}, el('div', { class: 'provider-name' }, `${p.name} `, p.free ? el('span', { class: 'chip chip-keep' }, 'free') : null, p.requires_key ? el('span', { class: 'chip chip-pivot' }, 'key') : null),
          el('div', { class: 'provider-type' }, p.capability + (p.reason ? ' · ' + p.reason : ''))),
        el('div', { class: 'provider-avail' },
          el('span', { class: 'provider-dot ' + (p.available ? 'ok' : 'no') }),
          el('span', {}, p.available ? 'available' : 'unavailable'))));
    });
    if (!providers || !providers.length) box.append(emptyState('🔌', 'No providers'));
    // populate the provider datalist for the API-keys form
    const dl = $('#provider-list');
    if (dl) dl.innerHTML = (providers || []).filter((p) => p.requires_key).map((p) => `<option value="${esc(p.name)}">`).join('');
  } catch (e) { box.innerHTML = ''; box.append(emptyState('⛔', 'Failed', e.message)); }
}

async function loadSettingsKeys() {
  const list = $('#settings-keys-list');
  try {
    const s = await api('settings');
    const keys = s.keys || {};
    const entries = Object.entries(keys);
    const set = entries.filter(([, v]) => v === 'set').map(([k]) => k);
    const known = $('#keys-known');
    if (known) known.textContent = set.length ? `${set.length} key${set.length === 1 ? '' : 's'} stored.` : 'No keys set yet.';
    if (list) {
      list.innerHTML = '';
      if (!entries.length) { list.append(el('div', { class: 'text-sm text-muted' }, 'No keys configured yet.')); return; }
      entries.forEach(([name, state]) => {
        const ok = state === 'set';
        list.append(el('div', { class: 'provider-row' },
          el('div', { class: 'provider-name' }, name),
          el('div', { class: 'provider-avail' },
            el('span', { class: 'provider-dot ' + (ok ? 'ok' : 'no') }),
            el('span', {}, ok ? 'stored' : 'empty'))));
      });
    }
  } catch (e) { if (list) { list.innerHTML = ''; list.append(el('div', { class: 'text-sm text-muted' }, 'Failed to load keys')); } }
}

/* ============================================================
   MODAL / DRAWER plumbing
   ============================================================ */
function openModal(title, content, wide) {
  $('#modal-title').textContent = title;
  const body = $('#modal-body');
  body.innerHTML = '';
  body.append(content);
  $('#modal').classList.toggle('modal-wide', !!wide);
  $('#modal-overlay').classList.add('open');
}
function closeModal() {
  $('#modal-overlay').classList.remove('open');
  // tear down any chart inside the modal
  if (STATE.charts['modal-vid-chart']) { STATE.charts['modal-vid-chart'].destroy(); delete STATE.charts['modal-vid-chart']; }
}

/* ============================================================
   BOOT
   ============================================================ */
function bindGlobal() {
  // nav clicks
  $$('.nav-item').forEach((b) => b.addEventListener('click', () => { location.hash = '#/' + b.dataset.route; }));

  // modal / drawer close
  $('#modal-close').addEventListener('click', closeModal);
  $('#modal-overlay').addEventListener('click', (e) => { if (e.target === e.currentTarget) closeModal(); });
  $('#drawer-close').addEventListener('click', closeDrawer);
  $('#drawer-overlay').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      const overlayOpen = $('#modal-overlay').classList.contains('open');
      const drawerOpen = $('#drawer').classList.contains('open');
      const notifOpen = $('#notif-panel') && !$('#notif-panel').hidden;
      // close the top-most overlay first; otherwise dismiss the notif panel.
      if (overlayOpen || drawerOpen) { closeModal(); closeDrawer(); }
      else if (notifOpen) closeNotif();
    }
  });

  // dashboard buttons
  $('#dash-review').addEventListener('click', runPortfolioReview);
  $('#dash-clear-log').addEventListener('click', () => { STATE.logBuffer = []; $('#dash-log').innerHTML = ''; });

  // channels buttons
  $('#ch-new').addEventListener('click', openChannelCreate);
  $('#ch-review').addEventListener('click', runPortfolioReview);

  // global refresh
  $('#btn-refresh').addEventListener('click', async () => { await loadStats(); await loadChannels(); navigate(); toast('Refreshed', 'info', 1500); });

  // live activity / notifications panel
  setupNotifications();
}

async function loadJobsInitial() {
  try {
    const jobs = await api('jobs', { query: { limit: 40 } });
    (jobs || []).forEach((j) => {
      STATE.jobs[j.id] = { id: j.id, type: j.type, title: j.title, status: j.status, progress: j.progress, current_stage: j.current_stage, video_id: j.video_id, error: j.error };
    });
  } catch (e) { /* ignore */ }
}

async function boot() {
  bindGlobal();
  if (!location.hash) location.hash = '#/dashboard';
  connectWs();
  await Promise.all([loadStats(), loadChannels(), loadJobsInitial(), loadRecentActivity()]);
  navigate();
  $('#page-loader').style.display = 'none';
  // light periodic stats refresh as a safety net
  setInterval(loadStats, 30000);
}

document.addEventListener('DOMContentLoaded', boot);


/* ============================================================
   CLIP STUDIO — auto-cut + manual timeline editor
   ============================================================ */
const CLIP = { bound: false, poll: null, sources: [] };
function fmtTC(sec) { sec = Math.max(0, Number(sec) || 0); const m = Math.floor(sec / 60); const s = sec % 60; return `${m}:${s.toFixed(1).padStart(4, '0')}`; }
function parseTC(str) { if (typeof str === 'number') return str; const p = String(str).trim().split(':'); if (p.length === 2) return (Number(p[0]) || 0) * 60 + (Number(p[1]) || 0); return Number(str) || 0; }
const scoreColor = (s) => s >= 70 ? '#22c55e' : (s >= 45 ? '#f59e0b' : '#64748b');

async function renderClipStudio() {
  if (!CLIP.bound) {
    CLIP.bound = true;
    $('#clips-refresh')?.addEventListener('click', () => loadClipSources().then(loadClips));
    $('#clips-brandkit')?.addEventListener('click', openBrandKit);
    $('#clip-autocut')?.addEventListener('click', autoCutClips);
    $('#clip-source')?.addEventListener('change', () => { updateClipSourceMeta(); loadClips(); });
    $('#clip-upload')?.addEventListener('change', (e) => { if (e.target.files[0]) uploadClipSource(e.target.files[0]); });
  }
  if (!CLIP.styles) { try { CLIP.styles = await api('caption-styles'); } catch (e) { CLIP.styles = []; } }
  loadClipSources().then(loadClips);
}
async function loadClipSources() {
  const sel = $('#clip-source'); if (!sel) return;
  let sources = [];
  try { sources = await api('clips/sources') || []; } catch (e) { toast(e.message, 'error'); }
  CLIP.sources = sources;
  const prev = sel.value;
  sel.innerHTML = '';
  if (!sources.length) sel.append(el('option', { value: '' }, 'No sources — render a video or import a file'));
  sources.forEach((s) => {
    const val = JSON.stringify({ video_id: s.video_id, source_path: s.source_path });
    sel.append(el('option', { value: val }, `${s.kind === 'studio' ? '🎬' : '📥'} ${s.title} · ${fmtDur(s.duration)}`));
  });
  if (prev) sel.value = prev;
  updateClipSourceMeta();
}
function currentClipSource() { try { return JSON.parse($('#clip-source').value); } catch { return null; } }
function updateClipSourceMeta() {
  const s = currentClipSource(); const m = $('#clip-source-meta'); if (!m) return;
  const src = (CLIP.sources || []).find((x) => s && x.video_id === s.video_id && x.source_path === s.source_path);
  m.textContent = src ? `${src.kind === 'studio' ? 'Studio video' : 'Imported file'} · ${fmtDur(src.duration)}` : '';
}
async function autoCutClips() {
  const s = currentClipSource(); if (!s) { toast('Pick a source video first', 'warn'); return; }
  try {
    const r = await api('clips/suggest', { method: 'POST', body: { ...s, count: Number($('#clip-count').value) || 5, aspect: $('#clip-aspect').value } });
    toast('✂️ Finding the best moments… (job #' + r.job_id + ')', 'info');
    clipPoll(10);
  } catch (e) { toast(e.message, 'error'); }
}
async function uploadClipSource(file) {
  toast('⬆ Uploading ' + file.name + '…', 'info');
  const fd = new FormData(); fd.append('file', file);
  try {
    const res = await fetch('/api/clips/upload', { method: 'POST', body: fd });
    if (!res.ok) throw new Error('upload failed');
    await loadClipSources();
    toast('📥 Imported ' + file.name + ' — select it, then Auto-cut', 'success');
  } catch (e) { toast(e.message, 'error'); }
}
function clipPoll(times) { if (CLIP.poll) clearInterval(CLIP.poll); let n = 0; CLIP.poll = setInterval(() => { loadClips(); if (++n >= times) { clearInterval(CLIP.poll); CLIP.poll = null; } }, 3000); }
async function loadClips() {
  const grid = $('#clips-grid'); if (!grid) return;
  grid.innerHTML = ''; grid.append(spinner());
  const s = currentClipSource();
  let clips = [];
  try { clips = await api('clips', { query: { video_id: s && s.video_id ? s.video_id : undefined, limit: 200 } }) || []; }
  catch (e) { grid.innerHTML = ''; grid.append(emptyState('⛔', 'Failed', e.message)); return; }
  let list = clips;
  if (s && !s.video_id && s.source_path) list = clips.filter((c) => c.source_path === s.source_path);
  grid.innerHTML = '';
  if (!list.length) { grid.append(emptyState('✂️', 'No clips yet', 'Choose a source and hit “Auto-cut best moments”')); return; }
  list.forEach((c) => grid.append(clipCard(c)));
}
function clipCard(c) {
  const ready = c.status === 'ready' && c.out_path;
  const thumb = el('div', { class: 'clip-thumb' });
  if (ready) {
    const v = el('video', { src: `/api/clips/${c.id}/file`, muted: '', preload: 'metadata', playsinline: '' });
    v.addEventListener('mouseenter', () => v.play().catch(() => {}));
    v.addEventListener('mouseleave', () => { v.pause(); v.currentTime = 0; });
    thumb.append(v);
  } else thumb.append(el('div', { class: 'clip-thumb-ph' }, c.status === 'rendering' ? '⏳' : '✂️'));
  thumb.append(el('div', { class: 'clip-score', style: `background:${scoreColor(c.score)}` }, String(Math.round(c.score))));
  thumb.append(el('div', { class: 'clip-aspect-tag' }, c.aspect));
  const dur = c.end_sec - c.start_sec;
  const actions = el('div', { class: 'clip-actions' },
    actBtn('✂ Edit', 'btn-secondary', () => openClipEditor(c)),
    actBtn(ready ? '↻ Re-render' : '▶ Render', 'btn-primary', () => renderClip(c.id)),
    actBtn('📣 Publish', 'btn-success', () => openPublishDialog(c)));
  if (ready) actions.append(actBtn('⬇', 'btn-secondary', () => window.open(`/api/clips/${c.id}/file`, '_blank')));
  actions.append(actBtn('🗑', 'btn-danger', () => delClip(c.id)));
  return el('div', { class: 'clip-card' }, thumb,
    el('div', { class: 'clip-meta' },
      el('div', { class: 'clip-title' }, c.title || ('Clip #' + c.id)),
      el('div', { class: 'clip-times text-sm text-muted' }, `${fmtTC(c.start_sec)} → ${fmtTC(c.end_sec)} · ${dur.toFixed(1)}s`),
      el('div', { class: 'flex-row', style: 'gap:6px;margin-top:6px;flex-wrap:wrap;' }, chip(c.status), c.auto ? chip('auto', 'chip-auto') : chip('manual', 'chip-manual'))),
    actions);
}
async function renderClip(id) { try { const r = await api(`clips/${id}/render`, { method: 'POST' }); toast('🎬 Rendering clip… (job #' + r.job_id + ')', 'info'); clipPoll(8); } catch (e) { toast(e.message, 'error'); } }
async function delClip(id) { if (!confirm('Delete this clip?')) return; try { await api(`clips/${id}`, { method: 'DELETE' }); loadClips(); } catch (e) { toast(e.message, 'error'); } }
const clipSourceUrl = (c) => c.source_video_id ? `/api/videos/${c.source_video_id}/file?kind=video` : `/api/clips/source-file?path=${encodeURIComponent(c.source_path)}`;

function openClipEditor(c) {
  const st = { start: c.start_sec, end: c.end_sec, dur: Math.max(c.end_sec, 1) };
  let playingSel = false;
  const video = el('video', { class: 'ce-video', src: clipSourceUrl(c), controls: '', preload: 'metadata', playsinline: '' });
  const track = el('div', { class: 'tl-track' });
  const sel = el('div', { class: 'tl-sel' }), hIn = el('div', { class: 'tl-handle tl-in', title: 'Start' }),
    hOut = el('div', { class: 'tl-handle tl-out', title: 'End' }), playhead = el('div', { class: 'tl-playhead' });
  track.append(sel, hIn, hOut, playhead);
  const startIn = el('input', { class: 'form-control ce-tc', value: fmtTC(st.start) }),
    endIn = el('input', { class: 'form-control ce-tc', value: fmtTC(st.end) }),
    lenLbl = el('span', { class: 'ce-len' }, '');
  const clampMin = () => { if (st.end - st.start < 1) st.end = Math.min(st.dur, st.start + 1); };
  function paint() {
    const L = (st.start / st.dur) * 100, Wp = ((st.end - st.start) / st.dur) * 100;
    sel.style.left = L + '%'; sel.style.width = Wp + '%';
    hIn.style.left = L + '%'; hOut.style.left = (L + Wp) + '%';
    startIn.value = fmtTC(st.start); endIn.value = fmtTC(st.end);
    lenLbl.textContent = (st.end - st.start).toFixed(1) + 's';
  }
  video.addEventListener('loadedmetadata', () => { st.dur = video.duration || st.dur; paint(); });
  video.addEventListener('timeupdate', () => { playhead.style.left = (video.currentTime / st.dur * 100) + '%'; if (playingSel && video.currentTime >= st.end) { video.pause(); playingSel = false; } });
  const pos2time = (clientX) => { const r = track.getBoundingClientRect(); const x = Math.min(Math.max(clientX - r.left, 0), r.width); return (x / r.width) * st.dur; };
  const drag = (which) => (e) => {
    e.preventDefault();
    const move = (ev) => {
      const t = pos2time(ev.clientX);
      if (which === 'in') st.start = Math.max(0, Math.min(t, st.end - 1));
      else st.end = Math.min(st.dur, Math.max(t, st.start + 1));
      clampMin(); paint(); video.currentTime = which === 'in' ? st.start : st.end;
    };
    const up = () => { document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up); };
    document.addEventListener('pointermove', move); document.addEventListener('pointerup', up);
  };
  hIn.addEventListener('pointerdown', drag('in'));
  hOut.addEventListener('pointerdown', drag('out'));
  track.addEventListener('click', (e) => { if (e.target === track) video.currentTime = pos2time(e.clientX); });
  startIn.addEventListener('change', () => { st.start = Math.max(0, Math.min(parseTC(startIn.value), st.end - 1)); clampMin(); paint(); video.currentTime = st.start; });
  endIn.addEventListener('change', () => { st.end = Math.min(st.dur, Math.max(parseTC(endIn.value), st.start + 1)); clampMin(); paint(); video.currentTime = st.end; });
  const nudge = (which, d) => () => { if (which === 'in') st.start = Math.max(0, Math.min(st.start + d, st.end - 1)); else st.end = Math.min(st.dur, Math.max(st.end + d, st.start + 1)); clampMin(); paint(); video.currentTime = which === 'in' ? st.start : st.end; };
  const aspectSel = el('select', { class: 'form-control' }, ...['9:16', '1:1', '16:9'].map((a) => el('option', { value: a, selected: a === c.aspect ? '' : null }, a)));
  const capChk = el('input', { type: 'checkbox' }); capChk.checked = !(c.options && c.options.captions === false);
  const titleIn = el('input', { class: 'form-control', value: c.title || '', placeholder: 'On-screen hook / title' });
  const ctaIn = el('input', { class: 'form-control', value: (c.options && c.options.cta) || '', placeholder: 'End CTA — e.g. Follow for more' });
  const styleSel = el('select', { class: 'form-control' },
    ...((CLIP.styles && CLIP.styles.length ? CLIP.styles : [{ id: 'karaoke', label: 'Karaoke Gold', active: '#FFE100' }])
      .map((s) => el('option', { value: s.id, selected: (c.options && c.options.caption_style) === s.id ? '' : null }, s.label))));
  const activeColor = el('input', { type: 'color', class: 'ce-color', value: (c.options && c.options.caption_active) || styleActive(styleSel.value) });
  const fontSel = el('select', { class: 'form-control' },
    ...['Arial', 'Arial Black', 'Impact', 'Verdana', 'Georgia', 'Trebuchet MS'].map((f) => el('option', { value: f, selected: (c.options && c.options.caption_font) === f ? '' : null }, f)));
  const upperChk = el('input', { type: 'checkbox' }); upperChk.checked = !(c.options && c.options.uppercase === false);
  styleSel.addEventListener('change', () => { activeColor.value = styleActive(styleSel.value); });
  const playBtn = el('button', { class: 'btn btn-secondary btn-sm', onclick: () => { video.currentTime = st.start; video.play(); playingSel = true; } }, '▶ Play selection');
  async function save(render) {
    try {
      await api(`clips/${c.id}`, { method: 'PATCH', body: { start_sec: +st.start.toFixed(2), end_sec: +st.end.toFixed(2), aspect: aspectSel.value, title: titleIn.value, options: { captions: capChk.checked, cta: ctaIn.value, heading: titleIn.value, caption_style: styleSel.value, caption_active: activeColor.value, caption_font: fontSel.value, uppercase: upperChk.checked } } });
      toast('💾 Saved', 'success');
      if (render) { const r = await api(`clips/${c.id}/render`, { method: 'POST' }); toast('🎬 Rendering… (job #' + r.job_id + ')', 'info'); clipPoll(8); }
      closeModal(); loadClips();
    } catch (e) { toast(e.message, 'error'); }
  }
  const body = el('div', { class: 'clip-editor' },
    el('div', { class: 'ce-stage' }, video),
    el('div', { class: 'ce-tl' }, track,
      el('div', { class: 'ce-tlrow' },
        el('div', { class: 'flex-row', style: 'gap:6px;align-items:center;' }, el('span', { class: 'text-sm text-muted' }, 'In'), actBtn('−.5', 'btn-secondary', nudge('in', -0.5)), startIn, actBtn('+.5', 'btn-secondary', nudge('in', 0.5))),
        el('div', { class: 'ce-len-wrap' }, playBtn, el('span', { class: 'ce-len-badge' }, lenLbl)),
        el('div', { class: 'flex-row', style: 'gap:6px;align-items:center;' }, el('span', { class: 'text-sm text-muted' }, 'Out'), actBtn('−.5', 'btn-secondary', nudge('out', -0.5)), endIn, actBtn('+.5', 'btn-secondary', nudge('out', 0.5))))),
    el('div', { class: 'ce-opts' },
      field('Aspect', aspectSel),
      field('Caption style', styleSel),
      field('Highlight colour', activeColor),
      field('Font', fontSel),
      field('Captions', el('label', { class: 'switch-label' }, capChk, el('span', {}, ' On'))),
      field('Uppercase', el('label', { class: 'switch-label' }, upperChk, el('span', {}, ' CAPS'))),
      field('Intro / hook title', titleIn),
      field('Outro CTA', ctaIn)),
    el('div', { class: 'flex-row', style: 'gap:10px;justify-content:flex-end;margin-top:6px;' },
      actBtn('Cancel', 'btn-secondary', closeModal),
      actBtn('💾 Save', 'btn-secondary', () => save(false)),
      actBtn('💾 Save & Render', 'btn-primary', () => save(true))));
  openModal('✂️ Edit clip — drag the handles to set the exact in / out', body, true);
  paint();
}

/* ============================================================
   SOCIAL PUBLISH — accounts, compose, schedule, A/B
   ============================================================ */
const PLATFORMS = [{ id: 'youtube', ic: '▶️', name: 'YouTube' }, { id: 'tiktok', ic: '🎵', name: 'TikTok' }, { id: 'instagram', ic: '📸', name: 'Instagram' }, { id: 'facebook', ic: '📘', name: 'Facebook' }];
const platformInfo = (id) => PLATFORMS.find((p) => p.id === id) || { ic: '🌐', name: id };
const metricPill = (ic, v) => el('span', { class: 'mpill' }, ic + ' ' + fmtNum(v || 0));
const PUB = { bound: false };

async function renderPublish() {
  if (!PUB.bound) {
    PUB.bound = true;
    $('#pub-refresh')?.addEventListener('click', renderPublish);
    $('#pub-autopublish')?.addEventListener('change', async (e) => { try { await api('settings', { method: 'POST', body: { social_autopublish: e.target.checked } }); toast('Auto-publish ' + (e.target.checked ? 'ON' : 'OFF'), 'info'); } catch (err) { toast(err.message, 'error'); } });
  }
  loadPubStatus(); loadBestTime(); loadPosts();
}
async function loadPubStatus() {
  const box = $('#pub-accounts'); if (!box) return;
  box.innerHTML = '<div class="card-title">Platforms &amp; accounts</div>';
  let st = {}; try { st = await api('social/status') || {}; } catch (e) {}
  const auto = $('#pub-autopublish'); if (auto) auto.checked = !!st.autopublish;
  const row = el('div', { class: 'platform-row' });
  PLATFORMS.forEach((p) => {
    const s = (st.platforms || {})[p.id] || {};
    row.append(el('div', { class: 'platform-chip ' + (s.connected ? 'on' : 'off') },
      el('span', { class: 'pc-ic' }, p.ic),
      el('div', { style: 'flex:1;min-width:96px;' }, el('div', { class: 'pc-name' }, p.name),
        el('div', { class: 'pc-mode text-sm' }, s.connected ? (s.handle || 'connected') : (s.mode === 'manual' ? 'manual export' : 'not connected'))),
      el('span', { class: 'pc-dot ' + (s.connected ? 'g' : (s.mode === 'manual' ? 'y' : 'r')) }),
      actBtn(s.connected ? 'Manage' : 'Connect', s.connected ? 'btn-secondary' : 'btn-primary', () => openConnect(p, s))));
  });
  box.append(row);
  box.append(el('div', { class: 'text-sm text-muted', style: 'margin-top:10px;' },
    'No API token for a platform? Posts still generate a ready-to-upload bundle (video + caption) you can post by hand. Add tokens in Settings to publish automatically.'));
}
async function loadBestTime() {
  const box = $('#pub-besttime'); if (!box) return;
  box.innerHTML = '';
  let d = {}; try { d = await api('social/besttime') || {}; } catch (e) { box.append(emptyState('🕑', '—', '')); return; }
  const grid = el('div', { class: 'bt-grid' });
  PLATFORMS.forEach((p) => {
    const slots = (d.next && d.next[p.id]) || [];
    const col = el('div', { class: 'bt-col' }, el('div', { class: 'bt-head' }, p.ic + ' ' + p.name));
    slots.slice(0, 3).forEach((s) => col.append(el('div', { class: 'bt-slot' }, el('span', {}, s.local), el('span', { class: 'bt-score' }, Math.round(s.score)))));
    if (!slots.length) col.append(el('div', { class: 'text-sm text-muted' }, '—'));
    grid.append(col);
  });
  box.append(grid);
  box.append(el('div', { class: 'text-sm text-muted', style: 'margin-top:8px;' }, `Timezone: ${d.timezone || ''}`));
}
async function loadPosts() {
  const grid = $('#pub-posts'); if (!grid) return;
  grid.innerHTML = ''; grid.append(spinner());
  let posts = []; try { posts = await api('social/posts', { query: { limit: 200 } }) || []; } catch (e) {}
  grid.innerHTML = '';
  if (!posts.length) { grid.append(emptyState('📣', 'No posts yet', 'Publish a clip from Clip Studio, or create an A/B test')); return; }
  posts.forEach((p) => grid.append(postCard(p)));
}
function postCard(p) {
  const pi = platformInfo(p.platform);
  const m = (p.meta && p.meta.metrics) || {};
  const actions = el('div', { class: 'clip-actions' });
  if (['draft', 'scheduled', 'manual_ready', 'failed'].includes(p.status)) actions.append(actBtn('🚀 Publish now', 'btn-success', () => publishPost(p.id)));
  if (p.permalink && p.status === 'published') actions.append(actBtn('🔗 Open', 'btn-secondary', () => window.open(p.permalink, '_blank')));
  actions.append(actBtn('🗑', 'btn-danger', () => delPost(p.id)));
  return el('div', { class: 'post-card' },
    el('div', { class: 'flex-row', style: 'justify-content:space-between;align-items:center;' },
      el('div', { class: 'flex-row', style: 'gap:8px;align-items:center;' }, el('span', { style: 'font-size:20px;' }, pi.ic), el('strong', {}, pi.name), p.variant_label ? chip(p.variant_label, 'chip-auto') : null, p.is_winner ? chip('🏆', 'chip-scale') : null),
      chip(p.status)),
    el('div', { class: 'post-cap text-sm' }, (p.caption || p.title || '').slice(0, 140)),
    el('div', { class: 'text-sm text-muted' }, p.scheduled_at ? ('🗓 ' + fmtDateTime(p.scheduled_at)) : (p.published_at ? ('✅ ' + fmtDateTime(p.published_at)) : 'draft')),
    p.status === 'published' ? el('div', { class: 'flex-row post-metrics' }, metricPill('▶', m.views), metricPill('❤', m.likes), metricPill('💬', m.comments), metricPill('↗', m.shares)) : null,
    actions);
}
async function publishPost(id) { try { const r = await api(`social/posts/${id}/publish`, { method: 'POST' }); toast('🚀 Publishing… (job #' + r.job_id + ')', 'info'); setTimeout(loadPosts, 2500); } catch (e) { toast(e.message, 'error'); } }
async function delPost(id) { if (!confirm('Delete this post?')) return; try { await api(`social/posts/${id}`, { method: 'DELETE' }); loadPosts(); if (currentRoute() === 'social') renderSocial(); } catch (e) { toast(e.message, 'error'); } }

function openPublishDialog(clip) {
  const chks = {};
  const platRow = el('div', { class: 'flex-row', style: 'gap:10px;flex-wrap:wrap;' });
  PLATFORMS.forEach((p) => { const cb = el('input', { type: 'checkbox' }); cb.checked = true; chks[p.id] = cb; platRow.append(el('label', { class: 'plat-check' }, cb, el('span', {}, ' ' + p.ic + ' ' + p.name))); });
  const capIn = el('textarea', { class: 'form-control', rows: '3', placeholder: 'Caption…' }, clip.caption || clip.title || '');
  const tagIn = el('input', { class: 'form-control', placeholder: '#hashtags (space separated)', value: (clip.hashtags || []).join(' ') });
  const schedChk = el('input', { type: 'checkbox' }); schedChk.checked = true;
  const abChk = el('input', { type: 'checkbox' });
  const variIn = el('input', { class: 'form-control', type: 'number', min: '2', max: '4', value: '2', style: 'width:70px;' });
  const selectedPlatforms = () => PLATFORMS.filter((p) => chks[p.id].checked).map((p) => p.id);
  const tags = () => tagIn.value.split(/\s+/).filter(Boolean);
  async function go() {
    const plats = selectedPlatforms(); if (!plats.length) { toast('Pick a platform', 'warn'); return; }
    try {
      if (abChk.checked) {
        const r = await api('social/ab', { method: 'POST', body: { clip_id: clip.id, platforms: plats, variants: Number(variIn.value) || 2, base_title: clip.title, base_caption: capIn.value, hashtags: tags(), schedule: schedChk.checked } });
        toast(`🧪 A/B test created — ${r.post_ids.length} posts across ${plats.length} platform(s)`, 'success');
      } else {
        for (const pl of plats) await api('social/posts', { method: 'POST', body: { platform: pl, clip_id: clip.id, title: clip.title, caption: capIn.value, hashtags: tags(), schedule: schedChk.checked } });
        toast(`📣 Queued ${plats.length} post(s) ${schedChk.checked ? 'at best times' : 'as drafts'}`, 'success');
      }
      closeModal();
      if (currentRoute() === 'publish') loadPosts();
    } catch (e) { toast(e.message, 'error'); }
  }
  const body = el('div', { class: 'flex-col', style: 'gap:14px;' },
    el('div', { class: 'text-sm text-muted' }, `Clip: ${clip.title || ('#' + clip.id)} · ${(clip.end_sec - clip.start_sec).toFixed(1)}s · ${clip.aspect}${clip.status !== 'ready' ? ' (renders on publish)' : ''}`),
    field('Platforms', platRow),
    field('Caption', capIn),
    field('Hashtags', tagIn),
    field('', el('label', { class: 'switch-label' }, schedChk, el('span', {}, ' Schedule at each platform’s best time (2026 data)'))),
    field('', el('div', { class: 'flex-row', style: 'gap:10px;align-items:center;' }, el('label', { class: 'switch-label' }, abChk, el('span', {}, ' A/B test — post')), variIn, el('span', { class: 'text-sm text-muted' }, 'fresh hook variants, keep the winner'))),
    el('div', { class: 'flex-row', style: 'gap:10px;justify-content:flex-end;' }, actBtn('Cancel', 'btn-secondary', closeModal), actBtn('🚀 Queue posts', 'btn-primary', go)));
  openModal('📣 Publish “' + (clip.title || ('Clip #' + clip.id)) + '”', body, true);
}

/* ============================================================
   SOCIAL ANALYTICS — cross-platform metrics + A/B winners
   ============================================================ */
const SOC = { bound: false };
async function renderSocial() {
  if (!SOC.bound) {
    SOC.bound = true;
    $('#soc-sync')?.addEventListener('click', async () => { try { const r = await api('social/metrics/sync', { method: 'POST' }); toast('🔄 Syncing metrics… (job #' + r.job_id + ')', 'info'); setTimeout(renderSocial, 3000); } catch (e) { toast(e.message, 'error'); } });
  }
  loadSocialSummary();
}
async function loadSocialSummary() {
  let d = {}; try { d = await api('social/metrics') || {}; } catch (e) {}
  const sum = $('#soc-summary');
  if (sum) {
    sum.innerHTML = '';
    const totals = { posts: 0, views: 0, likes: 0, comments: 0, shares: 0 };
    Object.values(d.platforms || {}).forEach((a) => { for (const k in totals) totals[k] += a[k] || 0; });
    [['Posts', totals.posts, '📣'], ['Views', totals.views, '▶'], ['Likes', totals.likes, '❤'], ['Comments', totals.comments, '💬'], ['Shares', totals.shares, '↗']].forEach(([lbl, v, ic]) =>
      sum.append(el('div', { class: 'stat-card' }, el('div', { class: 'stat-ic' }, ic), el('div', { class: 'stat-v' }, fmtNum(v)), el('div', { class: 'stat-l' }, lbl))));
    PLATFORMS.forEach((p) => { const a = (d.platforms || {})[p.id]; if (a) sum.append(el('div', { class: 'stat-card' }, el('div', { class: 'stat-ic' }, p.ic), el('div', { class: 'stat-v' }, fmtNum(a.views)), el('div', { class: 'stat-l' }, p.name + ' views'))); });
  }
  const abBox = $('#soc-ab');
  if (abBox) {
    abBox.innerHTML = '';
    const posts = d.posts || [], groups = {};
    posts.forEach((p) => { if (p.variant_group) (groups[p.variant_group] = groups[p.variant_group] || []).push(p); });
    const keys = Object.keys(groups);
    if (!keys.length) abBox.append(el('div', { class: 'text-sm text-muted' }, 'No A/B tests yet. Publish a clip with “A/B test” enabled to compare hooks and keep the winner.'));
    keys.forEach((g) => abBox.append(abRow(g, groups[g])));
  }
  const pb = $('#soc-posts');
  if (pb) { pb.innerHTML = ''; const posts = d.posts || []; if (!posts.length) pb.append(el('div', { class: 'text-sm text-muted' }, 'No posts yet.')); else posts.slice(0, 30).forEach((p) => pb.append(postCard(p))); }
}
function abRow(group, posts) {
  const byPlat = {}; posts.forEach((p) => { (byPlat[p.platform] = byPlat[p.platform] || []).push(p); });
  const wrap = el('div', { class: 'ab-group' }, el('div', { class: 'flex-row', style: 'gap:8px;align-items:center;' }, el('strong', {}, '🧪 ' + group), el('span', { class: 'text-sm text-muted' }, posts.length + ' posts')));
  Object.entries(byPlat).forEach(([plat, ps]) => {
    const pi = platformInfo(plat);
    const row = el('div', { class: 'ab-plat' }, el('span', {}, pi.ic + ' ' + pi.name));
    ps.forEach((p) => { const m = (p.meta && p.meta.metrics) || {}; row.append(el('span', { class: 'ab-var ' + (p.is_winner ? 'win' : '') }, `${p.variant_label}: ${fmtNum(m.views || 0)}👁 ${p.is_winner ? '🏆' : ''}`)); });
    wrap.append(row);
  });
  return wrap;
}

/* ── brand kit + caption picker + platform connect ────────────────────────── */
function styleActive(id) { const s = (CLIP.styles || []).find((x) => x.id === id); return (s && s.active) || '#FFE100'; }

async function openBrandKit() {
  if (!CLIP.styles) { try { CLIP.styles = await api('caption-styles'); } catch (e) { CLIP.styles = []; } }
  let bk = {}; try { bk = await api('brandkit') || {}; } catch (e) {}
  const styleSel = el('select', { class: 'form-control' }, ...((CLIP.styles && CLIP.styles.length ? CLIP.styles : [{ id: 'karaoke', label: 'Karaoke Gold' }]).map((s) => el('option', { value: s.id, selected: bk.caption_style === s.id ? '' : null }, s.label))));
  const color = el('input', { type: 'color', class: 'ce-color', value: bk.brand_color || '#FFE100' });
  const fontSel = el('select', { class: 'form-control' }, ...['Arial', 'Arial Black', 'Impact', 'Verdana'].map((f) => el('option', { value: f, selected: bk.caption_font === f ? '' : null }, f)));
  const wm = el('input', { type: 'checkbox' }); wm.checked = !!bk.watermark;
  const logoInput = el('input', { type: 'file', accept: 'image/*' });
  const logoStatus = el('span', { class: 'text-sm text-muted' }, bk.has_logo ? 'logo set ✓' : 'no logo');
  logoInput.addEventListener('change', async () => {
    if (!logoInput.files[0]) return;
    const fd = new FormData(); fd.append('file', logoInput.files[0]);
    try { const res = await fetch('/api/brandkit/logo', { method: 'POST', body: fd }); if (!res.ok) throw new Error('upload failed'); logoStatus.textContent = 'logo set ✓'; wm.checked = true; toast('Logo uploaded', 'success'); } catch (e) { toast(e.message, 'error'); }
  });
  async function save() { try { await api('brandkit', { method: 'POST', body: { caption_style: styleSel.value, brand_color: color.value, caption_font: fontSel.value, watermark: wm.checked } }); toast('🎨 Brand kit saved — new renders use it by default', 'success'); closeModal(); } catch (e) { toast(e.message, 'error'); } }
  openModal('🎨 Brand Kit', el('div', { class: 'flex-col', style: 'gap:14px;' },
    el('div', { class: 'text-sm text-muted' }, 'Defaults applied to every clip you render — each clip can still override in its editor.'),
    field('Default caption style', styleSel),
    field('Brand / highlight colour', color),
    field('Caption font', fontSel),
    field('Logo', el('div', { class: 'flex-row', style: 'gap:10px;align-items:center;' }, logoInput, logoStatus)),
    field('', el('label', { class: 'switch-label' }, wm, el('span', {}, ' Watermark clips with the logo (top-right)'))),
    el('div', { class: 'flex-row', style: 'gap:10px;justify-content:flex-end;' }, actBtn('Cancel', 'btn-secondary', closeModal), actBtn('💾 Save', 'btn-primary', save))), true);
}

function tokenHelp(id) {
  return { tiktok: 'TikTok: a Content Posting API access token (your app must be audited for public posts).', instagram: 'Instagram: a Meta Graph token with instagram_content_publish + your IG Business user id (App Review needed for accounts you don’t own).', facebook: 'Facebook: a Page access token with pages_manage_posts + your Page id.' }[id] || 'Paste the platform access token.';
}

function openConnect(p, s) {
  if (p.id === 'youtube') { toast('YouTube connects via Settings (OAuth). Opening Settings…', 'info', 5000); location.hash = '#/settings'; return; }
  const fields = {}, rows = [];
  const tok = el('input', { class: 'form-control', type: 'password', placeholder: 'Access token' }); fields.token = tok; rows.push(field('Access token', tok));
  if (p.id === 'instagram') { const ig = el('input', { class: 'form-control', placeholder: 'IG Business user id (numeric)' }); fields.ig_user_id = ig; rows.push(field('Instagram user ID', ig)); }
  if (p.id === 'facebook') { const pid = el('input', { class: 'form-control', placeholder: 'Facebook Page ID' }); fields.page_id = pid; rows.push(field('Page ID', pid)); const pat = el('input', { class: 'form-control', type: 'password', placeholder: 'Page access token (optional)' }); fields.page_access_token = pat; rows.push(field('Page access token', pat)); }
  const handle = el('input', { class: 'form-control', placeholder: '@handle (for display)' }); fields.handle = handle; rows.push(field('Handle (optional)', handle));
  async function save() { const body = { platform: p.id, fields: {} }; for (const k in fields) body.fields[k] = fields[k].value; try { await api('social/connect', { method: 'POST', body }); toast(`✅ ${p.name} connected`, 'success'); closeModal(); if (currentRoute() === 'publish') loadPubStatus(); } catch (e) { toast(e.message, 'error'); } }
  const actions = el('div', { class: 'flex-row', style: 'gap:10px;justify-content:flex-end;' });
  if (s && s.connected) actions.append(actBtn('Disconnect', 'btn-danger', async () => { try { await api('social/disconnect', { method: 'POST', body: { platform: p.id } }); toast(`${p.name} disconnected`, 'info'); closeModal(); if (currentRoute() === 'publish') loadPubStatus(); } catch (e) { toast(e.message, 'error'); } }));
  actions.append(actBtn('Cancel', 'btn-secondary', closeModal), actBtn('💾 Save', 'btn-primary', save));
  openModal(`${p.ic} Connect ${p.name}`, el('div', { class: 'flex-col', style: 'gap:14px;' }, el('div', { class: 'text-sm text-muted' }, tokenHelp(p.id)), ...rows, actions), true);
}
