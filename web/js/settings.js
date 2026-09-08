/* ============================================================
   settings.js — which AIs run the studio.

   The old panel showed a green light whenever a key existed, which is how a
   decommissioned model hid for months. Here every backend is probed for real
   and says exactly why it is out when it is out.
   ============================================================ */
'use strict';

const KEY_FIELDS = [
  { name: 'groq',      label: 'Groq',      note: 'Fast and free-tier friendly. The studio\'s default writer.' },
  { name: 'gemini',    label: 'Google Gemini', note: 'Strong long-form writing.' },
  { name: 'openai',    label: 'OpenAI',    note: 'Optional.' },
  { name: 'anthropic', label: 'Anthropic', note: 'Optional.' },
  { name: 'pexels',    label: 'Pexels',    note: 'Real stock photos for b-roll.' },
  { name: 'pixabay',   label: 'Pixabay',   note: 'A second stock source.' },
];

/* Probing every backend for real means a live network round trip each, so the
   page is drawn in two passes: the parts that answer instantly first, the
   backend cards when they arrive. Blocking on the slow call made a working page
   look broken for six seconds. */
ROUTES.settings = async function renderSettings() {
  const host = clear($('#set-panel'));
  const cfg = await api('settings').catch(() => ({}));

  const backends = el('div', { class: 'grid grid-2' },
    ['The writer', 'The illustrator', 'The voice', 'Stock footage'].map(() =>
      el('div', { class: 'skeleton', style: 'height:150px' })));

  clear(host).append(
    el('div', { id: 'set-brain' }, el('div', { class: 'skeleton', style: 'height:74px' })),
    el('div', { class: 'section-label' }, 'Backends'),
    el('div', { class: 'row', style: 'margin:-6px 0 12px' },
      el('span', { class: 'small muted' }, 'Checking each backend for real…')),
    backends,
    el('div', { class: 'section-label' }, 'Motion'),
    el('div', { id: 'set-video' }, el('div', { class: 'skeleton', style: 'height:120px' })),
    el('div', { class: 'section-label' }, 'Keys'),
    setKeys(cfg),
    el('div', { class: 'section-label' }, 'Models'),
    setModels(cfg),
  );

  setVideoModels();

  const [providers] = await Promise.all([
    api('providers').catch(() => ({ providers: [] })),
    refreshBrain(),
  ]);
  if (STATE.route !== 'settings') return;      // the user moved on

  clear($('#set-brain')).append(setBrainCard());
  backends.previousSibling.remove();           // drop the "checking…" line
  clear(backends).append(
    setCapability('The writer', 'llm', providers.providers,
      'Writes scripts, titles, descriptions and drives the co-pilot.'),
    setCapability('The illustrator', 'image', providers.providers,
      'Draws a picture for every scene.'),
    setCapability('The voice', 'tts', providers.providers,
      'Narrates the script.'),
    setCapability('Stock footage', 'stock', providers.providers,
      'Finds real photos and clips when a scene wants one.'));
};

function setBrainCard() {
  const b = STATE.brain || {};
  const degraded = !!b.degraded;
  return el('div', { class: 'card' },
    el('div', { class: 'row' },
      el('span', { class: `pill ${degraded ? 'warning' : 'good'}` },
        el('span', { class: 'dot' }), degraded ? '! No AI connected' : '✓ AI connected'),
      el('div', { style: 'flex:1' },
        el('div', { class: 'bold' }, degraded
          ? 'Scripts fall back to the offline template writer'
          : `Answering in order: ${(b.chain || []).join(' → ')}`),
        el('div', { class: 'small muted' }, degraded
          ? 'Add a key below. Without a language model the studio still produces videos, but the writing is boilerplate.'
          : 'If the first backend fails mid-run, the next one takes over automatically.')),
      el('button', { class: 'btn btn-sm', onclick: () => renderRoute() }, '↻ Re-check')));
}

function setCapability(title, cap, providers, note) {
  const rows = (providers || []).filter((p) => p.capability === cap);
  return el('div', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', {},
        el('div', { class: 'card-title' }, title),
        el('div', { class: 'tiny muted' }, note))),
    el('div', { class: 'col', style: 'gap:7px' },
      rows.length ? rows.map(providerRow)
                  : el('div', { class: 'small muted' }, 'None registered.')));
}

