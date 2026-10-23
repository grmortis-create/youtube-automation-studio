/* ============================================================
   hunt.js — themes the studio researches on its own schedule.

   Left: the hunts ("streamers every day at 09:00 and 18:00"). Right: what they
   found, ranked, with the creator credit on every card. Select clips, then
   download, remix them into shorts (new voice, captions, credit) or hand them
   to the long-form agent.
   ============================================================ */
'use strict';

const HUNT = { selected: null, status: '', picked: new Set(), meta: null };
const FOUND_STATUS = [['', 'New & kept'], ['ready', 'Downloaded'], ['remixed', 'Remixed'], ['posted', 'Posted'], ['rejected', 'Rejected']];
const PLAT_ICON = { youtube: '▶ YouTube', tiktok: '♪ TikTok', twitch: '◆ Twitch', kick: '◼ Kick', instagram: '◎ Instagram', x: '✕ X', reddit: '● Reddit' };
const DAYS = [['mon', 'Mon'], ['tue', 'Tue'], ['wed', 'Wed'], ['thu', 'Thu'], ['fri', 'Fri'], ['sat', 'Sat'], ['sun', 'Sun']];

ROUTES.hunt = async function renderHunt() {
  await loadChannels();
  HUNT.meta = HUNT.meta || await api('hunts/themes').catch(() => ({ themes: [], sources: [] }));
  const host = clear($('#hunt-panel'));
  host.append(el('div', { class: 'split' },
    el('div', { class: 'col', id: 'hunt-list' }, el('div', { class: 'skeleton', style: 'height:200px' })),
    el('div', { id: 'hunt-main' }, el('div', { class: 'skeleton', style: 'height:300px' }))));
  await paintHuntList();
  await paintFound();
  if (!renderHunt._bound) {
    renderHunt._bound = true;
    onWs((msg) => {
      if (STATE.route !== 'hunt') return;
      const job = msg.job || msg.data;
      if ((msg.type === 'job_update' || msg.type === 'job') && job && ['hunt', 'remix', 'compile'].includes(job.type)
          && !['running', 'queued'].includes(job.status)) {
        debounce(() => { paintHuntList(); paintFound(); }, 900)();
      }
    });
  }
};

async function paintHuntList() {
  const host = $('#hunt-list');
  if (!host) return;
  const hunts = await api('hunts').catch(() => []);
  clear(host).append(frag(
    el('div', { class: 'row' },
      el('div', { class: 'section-label', style: 'margin:0' }, 'Hunts'),
      el('div', { class: 'spacer' }),
      el('button', { class: 'btn btn-sm', onclick: () => openQuickHunt() }, 'Quick hunt'),
      el('button', { class: 'btn btn-primary btn-sm', onclick: () => openHuntEditor(null) }, '+ New')),
    el('div', { class: `hunt-item ${HUNT.selected == null ? 'active' : ''}`, onclick: () => { HUNT.selected = null; paintHuntList(); paintFound(); } },
      el('div', { class: 'bold' }, 'Everything found'),
      el('div', { class: 'tiny muted' }, 'All hunts, newest first')),
    hunts.length ? hunts.map(huntItem) : el('div', { class: 'card' }, el('div', { class: 'small muted' },
      'No hunts yet. Make one: pick a theme, the times it should run, and what to do with the best finds.'))));
}

function scheduleText(h) {
  const s = h.schedule || {};
  const times = (s.times && s.times.length) ? s.times.join(', ') : (s.hour != null ? `${String(s.hour).padStart(2, '0')}:${String(s.minute || 0).padStart(2, '0')}` : '—');
  const days = (s.days && s.days.length && s.days.length < 7) ? s.days.map((d) => d[0].toUpperCase() + d.slice(1)).join(' ') : 'every day';
  return `${times} · ${days}`;
}

