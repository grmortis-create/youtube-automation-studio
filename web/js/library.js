/* ============================================================
   library.js — everything you have made, and the channels that make it.
   ============================================================ */
'use strict';

let LIB_TAB = 'videos';

ROUTES.library = async function renderLibrary() {
  await loadChannels();
  fillChannelSelect($('#lib-channel'), { allOption: true });

  const statusSel = $('#lib-status');
  if (!statusSel.dataset.bound) {
    statusSel.dataset.bound = '1';
    clear(statusSel).append(
      el('option', { value: '' }, 'Any status'),
      ...Object.entries(VIDEO_STATE).map(([k, s]) => el('option', { value: k }, s.label)));
    statusSel.addEventListener('change', paintLibrary);
    $('#lib-channel').addEventListener('change', paintLibrary);
    $$('[data-ltab]').forEach((t) => t.addEventListener('click', () => {
      LIB_TAB = t.dataset.ltab;
      $$('[data-ltab]').forEach((x) => x.classList.toggle('active', x === t));
      paintLibrary();
    }));
  }
  await paintLibrary();
};

async function paintLibrary() {
  const host = clear($('#lib-panel'));
  host.append(el('div', { class: 'grid grid-3' },
    el('div', { class: 'skeleton', style: 'height:210px' }),
    el('div', { class: 'skeleton', style: 'height:210px' }),
    el('div', { class: 'skeleton', style: 'height:210px' })));

  if (LIB_TAB === 'channels') { clear(host).append(await libChannels()); return; }

  const vids = await api('videos', {
    query: { channel_id: $('#lib-channel').value || null,
             status: $('#lib-status').value || null, limit: 300 },
  });
  clear(host);
  if (!vids.length) {
    host.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-icon' }, '▭'),
      el('div', { class: 'empty-title' }, 'Nothing here'),
      el('div', { class: 'small' }, 'Try a different filter, or make something new.'),
      el('button', { class: 'btn btn-primary', style: 'margin-top:12px', onclick: () => go('home') },
        'Make a video')));
    return;
  }
  host.append(el('div', { class: 'small muted', style: 'margin-bottom:12px' },
    `${vids.length} video${vids.length === 1 ? '' : 's'}`));
  host.append(el('div', { class: 'grid grid-3' }, vids.map(videoCard)));
}

async function libChannels() {
  const rows = await loadChannels(true);
  if (!rows.length) {
    return el('div', { class: 'empty' },
      el('div', { class: 'empty-icon' }, '▤'),
      el('div', { class: 'empty-title' }, 'No channels'),
      el('div', { class: 'small' }, 'A channel holds the niche, the voice and the look every video inherits.'));
  }
  return el('div', { class: 'grid grid-2' }, rows.map(channelCard));
}

function channelCard(c) {
  const st = c.stats || {};
  return el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', {},
        el('div', { class: 'card-title' }, c.name),
        el('div', { class: 'tiny muted' }, c.niche || '—')),
      el('div', { class: 'spacer' }),
      el('span', { class: `pill ${c.status === 'active' ? 'good' : ''}` },
        el('span', { class: 'dot' }), c.status || 'experimental')),
    el('div', { class: 'row', style: 'gap:20px;margin:4px 0 14px' },
      miniStat(fmtNum(st.videos || 0), 'videos'),
      miniStat(fmtNum(st.published || 0), 'published'),
      miniStat(fmtNum(st.total_views || 0), 'views'),
      miniStat(`${c.cadence_per_week || 0}/wk`, 'cadence')),
    c.concept ? el('div', { class: 'small muted', style: 'margin-bottom:14px' },
      c.concept.length > 200 ? c.concept.slice(0, 200) + '…' : c.concept) : null,
    el('div', { class: 'row' },
      el('button', {
        class: 'btn btn-sm',
        onclick: () => { $('#lib-channel').value = c.id; LIB_TAB = 'videos';
                         $$('[data-ltab]').forEach((x) => x.classList.toggle('active', x.dataset.ltab === 'videos'));
                         paintLibrary(); },
      }, 'Its videos'),
      el('button', {
        class: 'btn btn-ai btn-sm',
        onclick: async (e) => withAI(e.currentTarget, async () => {
          const { ideas } = await api('ai/ideas', { method: 'POST', body: { channel_id: c.id, n: 8 } });
          openModal(`Ideas for ${c.name}`, el('div', { class: 'col' },
            ...ideas.map((i) => el('div', { class: 'option' },
              el('div', { style: 'flex:1;min-width:0' },
                el('div', { class: 'option-main' }, i.title),
                i.why ? el('div', { class: 'option-why' }, i.why) : null),
              el('button', {
                class: 'btn btn-sm', style: 'flex:none',
                onclick: async () => {
                  closeModal();
                  const r = await api('videos', {
                    method: 'POST',
                    body: { channel_id: c.id, topic: i.title, fmt: 'long',
                            publish: false, stop_after: 'script' },
                  });
                  go('video', r.video_id);
                  watchJob(r.job_id).then(() => { if (STATE.route === 'video') wbLoad(); });
                },
              }, 'Write it →'))),
          ), { wide: true });
        }),
      }, '✦ Ideas'),
      el('button', {
        class: 'btn btn-sm',
        onclick: async () => {
          const r = await api('research', { method: 'POST', body: { channel_id: c.id, n: 10 } });
          toast(`Researching topics (job #${r.job_id})…`, 'accent');
        },
      }, 'Research topics'),
      el('div', { class: 'spacer' }),
      el('a', { class: 'btn btn-ghost btn-sm', href: `/classic#channels`, target: '_blank' }, 'Edit ↗')),
  );
}

const miniStat = (value, label) => el('div', {},
  el('div', { style: 'font-size:19px;font-weight:650;letter-spacing:-.02em' }, value),
  el('div', { class: 'tiny muted' }, label));
