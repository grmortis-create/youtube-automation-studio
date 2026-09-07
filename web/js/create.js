/* ============================================================
   create.js — three ways in.

   "One video" is the deliberate build: choose how far it goes before it stops
   for you. "Idea board" is the blank-page cure. "Autopilot" is the old
   hands-off batch, kept because sometimes you do want volume.
   ============================================================ */
'use strict';

let CREATE_TAB = 'single';

ROUTES.create = async function renderCreate() {
  await loadChannels();
  if (!$('#create-tabs').dataset.bound) {
    $('#create-tabs').dataset.bound = '1';
    $$('#create-tabs .tab').forEach((t) => t.addEventListener('click', () => {
      CREATE_TAB = t.dataset.ctab;
      $$('#create-tabs .tab').forEach((x) => x.classList.toggle('active', x === t));
      paintCreate();
    }));
  }
  paintCreate();
};

function paintCreate() {
  const host = clear($('#create-panel'));
  if (CREATE_TAB === 'single') host.append(createSingle());
  else if (CREATE_TAB === 'ideas') host.append(createIdeas());
  else host.append(createAuto());
}

/* ── one video ────────────────────────────────────────────── */
const STOP_POINTS = [
  { value: 'script',    label: 'Stop after the script',   note: 'Fastest. Read the words before anything is spoken.' },
  { value: 'voice',     label: 'Stop after the voice',    note: 'Hear the narration before pictures are drawn.' },
  { value: 'assets',    label: 'Stop after the pictures', note: 'See every scene illustrated before the render.' },
  { value: '',          label: 'Build the whole thing',   note: 'No stops. Comes back finished.' },
];

function createSingle() {
  const channel = el('select', { class: 'select' });
  fillChannelSelect(channel);

  const topic = el('textarea', {
    class: 'textarea', rows: 3,
    placeholder: 'What is the video about? Leave it blank and the studio picks a topic from the channel research.',
  });
  const title = el('input', { class: 'input', placeholder: 'Leave blank to let the AI title it' });
  const fmt = el('select', { class: 'select' },
    el('option', { value: 'long' }, 'Long-form (16:9)'),
    el('option', { value: 'short' }, 'Short (9:16)'));
  const shorts = el('input', { type: 'checkbox' });

  const stopWrap = el('div', { class: 'col', style: 'gap:8px' });
  let stopAt = 'script';
  STOP_POINTS.forEach((p) => {
    const node = el('button', {
      class: 'option', dataset: { v: p.value },
      onclick: () => {
        stopAt = p.value;
        $$('.option', stopWrap).forEach((o) => o.style.borderColor =
          o.dataset.v === p.value ? 'var(--accent)' : '');
      },
    },
      el('div', {},
        el('div', { class: 'option-main' }, p.label),
        el('div', { class: 'option-why' }, p.note)));
    if (p.value === stopAt) node.style.borderColor = 'var(--accent)';
    stopWrap.append(node);
  });

  const go_ = el('button', { class: 'btn btn-primary btn-lg btn-block' }, 'Start building →');
  go_.addEventListener('click', async () => {
    const cid = Number(channel.value);
    if (!cid) { toast('Pick a channel', 'warning'); return; }
    go_.disabled = true; go_.textContent = 'Starting…';
    try {
      const r = await api('videos', {
        method: 'POST',
        body: {
          channel_id: cid, fmt: fmt.value, topic: topic.value.trim() || null,
          title: title.value.trim() || null, publish: false,
          make_short: shorts.checked, stop_after: stopAt || null,
        },
      });
      toast(stopAt ? `Building up to ${stopAt}…` : 'Building the whole video…', 'accent');
      go('video', r.video_id);
      watchJob(r.job_id)
        .then(() => { toast('Done — your turn', 'good', 6000);
                      if (STATE.route === 'video') wbLoad(); })
        .catch((e) => toast(`Build failed: ${e.message}`, 'critical', 9000));
    } catch (e) {
      toast(e.message, 'critical');
    } finally {
      go_.disabled = false; go_.textContent = 'Start building →';
    }
  });

  return el('div', { class: 'grid grid-2', style: 'align-items:start' },
    el('div', { class: 'card' },
      el('div', { class: 'card-head' }, el('div', { class: 'card-title' }, 'The video')),
      el('div', { class: 'col' },
        el('div', { class: 'field' }, el('label', { class: 'label' }, 'Channel'), channel),
        el('div', { class: 'field' }, el('label', { class: 'label' }, 'Topic'), topic),
        el('div', { class: 'field' }, el('label', { class: 'label' }, 'Title'), title),
        el('div', { class: 'row' },
          el('div', { class: 'field', style: 'flex:1' }, el('label', { class: 'label' }, 'Format'), fmt),
          el('label', { class: 'check', style: 'margin-top:20px' }, shorts, 'Also cut Shorts')),
      )),
    el('div', { class: 'card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-title' }, 'How far should it go?')),
      el('div', { class: 'small muted', style: 'margin-bottom:12px' },
        'The studio pauses where you say and hands the video back for review. You can always continue from the workbench.'),
      stopWrap,
      el('div', { style: 'margin-top:18px' }, go_)),
  );
}