function huntItem(h) {
  const c = h.counts || {};
  const running = h.status === 'running';
  return el('div', { class: `hunt-item ${HUNT.selected === h.id ? 'active' : ''}`, onclick: () => { HUNT.selected = h.id; paintHuntList(); paintFound(); } },
    el('div', { class: 'row', style: 'gap:8px' },
      el('div', { class: 'bold truncate', style: 'flex:1' }, h.name || h.theme),
      running ? livePill('hunting') : el('span', { class: `pill ${h.enabled ? 'good' : ''}` }, el('span', { class: 'dot' }), h.enabled ? 'on' : 'off')),
    el('div', { class: 'tiny muted' }, `${h.theme} · ${scheduleText(h)}`),
    el('div', { class: 'tiny muted' },
      h.next_run && h.enabled ? `next: ${new Date(h.next_run).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}` : '',
      h.last_run_at ? ` · last: ${fmtAgo(h.last_run_at)}` : ''),
    el('div', { class: 'row', style: 'gap:6px' },
      el('span', { class: 'tiny' }, `${c.found || 0} new · ${c.ready || 0} downloaded · ${c.remixed || 0} remixed`),
      el('div', { class: 'spacer' }),
      el('button', { class: 'btn btn-ghost btn-sm', title: 'Edit', onclick: (e) => { e.stopPropagation(); openHuntEditor(h); } }, '✎'),
      el('button', { class: 'btn btn-sm', disabled: running, title: 'Run now',
        onclick: async (e) => {
          e.stopPropagation();
          try {
            const r = await api(`hunts/${h.id}/run`, { method: 'POST' });
            toast(`Hunting “${h.theme}”…`, 'accent');
            paintHuntList();
            watchJob(r.job_id).then(() => { toast(`Hunt “${h.theme}” finished`, 'good'); if (STATE.route === 'hunt') { paintHuntList(); paintFound(); } })
              .catch((err) => toast(`Hunt failed: ${err.message}`, 'critical', 9000));
          } catch (err) { toast(err.message, 'critical'); }
        } }, '▶ Run')));
}

/* ── the found-clips inbox ──────────────────────────────────────────────── */
async function paintFound() {
  const host = $('#hunt-main');
  if (!host) return;
  const hunts = await api('hunts').catch(() => []);
  const h = hunts.find((x) => x.id === HUNT.selected);
  const rows = await api('found', { query: { hunt_id: HUNT.selected, status: HUNT.status || null, limit: 150 } }).catch(() => []);
  HUNT.picked = new Set([...HUNT.picked].filter((id) => rows.some((r) => r.id === id)));
  const plan = h && h.stats ? h.stats.last_plan : null;
  const headlines = h && h.stats ? (h.stats.last_headlines || []) : [];
  clear(host).append(frag(
    h ? el('div', { class: 'card', style: 'margin-bottom:14px' },
      el('div', { class: 'card-head' },
        el('div', {}, el('div', { class: 'card-title' }, h.name || h.theme),
          el('div', { class: 'tiny muted' }, `Sources: ${(h.sources || []).join(', ') || 'default'} · keeps ${(h.filters || {}).limit || 30} · downloads top ${(h.actions || {}).download ?? 6}`
            + ((h.actions || {}).remix ? ' · auto-remix' : '') + ((h.actions || {}).post ? ' · auto-post' : '') + ((h.actions || {}).longform ? ' · auto long-form' : '')))),
      plan && (plan.names || []).length ? el('div', { class: 'small' }, el('b', {}, 'In the news: '), plan.names.slice(0, 8).join(' · ')) : null,
      headlines.length ? el('div', { class: 'tiny muted', style: 'margin-top:6px' }, headlines.slice(0, 3).map((x) => x.title).join('  •  ')) : null,
      plan ? el('div', { class: 'tiny muted', style: 'margin-top:6px' }, `Searched: ${(plan.queries || []).slice(0, 6).join(' · ')}`) : null) : null,
    el('div', { class: 'chips', style: 'margin-bottom:14px' }, FOUND_STATUS.map(([k, label]) =>
      el('button', { class: `chip ${HUNT.status === k ? 'on' : ''}`, onclick: () => { HUNT.status = k; paintFound(); } }, label))),
    selectionBar(rows),
    rows.length ? el('div', { class: 'clipgrid' }, rows.map(foundCard))
      : el('div', { class: 'empty' }, el('div', { class: 'empty-icon' }, '🔎'),
          el('div', { class: 'empty-title' }, 'Nothing found yet'),
          el('div', { class: 'small' }, 'Run a hunt — it researches the theme, then keeps the most viral recent clips.'))));
}

