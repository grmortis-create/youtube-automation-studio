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
  await loadChannels();
  refreshBrain();
  setInterval(refreshBrain, 300000);

  if (!location.hash) location.hash = 'home';
  await renderRoute();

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