function providerRow(p) {
  const ok = !!p.available;
  return el('div', { class: 'row', style: 'gap:9px;padding:6px 0' },
    el('span', { class: `pill ${ok ? 'good' : ''}`, style: ok ? '' : 'opacity:.7' },
      el('span', { class: 'dot' }), ok ? '✓ up' : '○ off'),
    el('span', { class: 'bold', style: 'min-width:96px' }, p.name),
    p.free ? el('span', { class: 'tiny muted' }, 'free') : null,
    el('span', { class: 'small muted truncate', style: 'flex:1', title: p.reason },
      p.reason || (ok ? 'ready' : '')));
}

function setKeys(cfg) {
  const have = cfg.keys || {};   /* {provider: 'set' | ''} */
  const inputs = {};
  const card = el('div', { class: 'card' },
    el('div', { class: 'small muted', style: 'margin-bottom:14px' },
      'Keys are stored in config/settings.yaml on this machine and are never sent anywhere but the provider they belong to. '
      + 'Leave a box blank to keep the key you already have.'),
    el('div', { class: 'grid grid-2' }, KEY_FIELDS.map((f) => {
      const set = !!have[f.name];
      const input = el('input', {
        class: 'input', type: 'password', autocomplete: 'off',
        placeholder: set ? '•••••••• (set)' : 'not set',
      });
      inputs[f.name] = input;
      return el('div', { class: 'field' },
        el('label', { class: 'label' },
          f.label, set ? el('span', { class: 'pill good', style: 'margin-left:8px' },
            el('span', { class: 'dot' }), '✓ set') : ''),
        input,
        el('span', { class: 'hint' }, f.note));
    })),
    el('div', { class: 'row', style: 'margin-top:16px' },
      el('button', {
        class: 'btn btn-primary',
        onclick: async (e) => {
          const pending = Object.entries(inputs)
            .filter(([, node]) => node.value.trim())
            .map(([provider, node]) => ({ provider, value: node.value.trim() }));
          if (!pending.length) { toast('Nothing to save', 'warning'); return; }
          e.currentTarget.disabled = true;
          try {
            /* The endpoint takes one provider per call. */
            for (const body of pending) {
              await api('settings/keys', { method: 'POST', body });
            }
            toast(`Saved ${pending.length} key${pending.length === 1 ? '' : 's'} — re-checking the backends`, 'good');
            Object.values(inputs).forEach((n) => { n.value = ''; });
            await renderRoute();
          } catch (err) { toast(err.message, 'critical'); }
          finally { e.currentTarget.disabled = false; }
        },
      }, 'Save keys')));
  return card;
}

function setModels(cfg) {
  const fields = [
    { key: 'groq_model', label: 'Groq model', hint: 'e.g. openai/gpt-oss-120b' },
    { key: 'gemini_model', label: 'Gemini model', hint: 'e.g. gemini-3.6-flash' },
    { key: 'ollama_model', label: 'Ollama model', hint: 'only used when Ollama is running locally' },
  ];
  const inputs = {};
  return el('div', { class: 'card' },
    el('div', { class: 'small muted', style: 'margin-bottom:14px' },
      'Providers retire model names without warning. If a backend above says a model is retired, its message names the replacement — paste it here.'),
    el('div', { class: 'grid grid-2' }, fields.map((f) => {
      const input = el('input', { class: 'input', value: cfg[f.key] || '' });
      inputs[f.key] = input;
      return el('div', { class: 'field' },
        el('label', { class: 'label' }, f.label), input,
        el('span', { class: 'hint' }, f.hint));
    })),
    el('div', { class: 'row', style: 'margin-top:16px' },
      el('button', {
        class: 'btn btn-primary',
        onclick: async (e) => {
          const values = {};
          for (const [k, node] of Object.entries(inputs)) {
            if (node.value.trim()) values[k] = node.value.trim();
          }
          if (!Object.keys(values).length) { toast('Nothing to save', 'warning'); return; }
          e.currentTarget.disabled = true;
          try {
            await api('settings', { method: 'POST', body: { values } });
            toast('Saved — re-checking the backends', 'good');
            await renderRoute();
          } catch (err) { toast(err.message, 'critical'); }
          finally { e.currentTarget.disabled = false; }
        },
      }, 'Save models')));
}