function selectionBar(rows) {
  const n = HUNT.picked.size;
  if (!n) return el('div', { class: 'tiny muted', style: 'margin-bottom:10px' }, 'Tick clips to download, remix or compile them.');
  const ids = [...HUNT.picked];
  return el('div', { class: 'selbar' },
    el('span', { class: 'bold' }, `${n} selected`),
    el('button', { class: 'btn btn-sm', onclick: () => { HUNT.picked.clear(); paintFound(); } }, 'Clear'),
    el('div', { class: 'spacer' }),
    el('button', { class: 'btn btn-sm', onclick: async (e) => {
      e.currentTarget.disabled = true;
      for (const id of ids) { await api(`found/${id}/download`, { method: 'POST', timeout: 600000 }).catch((err) => toast(`#${id}: ${err.message}`, 'warning')); }
      toast('Downloaded', 'good'); paintFound();
    } }, '⬇ Download'),
    el('button', { class: 'btn btn-ai btn-sm', onclick: () => openRemix(ids) }, '✦ Remix into shorts'),
    el('button', { class: 'btn btn-primary btn-sm', disabled: n < 2, title: n < 2 ? 'pick at least 2' : '', onclick: () => openCompile(ids) }, '▣ Make long-form'),
    el('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
      for (const id of ids) await api(`found/${id}/reject`, { method: 'POST' }).catch(() => {});
      HUNT.picked.clear(); paintFound();
    } }, 'Reject'));
}

function foundCard(f) {
  const picked = HUNT.picked.has(f.id);
  const box = el('input', { type: 'checkbox', class: 'ccard-select', checked: picked });
  box.addEventListener('click', (e) => e.stopPropagation());
  box.addEventListener('change', () => { if (box.checked) HUNT.picked.add(f.id); else HUNT.picked.delete(f.id); paintFound(); });
  const when = f.published_at || f.created_at;
  const thumb = el('div', { class: 'ccard-thumb', onclick: () => openFound(f) },
    f.has_file ? el('video', { src: `/api/found/${f.id}/file#t=1`, muted: true, preload: 'metadata', playsinline: true })
      : f.thumbnail_url ? el('img', { src: f.thumbnail_url, loading: 'lazy', alt: '', referrerpolicy: 'no-referrer' })
      : el('span', {}, '▭'),
    el('span', { class: 'badge tl' }, PLAT_ICON[f.platform] || f.platform),
    box,
    f.score ? el('span', { class: 'badge bl score' }, `${Math.round(f.score)}`) : null,
    f.duration ? el('span', { class: 'badge br' }, fmtDur(f.duration)) : null);
  const statusKind = { ready: 'good', remixed: 'accent', posted: 'good', failed: 'critical', rejected: '' }[f.status] || '';
  return el('div', { class: `ccard ${picked ? 'selected' : ''}` },
    thumb,
    el('div', { class: 'ccard-body' },
      el('div', { class: 'ccard-title', title: f.title }, f.title || f.url),
      el('div', { class: 'ccard-meta' },
        el('span', {}, `${fmtNum(f.views)} views`),
        when ? el('span', {}, `· ${fmtAgo(when)}`) : null),
      el('div', { class: 'ccard-meta' },
        el('span', { class: `pill ${statusKind}` }, el('span', { class: 'dot' }), f.status),
        f.creator ? el('span', { class: 'truncate tiny', title: 'creator credit' }, `@${String(f.creator).replace(/^@/, '')}`) : null),
      el('div', { class: 'ccard-actions' },
        el('a', { class: 'btn btn-sm', href: f.url, target: '_blank', title: 'Open the original' }, '↗'),
        f.clip_id ? el('button', { class: 'btn btn-primary btn-sm', onclick: () => go('clips') }, 'Short ✓')
                  : el('button', { class: 'btn btn-ai btn-sm', onclick: () => openRemix([f.id]) }, '✦ Remix'))));
}

function openFound(f) {
  openModal(f.title || 'Found clip', el('div', { class: 'col' },
    f.has_file ? el('video', { class: 'preview-video', src: `/api/found/${f.id}/file`, controls: true, autoplay: true, playsinline: true })
               : el('div', { class: 'small muted' }, 'Not downloaded yet.'),
    el('div', { class: 'kv' },
      el('div', {}, el('div', { class: 'tiny muted' }, 'Platform'), el('div', { class: 'bold small' }, f.platform)),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Views'), el('div', { class: 'bold small' }, fmtNum(f.views))),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Score'), el('div', { class: 'bold small' }, Math.round(f.score || 0))),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Creator'), el('div', { class: 'bold small' }, f.creator || '—')),
      el('div', {}, el('div', { class: 'tiny muted' }, 'Velocity'), el('div', { class: 'bold small' }, `${fmtNum((f.meta || {}).velocity || 0)}/h`))),
    ((f.meta || {}).news || []).length ? el('div', { class: 'tiny muted' }, `News at the time: ${(f.meta.news || []).slice(0, 3).join(' • ')}`) : null,
  ), { wide: true, footer: el('div', { class: 'row' },
    el('a', { class: 'btn', href: f.url, target: '_blank' }, 'Open original ↗'),
    el('div', { class: 'spacer' }),
    f.has_file ? null : el('button', { class: 'btn', onclick: async (e) => {
      e.currentTarget.disabled = true;
      try { await api(`found/${f.id}/download`, { method: 'POST', timeout: 600000 }); toast('Downloaded', 'good'); closeModal(); paintFound(); }
      catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
    } }, '⬇ Download'),
    el('button', { class: 'btn btn-ai', onclick: () => { closeModal(); openRemix([f.id]); } }, '✦ Remix into a short')) });
}

