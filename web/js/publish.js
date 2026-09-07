/* ============================================================
   publish.js — the last gate before anything goes public.
   ============================================================ */
'use strict';

ROUTES.publish = async function renderPublish() {
  await loadChannels();
  const host = clear($('#pub-panel'));
  host.append(el('div', { class: 'skeleton', style: 'height:160px' }));

  const [yt, vids] = await Promise.all([
    api('youtube/status').catch(() => ({ authorized: false })),
    api('videos', { query: { limit: 300 } }).catch(() => []),
  ]);

  const ready = vids.filter((v) => v.status === 'ready');
  const scheduled = vids.filter((v) => v.status === 'scheduled' || v.scheduled_at);
  const published = vids.filter((v) => v.status === 'published');

  clear(host).append(
    pubConnection(yt),
    el('div', { class: 'grid grid-4', style: 'margin-top:18px' },
      pubTile('Ready to publish', ready.length, 'rendered, waiting on you',
              ready.length ? 'warning' : null),
      pubTile('Scheduled', scheduled.length, 'queued for a future slot',
              scheduled.length ? 'accent' : null),
      pubTile('Published', published.length, 'live on YouTube',
              published.length ? 'good' : null),
      pubTile('Channels', STATE.channels.length, 'in the portfolio')),

    el('div', { class: 'section-label' }, 'Waiting for approval'),
    ready.length
      ? el('div', { class: 'grid grid-3' }, ready.map(pubCard))
      : el('div', { class: 'card' }, el('div', { class: 'empty', style: 'padding:34px' },
          el('div', { class: 'empty-icon' }, '○'),
          el('div', { class: 'small' }, 'No finished videos are waiting.'))),

    published.length ? el('div', { class: 'section-label' }, 'Live') : null,
    published.length ? el('div', { class: 'grid grid-3' }, published.slice(0, 12).map(videoCard)) : null,
  );
};

function pubTile(label, value, note, dot) {
  return el('div', { class: 'stat' },
    el('div', { class: 'stat-label' }, label),
    el('div', { class: 'stat-value' }, fmtNum(value)),
    el('div', { class: 'stat-note' },
      dot ? el('span', { class: `stat-dot ${dot}` }) : null, note));
}

function pubConnection(yt) {
  const ok = !!yt.authorized;
  return el('div', { class: 'card' },
    el('div', { class: 'row' },
      el('span', { class: `pill ${ok ? 'good' : 'warning'}` },
        el('span', { class: 'dot' }), ok ? '✓ YouTube connected' : '! YouTube not connected'),
      el('span', { class: 'small dim', style: 'flex:1' },
        ok ? (yt.channel ? `Uploading as ${yt.channel}` : 'Ready to upload')
           : (yt.reason || 'Uploads are switched off until you authorise a Google account.')),
      ok ? null : el('a', { class: 'btn btn-sm', href: '/classic#settings', target: '_blank' },
        'Connect ↗')));
}

function pubCard(v) {
  const thumb = thumbUrl(v);
  return el('div', { class: 'vcard' },
    el('div', { class: 'vcard-thumb', onclick: () => go('video', v.id) },
      thumb ? el('img', { src: thumb, loading: 'lazy', alt: '' }) : el('span', {}, '▭'),
      v.duration_sec ? el('span', { class: 'vcard-dur tabular' }, fmtDur(v.duration_sec)) : null),
    el('div', { class: 'vcard-body' },
      el('div', { class: 'vcard-title', onclick: () => go('video', v.id) },
        v.title || v.topic || `Video ${v.id}`),
      el('div', { class: 'vcard-meta' },
        el('span', { class: 'pill' }, v.privacy || 'private'),
        el('span', { class: 'truncate' }, channelName(v.channel_id))),
      el('div', { class: 'row', style: 'margin-top:8px' },
        el('button', { class: 'btn btn-sm', style: 'flex:1', onclick: () => go('video', v.id) },
          'Review'),
        el('button', {
          class: 'btn btn-primary btn-sm', style: 'flex:1',
          onclick: async (e) => {
            e.stopPropagation();
            if (!confirm(`Upload “${v.title || v.topic}” to YouTube as ${v.privacy || 'private'}?`)) return;
            try {
              const r = await api(`videos/${v.id}/upload`, {
                method: 'POST', body: { privacy: v.privacy || 'private', publish_short: false },
              });
              toast(`Uploading (job #${r.job_id})…`, 'accent');
              await watchJob(r.job_id);
              toast('Uploaded', 'good');
              renderRoute();
            } catch (err) { toast(`Upload failed: ${err.message}`, 'critical', 9000); }
          },
        }, '↑ Upload'))));
}