/* ── idea board ───────────────────────────────────────────── */
function createIdeas() {
  const channel = el('select', { class: 'select', style: 'max-width:280px' });
  fillChannelSelect(channel);
  const brief = el('input', { class: 'input', placeholder: 'Optional steer — e.g. "darker, more unsolved cases"' });
  const list = el('div', { class: 'col', style: 'margin-top:18px' });

  const ask = el('button', { class: 'btn btn-ai' }, '✦ Ask for ideas');
  ask.addEventListener('click', () => withAI(ask, async () => {
    clear(list).append(el('div', { class: 'skeleton', style: 'height:64px' }),
                       el('div', { class: 'skeleton', style: 'height:64px' }),
                       el('div', { class: 'skeleton', style: 'height:64px' }));
    const { ideas } = await api('ai/ideas', {
      method: 'POST', body: { channel_id: Number(channel.value), n: 8, brief: brief.value },
    });
    clear(list).append(ideas.map((i) => ideaRow(i, Number(channel.value))));
  }));

  const load = el('button', { class: 'btn' }, 'Show banked ideas');
  load.addEventListener('click', async () => {
    const topics = await api('topics', { query: { channel_id: channel.value, limit: 30 } });
    clear(list);
    if (!topics.length) {
      list.append(el('div', { class: 'empty' },
        el('div', { class: 'empty-icon' }, '○'),
        el('div', { class: 'small' }, 'No researched topics for this channel yet.')));
      return;
    }
    topics.forEach((t) => list.append(ideaRow(
      { title: t.title || t.topic, why: t.angle || t.why || '', id: t.id }, Number(channel.value))));
  });

  return el('div', {},
    el('div', { class: 'card' },
      el('div', { class: 'card-head' }, el('div', { class: 'card-title' }, 'Find the next video')),
      el('div', { class: 'row' }, channel, el('div', { style: 'flex:1;min-width:220px' }, brief), ask, load),
      list));
}

function ideaRow(idea, channelId) {
  return el('div', { class: 'option' },
    el('div', { style: 'flex:1;min-width:0' },
      el('div', { class: 'option-main' }, idea.title),
      idea.why ? el('div', { class: 'option-why' }, idea.why) : null),
    el('button', {
      class: 'btn btn-sm', style: 'flex:none',
      onclick: async (e) => {
        e.stopPropagation();
        const r = await api('videos', {
          method: 'POST',
          body: { channel_id: channelId, topic: idea.title, fmt: 'long',
                  publish: false, stop_after: 'script' },
        });
        toast('Writing the script…', 'accent');
        go('video', r.video_id);
        watchJob(r.job_id).then(() => { if (STATE.route === 'video') wbLoad(); });
      },
    }, 'Write it →'));
}

/* ── autopilot ────────────────────────────────────────────── */
function createAuto() {
  const channel = el('select', { class: 'select' });
  fillChannelSelect(channel);
  const count = el('input', { class: 'input', type: 'number', value: 3, min: 1, max: 20 });
  const fmt = el('select', { class: 'select' },
    el('option', { value: 'long' }, 'Long-form'),
    el('option', { value: 'short' }, 'Shorts'));

  const launch = el('button', { class: 'btn btn-primary btn-lg btn-block' }, 'Launch autopilot');
  launch.addEventListener('click', async () => {
    const n = parseInt(count.value, 10) || 1;
    if (!confirm(`Build ${n} complete video${n === 1 ? '' : 's'} without stopping?\n\n`
      + 'They stay private and unpublished until you approve them.')) return;
    try {
      const r = await api('autopilot', {
        method: 'POST',
        body: { channel_id: Number(channel.value), count: n, fmt: fmt.value, publish: false },
      });
      toast(`Autopilot running — ${(r.job_ids || []).length} videos queued`, 'accent', 6000);
      go('home');
    } catch (e) { toast(e.message, 'critical'); }
  });

  return el('div', { class: 'grid grid-2', style: 'align-items:start' },
    el('div', { class: 'card' },
      el('div', { class: 'card-head' }, el('div', { class: 'card-title' }, 'Hands-off batch')),
      el('div', { class: 'small muted', style: 'margin-bottom:14px' },
        'Autopilot invents its own topics from the channel research and builds each video end to end. '
        + 'Use it for volume; use "One video" when the idea matters.'),
      el('div', { class: 'col' },
        el('div', { class: 'field' }, el('label', { class: 'label' }, 'Channel'), channel),
        el('div', { class: 'row' },
          el('div', { class: 'field', style: 'flex:1' }, el('label', { class: 'label' }, 'How many'), count),
          el('div', { class: 'field', style: 'flex:1' }, el('label', { class: 'label' }, 'Format'), fmt)),
        launch)),
    el('div', { class: 'card' },
      el('div', { class: 'card-head' }, el('div', { class: 'card-title' }, 'What it will not do')),
      el('div', { class: 'col small' },
        el('div', {}, '• It never publishes. Every video lands private and unapproved.'),
        el('div', {}, '• It never overwrites a video you are editing.'),
        el('div', {}, '• It stops on the first hard failure and says which stage broke.'),
        el('div', { class: 'muted', style: 'margin-top:8px' },
          'A long-form video takes roughly 3–8 minutes depending on the image backend.'))),
  );
}