/* ── remix + long-form dialogs ──────────────────────────────────────────── */
function openRemix(ids) {
  const mode = el('select', { class: 'select' },
    [['auto', 'Voice: automatic (hook if it talks, story if it is silent)'], ['intro', 'Voice: a spoken hook at the start'],
     ['commentary', 'Voice: tell the story over the clip'], ['none', 'No voice-over']].map(([v, t]) => el('option', { value: v }, t)));
  const post = el('input', { type: 'checkbox' });
  const chosen = new Set(['youtube', 'tiktok', 'instagram', 'facebook']);
  const chips = el('div', { class: 'chips' }, PLATFORMS.map((p) => {
    const chip = el('button', { class: 'chip on' }, p.label);
    chip.addEventListener('click', () => { if (chosen.has(p.id)) chosen.delete(p.id); else chosen.add(p.id); chip.classList.toggle('on', chosen.has(p.id)); });
    return chip;
  }));
  openModal(`Remix ${ids.length} clip${ids.length === 1 ? '' : 's'} into shorts`, el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'Each remix gets researched titles and tags, the voice you pick, word-by-word captions (skipped when the clip already has captions), 9:16 framing and an on-screen credit to the creator.'),
    mode,
    el('label', { class: 'check' }, post, 'Queue the posts at each platform\'s best time'),
    chips,
  ), { footer: el('div', { class: 'row' }, el('div', { class: 'spacer' }),
    el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
    el('button', { class: 'btn btn-primary', onclick: async (e) => {
      e.currentTarget.disabled = true;
      try {
        const r = await api('found/remix', { method: 'POST', body: { found_ids: ids, voiceover: mode.value, post: post.checked, platforms: [...chosen] } });
        closeModal(); HUNT.picked.clear();
        toast(`Remixing ${ids.length} clip(s)…`, 'accent');
        watchJob(r.job_id).then((job) => { toast(`${(job.result || {}).remixed || 0} short(s) ready — see Clips`, 'good', 7000); if (STATE.route === 'hunt') paintFound(); })
          .catch((err) => toast(`Remix failed: ${err.message}`, 'critical', 9000));
        paintFound();
      } catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
    } }, 'Remix')) });
}

function openCompile(ids) {
  const theme = el('input', { class: 'input', placeholder: 'What is the video about? e.g. “streamers this week”' });
  const title = el('input', { class: 'input', placeholder: 'Optional working title' });
  const ch = el('select', { class: 'select' });
  fillChannelSelect(ch);
  openModal('Make a long-form video', el('div', { class: 'col' },
    el('div', { class: 'small muted' },
      `The agent plans a countdown from these ${ids.length} clips, writes and records the narration, renders every clip at 16:9 with captions and a credit, adds chapters, a thumbnail and a description with all credits. The video waits in Publish for your approval.`),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Theme'), theme),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Title idea'), title),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Channel'), ch),
  ), { footer: el('div', { class: 'row' }, el('div', { class: 'spacer' }),
    el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
    el('button', { class: 'btn btn-primary', onclick: async (e) => {
      e.currentTarget.disabled = true;
      try {
        const r = await api('compile', { method: 'POST', body: { found_ids: ids, theme: theme.value.trim(), title: title.value.trim(), channel_id: Number(ch.value) || null } });
        closeModal(); HUNT.picked.clear();
        toast('The long-form agent is working — it shows up in Publish when ready', 'accent', 7000);
        watchJob(r.job_id).then((job) => { toast(`Long-form ready: ${(job.result || {}).title || ''}`, 'good', 9000); })
          .catch((err) => toast(`Long-form failed: ${err.message}`, 'critical', 10000));
        paintFound();
      } catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
    } }, 'Start the agent')) });
}