/* ── Motion: which model turns stills into moving footage ──────────────────
   The local model is shown apart from the hosted ones because it fails for
   different reasons: no key to be missing, but a ComfyUI that has to be running,
   weights that have to be on disk, and a GPU that has to hold them. */
async function setVideoModels() {
  const host = $('#set-video');
  if (!host) return;
  let data;
  try {
    data = await api('video-models');
  } catch (e) {
    clear(host).append(el('div', { class: 'card' },
      el('div', { class: 'small muted' }, `Could not read the video models: ${e.message}`)));
    return;
  }

  const h3 = (data.providers || []).find((p) => p.name === 'minimax_h3') || {};
  const hosted = (data.providers || []).filter((p) => !p.local);
  const first = (data.priority || [])[0];

  clear(host).append(
    el('div', { class: 'card' },
      el('div', { class: 'card-head' },
        el('div', {},
          el('div', { class: 'card-title' }, 'MiniMax H3 — on this machine'),
          el('div', { class: 'tiny muted' },
            'Open-weights video with native audio, rendered on your own GPU. No key, no cost per second.')),
        el('div', { class: 'spacer' }),
        el('span', { class: `pill ${h3.ready ? 'good' : h3.enabled ? 'warning' : ''}` },
          el('span', { class: 'dot' }),
          h3.ready ? '✓ ready' : h3.enabled ? '! not ready' : '○ off')),

      h3.reason ? el('div', { class: 'small muted', style: 'margin-bottom:12px' }, h3.reason) : null,

      el('div', { class: 'row', style: 'gap:18px;margin-bottom:14px' },
        h3Fact('ComfyUI', h3.url),
        h3Fact('Frame size', (h3.resolution || []).join(' × ') || '—'),
        h3Fact('Steps', h3.steps),
        h3Fact('Cost', 'free')),

      el('div', { class: 'row' },
        el('button', {
          class: h3.enabled ? 'btn' : 'btn btn-primary',
          onclick: async (e) => {
            e.currentTarget.disabled = true;
            try {
              await api('video-models/h3', { method: 'POST', body: { enabled: !h3.enabled } });
              toast(h3.enabled ? 'Local model switched off' : 'Local model switched on', 'good');
              await setVideoModels();
            } catch (err) { toast(err.message, 'critical'); }
          },
        }, h3.enabled ? 'Switch off' : 'Switch on'),
        el('button', {
          class: 'btn', disabled: !h3.enabled || first === 'minimax_h3',
          title: 'Use the local model before the paid ones',
          onclick: async (e) => {
            e.currentTarget.disabled = true;
            try {
              await api('video-models/h3', { method: 'POST', body: { enabled: true, prefer: true } });
              toast('The local model now runs first', 'good');
              await setVideoModels();
            } catch (err) { toast(err.message, 'critical'); }
          },
        }, first === 'minimax_h3' ? '✓ runs first' : 'Prefer it'),
        el('button', {
          class: 'btn btn-sm',
          onclick: async (e) => {
            const b = e.currentTarget; b.disabled = true; b.textContent = '◐ checking';
            try {
              const r = await api('video-models/h3/check');
              toast(r.ready ? 'Ready to generate' : r.reason, r.ready ? 'good' : 'warning', 8000);
              await setVideoModels();
            } catch (err) { toast(err.message, 'critical'); }
          },
        }, '↻ Re-check'),
        el('div', { class: 'spacer' }),
        el('span', { class: 'tiny muted' },
          `order: ${(data.priority || []).join(' → ')}`)),

      el('div', { class: 'small muted', style: 'margin-top:12px' },
        'Start it with: ',
        el('span', { class: 'mono tiny' }, 'E:\comfyui-h3\run-h3.bat'),
        ' — a clip takes minutes on an 8 GB card, so leave it off for everyday builds.')),

    el('div', { class: 'card', style: 'margin-top:14px' },
      el('div', { class: 'card-head' },
        el('div', {},
          el('div', { class: 'card-title' }, 'Hosted video models'),
          el('div', { class: 'tiny muted' }, 'Faster, but billed per second of footage.'))),
      el('div', { class: 'col', style: 'gap:7px' }, hosted.map(providerRow))),
  );
}

const h3Fact = (label, value) => el('div', {},
  el('div', { class: 'tiny muted' }, label),
  el('div', { class: 'bold small' }, String(value ?? '—')));
