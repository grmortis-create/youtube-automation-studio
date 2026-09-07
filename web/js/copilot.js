/* ============================================================
   copilot.js — the AI you can talk to, docked beside the work.

   It is not a help box. Every message can end in the studio actually doing
   something, so each tool it ran is printed under the reply. You see the work,
   not just the words.
   ============================================================ */
'use strict';

const CHAT = {
  id: localStorage.getItem('studio.chat') || 'default',
  busy: false,
};

const SUGGESTIONS = [
  'Give me 5 ideas for my best channel',
  'Write a script about a deep-sea mystery',
  'Make the hook of the newest video shorter',
  'Which videos are ready to publish?',
];

function dockInit() {
  $('#dock-toggle').addEventListener('click', dockToggle);
  $('#dock-close').addEventListener('click', () => dockToggle(false));
  $('#dock-clear').addEventListener('click', dockNew);
  $('#dock-send').addEventListener('click', dockSend);

  const box = $('#dock-text');
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); dockSend(); }
  });
  box.addEventListener('input', () => {
    box.style.height = 'auto';
    box.style.height = Math.min(160, box.scrollHeight) + 'px';
  });

  const sugg = clear($('#dock-suggest'));
  SUGGESTIONS.forEach((s) => sugg.append(el('button', {
    class: 'suggest',
    onclick: () => { $('#dock-text').value = s; dockSend(); },
  }, s)));

  if (localStorage.getItem('studio.dock') === 'open') dockToggle(true);
  dockHistory();
}

function dockToggle(force) {
  const app = $('#app');
  const open = force == null ? !app.classList.contains('dock-open') : force;
  app.classList.toggle('dock-open', open);
  localStorage.setItem('studio.dock', open ? 'open' : 'closed');
  if (open) setTimeout(() => $('#dock-text').focus(), 160);
}

async function dockHistory() {
  try {
    const { messages } = await api('copilot/history', { query: { chat_id: CHAT.id } });
    const body = clear($('#dock-body'));
    if (!messages.length) { dockWelcome(); return; }
    messages.forEach((m) => body.append(dockBubble(m.role, m.content, m.actions)));
    body.scrollTop = body.scrollHeight;
  } catch { dockWelcome(); }
}

function dockWelcome() {
  clear($('#dock-body')).append(el('div', { class: 'msg ai' },
    el('div', { class: 'msg-body' },
      'I can run the studio for you.\n\n'
      + 'Ask me to find ideas, write a script, rewrite a scene, redraw a picture or '
      + 'rebuild a thumbnail — I do it and tell you what changed.\n\n'
      + 'I never publish anything unless you say so in the same message.')));
}

function dockNew() {
  CHAT.id = Math.random().toString(36).slice(2, 12);
  localStorage.setItem('studio.chat', CHAT.id);
  dockWelcome();
  toast('Started a new conversation', 'accent', 2200);
}

function dockBubble(role, text, actions) {
  const node = el('div', { class: `msg ${role === 'user' ? 'user' : 'ai'}` },
    el('div', { class: 'msg-body' }, text || ''));
  if (actions && actions.length) {
    node.append(el('div', { class: 'msg-tools' }, actions.map((a) =>
      el('div', { class: `tool-line ${a.ok ? '' : 'failed'}` },
        el('span', {}, a.ok ? '✓' : '✕'),
        el('span', { class: 'truncate' }, dockToolLabel(a))))));
  }
  return node;
}

function dockToolLabel(a) {
  const r = a.result || {};
  if (!a.ok) return `${a.tool} — ${a.error || 'failed'}`;
  if (r.video_id && r.job_id) return `${a.tool} → video ${r.video_id}, job ${r.job_id}`;
  if (r.video_id) return `${a.tool} → video ${r.video_id}`;
  if (r.job_id) return `${a.tool} → job ${r.job_id}`;
  if (Array.isArray(r)) return `${a.tool} → ${r.length} result${r.length === 1 ? '' : 's'}`;
  return a.tool;
}

async function dockSend() {
  if (CHAT.busy) return;
  const box = $('#dock-text');
  const message = box.value.trim();
  if (!message) return;

  const body = $('#dock-body');
  if (body.querySelector('.msg-body')?.textContent.startsWith('I can run the studio')) clear(body);

  body.append(dockBubble('user', message));
  box.value = '';
  box.style.height = 'auto';

  const thinking = el('div', { class: 'msg ai' },
    el('div', { class: 'msg-body muted' }, '◐ thinking…'));
  const tools = el('div', { class: 'msg-tools' });
  thinking.append(tools);
  body.append(thinking);
  body.scrollTop = body.scrollHeight;

  CHAT.busy = true;
  $('#dock-send').disabled = true;
  try {
    const { job_id, chat_id } = await api('copilot/chat', {
      method: 'POST', body: { message, chat_id: CHAT.id },
    });
    CHAT.id = chat_id;
    localStorage.setItem('studio.chat', chat_id);

    const job = await watchJob(job_id, {
      onLog: (m) => {
        if (!m.message || !m.message.startsWith('🔧')) return;
        tools.append(el('div', { class: 'tool-line' },
          el('span', {}, '◐'), el('span', { class: 'truncate' }, m.message.slice(2))));
        body.scrollTop = body.scrollHeight;
      },
    });

    const out = job.result || {};
    thinking.replaceWith(dockBubble('assistant', out.say || 'Done.', out.actions));
    body.scrollTop = body.scrollHeight;

    /* If it touched the video on screen, or built a new one, refresh the view. */
    if ((out.actions || []).some((a) => a.ok)) {
      if (STATE.route === 'video') setTimeout(() => wbLoad(), 900);
      else setTimeout(() => renderRoute(), 900);
    }
  } catch (e) {
    thinking.replaceWith(dockBubble('assistant',
      `I could not finish that: ${e.message}`, []));
  } finally {
    CHAT.busy = false;
    $('#dock-send').disabled = false;
    box.focus();
  }
}