/* ── hunt editor ────────────────────────────────────────────────────────── */
function chipSet(options, selected) {
  const set = new Set(selected);
  const node = el('div', { class: 'chips' }, options.map(([id, label]) => {
    const chip = el('button', { class: `chip ${set.has(id) ? 'on' : ''}`, type: 'button' }, label);
    chip.addEventListener('click', () => { if (set.has(id)) set.delete(id); else set.add(id); chip.classList.toggle('on', set.has(id)); });
    return chip;
  }));
  return { node, values: () => [...set] };
}

function openHuntEditor(h) {
  const meta = HUNT.meta || { themes: [], sources: [] };
  const s = (h && h.schedule) || { times: ['09:00'], days: [] };
  const f = (h && h.filters) || { window: 'today', max_age_hours: 72, limit: 30 };
  const a = (h && h.actions) || { download: 6, platforms: ['youtube', 'tiktok', 'instagram', 'facebook'] };
  const theme = el('input', { class: 'input', value: (h && h.theme) || '', placeholder: 'streamers, celebrities, football, crypto…' });
  const themeChips = el('div', { class: 'chips' }, (meta.themes || []).map((t) =>
    el('button', { class: 'chip', type: 'button', onclick: () => { theme.value = t; if (!name.value) name.value = t[0].toUpperCase() + t.slice(1); } }, t)));
  const name = el('input', { class: 'input', value: (h && h.name) || '' });
  const keywords = el('textarea', { class: 'textarea', rows: 3,
    placeholder: 'Names or phrases, one per line. Accounts to watch: twitch:kaicenat, kick:adinross, tiktok:@houseofhighlights' },
    ((h && h.keywords) || []).join('\n'));
  const srcLabels = { youtube: 'YouTube Shorts', twitch: 'Twitch clips', kick: 'Kick clips', tiktok: 'TikTok accounts', news: 'News context' };
  const sources = chipSet((meta.sources || []).map((x) => [x, srcLabels[x] || x]), (h && h.sources && h.sources.length) ? h.sources : ['youtube', 'twitch', 'kick', 'tiktok', 'news']);
  const times = el('input', { class: 'input', value: (s.times || []).join(', ') || '09:00', placeholder: '09:00, 18:00' });
  const days = chipSet(DAYS, s.days || []);
  const windowSel = el('select', { class: 'select' }, [['today', 'Uploaded today'], ['week', 'Uploaded this week']]
    .map(([v, t]) => el('option', { value: v, selected: (f.window || 'today') === v }, t)));
  const maxDur = el('input', { class: 'input', type: 'number', min: 10, max: 600, value: f.max_duration || 180 });
  const keep = el('input', { class: 'input', type: 'number', min: 5, max: 100, value: f.limit || 30 });
  const cc = el('input', { type: 'checkbox', checked: !!f.cc_only });
  const dl = el('input', { class: 'input', type: 'number', min: 0, max: 30, value: a.download ?? 6 });
  const remixOn = el('input', { type: 'checkbox', checked: !!a.remix });
  const voice = el('select', { class: 'select' }, [['auto', 'automatic'], ['intro', 'spoken hook'], ['commentary', 'story narration'], ['none', 'none']]
    .map(([v, t]) => el('option', { value: v, selected: (a.voiceover || 'auto') === v }, `Voice-over: ${t}`)));
  const postOn = el('input', { type: 'checkbox', checked: !!a.post });
  const plats = chipSet(PLATFORMS.map((p) => [p.id, p.label]), a.platforms || ['youtube', 'tiktok', 'instagram', 'facebook']);
  const longOn = el('input', { type: 'checkbox', checked: !!a.longform });
  const ch = el('select', { class: 'select' });
  fillChannelSelect(ch, { selected: h && h.channel_id });
  const enabled = el('input', { type: 'checkbox', checked: !h || h.enabled });

  const body = el('div', { class: 'col' },
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Theme'), theme, themeChips),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Name'), name)),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Names, phrases and accounts (optional)'), keywords,
      el('span', { class: 'hint' }, 'Each run also reads today\'s news for the theme and lets the AI add the names that matter today.')),
    el('div', { class: 'field' }, el('label', { class: 'label' }, 'Where to look'), sources.node,
      meta.twitch_key ? null : el('span', { class: 'hint' }, 'Tip: a free Twitch app key in Settings adds Twitch\'s category-wide top clips.')),
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Run at (this PC\'s time)'), times),
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'On days (none = every day)'), days.node)),
    el('div', { class: 'grid grid-2' },
      el('div', { class: 'field' }, el('label', { class: 'label' }, 'Freshness'), windowSel),
      el('div', { class: 'row' },
        el('div', { class: 'field', style: 'flex:1' }, el('label', { class: 'label' }, 'Max length (s)'), maxDur),
        el('div', { class: 'field', style: 'flex:1' }, el('label', { class: 'label' }, 'Keep top'), keep))),
    el('label', { class: 'check' }, cc, 'Creative Commons only (YouTube) — the safest to reuse'),
    el('div', { class: 'section-label', style: 'margin:6px 0 0' }, 'After each run'),
    el('div', { class: 'row' }, el('div', { class: 'field', style: 'max-width:160px' }, el('label', { class: 'label' }, 'Download top'), dl)),
    el('div', { class: 'row' }, el('label', { class: 'check' }, remixOn, 'Remix the downloads into shorts'), voice),
    el('div', { class: 'row' }, el('label', { class: 'check' }, postOn, 'Queue the posts at the best times on'), plats.node),
    el('div', { class: 'row' }, el('label', { class: 'check' }, longOn, 'Send the long-form agent (one compilation per run) to'), ch),
    el('label', { class: 'check' }, enabled, 'Schedule is on'));

  openModal(h ? `Edit “${h.name || h.theme}”` : 'New hunt', body, { wide: true, footer: el('div', { class: 'row' },
    h ? el('button', { class: 'btn btn-danger', onclick: async () => {
      if (!confirm('Delete this hunt? Found clips stay.')) return;
      await api(`hunts/${h.id}`, { method: 'DELETE' }).catch((e) => toast(e.message, 'critical'));
      closeModal(); if (HUNT.selected === h.id) HUNT.selected = null; paintHuntList(); paintFound();
    } }, 'Delete') : null,
    el('div', { class: 'spacer' }),
    el('button', { class: 'btn', onclick: closeModal }, 'Cancel'),
    el('button', { class: 'btn btn-primary', onclick: async (e) => {
      const t = theme.value.trim();
      if (!t) { toast('Give it a theme', 'warning'); return; }
      const payload = {
        theme: t, name: name.value.trim() || t,
        keywords: keywords.value.split(/\n|,/).map((x) => x.trim()).filter(Boolean),
        sources: sources.values(), enabled: enabled.checked, channel_id: Number(ch.value) || null,
        schedule: { times: times.value.split(/[,\s]+/).map((x) => x.trim()).filter(Boolean), days: days.values() },
        filters: { window: windowSel.value, max_duration: Number(maxDur.value) || 180, limit: Number(keep.value) || 30, cc_only: cc.checked },
        actions: { download: Number(dl.value) || 0, remix: remixOn.checked, voiceover: voice.value, post: postOn.checked,
                   platforms: plats.values(), longform: longOn.checked },
      };
      e.currentTarget.disabled = true;
      try {
        const saved = h ? await api(`hunts/${h.id}`, { method: 'PATCH', body: payload })
                        : await api('hunts', { method: 'POST', body: payload });
        closeModal(); HUNT.selected = saved.id; toast('Saved', 'good'); paintHuntList(); paintFound();
      } catch (err) { toast(err.message, 'critical'); e.currentTarget.disabled = false; }
    } }, 'Save')) });
}

function openQuickHunt() {
  const theme = el('input', { class: 'input', placeholder: 'e.g. celebrities, streamers, NBA, AI tools' });
  openModal('Quick hunt', el('div', { class: 'col' },
    el('div', { class: 'small muted' }, 'One run now, no schedule saved. The finds land in “Everything found”.'), theme),
  { footer: el('div', { class: 'row' }, el('div', { class: 'spacer' }),
    el('button', { class: 'btn btn-primary', onclick: async () => {
      if (!theme.value.trim()) return;
      const r = await api('hunts/quick', { method: 'POST', body: { theme: theme.value.trim() } }).catch((e) => { toast(e.message, 'critical'); return null; });
      if (!r) return;
      closeModal(); HUNT.selected = null; toast('Hunting…', 'accent');
      watchJob(r.job_id).then(() => { toast('Quick hunt finished', 'good'); if (STATE.route === 'hunt') paintFound(); })
        .catch((err) => toast(err.message, 'critical'));
    } }, 'Hunt now')) });
}
