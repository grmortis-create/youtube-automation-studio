/* ============================================================
   main.js — boot.
   ============================================================ */
'use strict';

async function boot() {
  $$('.nav-item').forEach((b) => b.addEventListener('click', () => go(b.dataset.route)));
  $$('[data-goto]').forEach((b) => b.addEventListener('click', () => go(b.dataset.goto)));

  $('#modal-back').addEventListener('click', (e) => {
    if (e.target.id === 'modal-back') closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
    /* Ctrl/Cmd-K opens the co-pilot from anywhere. */
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      dockToggle(true);
    }
  });

  window.addEventListener('hashchange', renderRoute);

  connectWs();
  dockInit();
  await Promise.all([loadChannels(), loadFeatures()]);
  refreshBrain();
  setInterval(refreshBrain, 300000);

  if (!location.hash) location.hash = 'home';
  await renderRoute();

  /* Review aid for screenshots: ?zoom=0.6 fits more of a page into a fixed
     capture, ?scroll=900 starts lower down. No effect without the parameters. */
  const qs = new URLSearchParams(location.search);
  if (qs.get('zoom')) document.body.style.zoom = qs.get('zoom');
  if (qs.get('scroll')) setTimeout(() => { $('#main').scrollTop = Number(qs.get('scroll')) || 0; }, 900);

  /* A finished job anywhere refreshes the current view, so the studio never
     shows a stale picture of itself. */
  onWs((msg) => {
    const job = msg.job || msg.data;
    if (!job || !job.status) return;
    if (job.status === 'succeeded' && STATE.route !== 'video') {
      clearTimeout(boot._t);
      boot._t = setTimeout(renderRoute, 1200);
    }
  });
}

document.addEventListener('DOMContentLoaded', boot);
