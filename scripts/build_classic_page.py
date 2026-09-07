"""Regenerate web/classic.html from the element ids web/app.js expects.

The classic control panel's markup was lost. Its logic — `web/app.js`, 2700
lines covering Clip Studio, social publishing, analytics, insights and strategy
— survived intact, and that logic only needs a DOM with the right ids in the
right view sections. So the page is derived from the script rather than
guessed at: every id `app.js` looks up gets a container, in the view it belongs
to, and the panel works again.

Run:  python -m scripts.build_classic_page
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / "web" / "app.js"
OUT = ROOT / "web" / "classic.html"

# view id -> (icon, title, subtitle, nav group)
VIEWS = [
    ("dashboard", "📊", "Dashboard", "Production overview and live activity", "Overview"),
    ("channels", "📺", "Portfolio", "Channel concepts, health and decisions", "Overview"),
    ("create", "✨", "Create", "Produce one video or launch autopilot", "Produce"),
    ("videos", "🎞️", "Videos", "Everything produced so far", "Produce"),
    ("kids", "🧸", "Kids Studio", "Songs and mascots for kids channels", "Produce"),
    ("clips", "✂️", "Clip Studio", "Cut vertical clips from any source", "Produce"),
    ("research", "🔍", "Research", "Topic ideation and the idea bank", "Produce"),
    ("queue", "✅", "Approval Queue", "Review before anything is uploaded", "Publish"),
    ("calendar", "📅", "Calendar", "What goes out when", "Publish"),
    ("publish", "📣", "Social Publish", "Cross-post to other platforms", "Publish"),
    ("insights", "💡", "Insights", "What the analytics taught the studio", "Optimise"),
    ("analytics", "📈", "Analytics", "Channel and video performance", "Optimise"),
    ("social", "📊", "Social Analytics", "Cross-platform post metrics", "Optimise"),
    ("strategy", "🎯", "Strategy", "The viral playbook in force", "Optimise"),
    ("settings", "⚙️", "Settings", "Keys, providers and automation", "System"),
]

# Which view each id prefix belongs to. Order matters: first match wins.
PREFIX_VIEW = [
    ("dash-", "dashboard"), ("channels-", "channels"), ("ch-", "channels"),
    ("create-", "create"), ("autopilot-", "create"),
    ("videos-", "videos"), ("vid-", "videos"),
    ("kids-", "kids"),
    ("clips-", "clips"), ("clip-", "clips"),
    ("research-", "research"), ("topics-", "research"),
    ("queue-", "queue"),
    ("cal-", "calendar"),
    ("pub-", "publish"),
    ("insights-", "insights"),
    ("analytics-", "analytics"), ("an-", "analytics"),
    ("soc-", "social"),
    ("strategy", "strategy"),
    ("settings-", "settings"), ("keys-", "settings"), ("provider-", "settings"),
]

# Ids that live in the chrome, not in a view.
CHROME = {
    "app", "main", "nav", "sidebar", "topbar", "page-loader", "toast-container",
    "modal", "modal-body", "modal-close", "modal-overlay", "modal-title",
    "drawer", "drawer-body", "drawer-close", "drawer-overlay", "drawer-title",
    "notif-badge", "notif-clear", "notif-close", "notif-head", "notif-max",
    "notif-panel", "notif-pin", "notif-toggle", "activity-ticker",
    "ws-dot", "ws-label", "btn-refresh", "main-channel-pill", "main-channel-name",
    "kpi-channels", "kpi-jobs", "kpi-published", "kpi-videos",
    "modal-vid-chart", "drawer-an-chart",
}

# Ids that must be a specific element type for app.js to work with them.
FORMS = {"create-form", "autopilot-form", "kids-form", "settings-form", "keys-form"}
SELECTS = {
    "analytics-channel", "analytics-video", "insights-channel", "queue-channel",
    "research-channel", "settings-channel", "vid-filter-channel", "vid-filter-fmt",
    "vid-filter-status", "clip-source", "clip-aspect", "kids-render-mode",
    "queue-bulk-privacy", "create-channel", "autopilot-channel",
}
INPUTS = {
    "research-n": ("number", "10"), "clip-count": ("number", "3"),
    "vid-search": ("search", ""), "queue-select-all": ("checkbox", ""),
    "pub-autopublish": ("checkbox", ""), "clip-upload": ("file", ""),
}
BUTTONS = {
    "dash-review", "dash-clear-log", "ch-new", "ch-review", "analytics-pull",
    "analytics-learn", "insights-learn", "research-generate", "queue-refresh",
    "queue-bulk-approve", "clips-refresh", "clips-brandkit", "clip-autocut",
    "pub-refresh", "soc-sync", "vid-refresh",
}
CANVASES = {"an-subs-chart", "an-video-chart", "an-views-chart", "dash-chart"}


def wanted_ids() -> list[str]:
    src = APP_JS.read_text(encoding="utf-8")
    ids = set(re.findall(r"""\$\(\s*['"]#([A-Za-z0-9_-]+)['"]""", src))
    ids |= set(re.findall(r"""\$\$\(\s*['"]#([A-Za-z0-9_-]+)['"]""", src))
    ids |= CANVASES
    ids.discard("topics-")           # built from a template string
    ids |= {"topics-suggested", "topics-used", "topics-rejected"}
    return sorted(ids)


def view_for(vid: str) -> str | None:
    if vid in CHROME:
        return None
    for prefix, view in PREFIX_VIEW:
        if vid.startswith(prefix):
            return view
    return "dashboard"


def node_for(vid: str) -> str:
    label = vid.replace("-", " ")
    if vid in FORMS:
        return f'<form id="{vid}" class="flex-col" style="gap:12px;"></form>'
    if vid in SELECTS:
        return f'<select id="{vid}" class="form-control"></select>'
    if vid in INPUTS:
        kind, val = INPUTS[vid]
        v = f' value="{val}"' if val else ""
        return f'<input id="{vid}" class="form-control" type="{kind}"{v} />'
    if vid in BUTTONS:
        return f'<button id="{vid}" class="btn btn-secondary btn-sm">{label}</button>'
    if vid in CANVASES:
        return f'<div class="chart-container"><canvas id="{vid}"></canvas></div>'
    return f'<div id="{vid}" class="flex-col"></div>'


def build() -> str:
    ids = wanted_ids()
    by_view: dict[str, list[str]] = {v[0]: [] for v in VIEWS}
    for vid in ids:
        view = view_for(vid)
        if view and view in by_view:
            by_view[view].append(vid)

    # sidebar
    nav_html, group = [], None
    for vid, icon, title, _sub, grp in VIEWS:
        if grp != group:
            group = grp
            nav_html.append(f'        <div class="nav-section">{grp}</div>')
        nav_html.append(
            f'        <button class="nav-item" data-route="{vid}">'
            f'<span class="nav-icon">{icon}</span>'
            f'<span class="nav-label">{title}</span></button>')

    # views
    views_html = []
    for vid, icon, title, sub, _grp in VIEWS:
        controls = "\n".join(
            f"            {node_for(x)}" for x in sorted(by_view[vid]))
        views_html.append(f"""      <section class="view" data-view="{vid}">
        <div class="section-header">
          <div>
            <div class="section-title">{icon} {title}</div>
            <div class="section-sub">{sub}</div>
          </div>
        </div>
        <div class="card">
          <div class="flex-col" style="gap:14px;">
{controls}
          </div>
        </div>
      </section>""")

    chrome_extra = "\n".join(
        f'    {node_for(x)}' for x in sorted(CHROME)
        if x not in {"app", "main", "nav", "sidebar", "topbar", "page-loader",
                     "toast-container", "modal", "modal-body", "modal-close",
                     "modal-overlay", "modal-title", "drawer", "drawer-body",
                     "drawer-close", "drawer-overlay", "drawer-title", "ws-dot",
                     "ws-label", "btn-refresh", "main-channel-pill",
                     "main-channel-name", "kpi-channels", "kpi-jobs",
                     "kpi-published", "kpi-videos", "notif-panel", "notif-toggle",
                     "notif-badge", "activity-ticker"})

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Classic panel — YouTube Automation Studio</title>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;700&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="/static/styles.css" />
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
  <style>
    /* This page is generated from the ids web/app.js needs — see
       scripts/build_classic_page.py. It restores the specialist tools after the
       original markup was lost; the new workbench lives at "/". */
    .classic-banner {{
      background: #2a1f00; border: 1px solid #f59e0b55; color: #fbbf24;
      border-radius: 10px; padding: 10px 14px; margin-bottom: 18px; font-size: 13px;
    }}
    .classic-banner a {{ color: #fbbf24; text-decoration: underline; }}
    .chart-container {{ position: relative; height: 240px; }}
    .stat-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 12px; }}
    .stat-card {{ background: var(--bg-card); border-radius: 12px; padding: 14px; text-align: center; }}
    .clip-card, .post-card {{ background: var(--bg-card); border-radius: 12px; padding: 12px; }}
    .clips-grid, .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }}
  </style>
</head>
<body>
  <div id="page-loader" style="display:none"></div>

  <div id="app">
    <aside id="sidebar">
      <div class="sidebar-logo">
        <div class="logo-icon">🎬</div>
        <div>
          <div class="logo-text">Classic panel</div>
          <div class="logo-sub">specialist tools</div>
        </div>
      </div>
      <nav class="sidebar-nav" id="nav">
{chr(10).join(nav_html)}
      </nav>
      <div class="sidebar-footer">
        <div class="ws-status">
          <span class="ws-dot" id="ws-dot"></span>
          <span id="ws-label">connecting…</span>
        </div>
      </div>
    </aside>

    <header id="topbar">
      <div class="topbar-kpi"><span class="kpi-icon">📺</span><span class="kpi-value" id="kpi-channels">–</span><span class="kpi-label">Channels</span></div>
      <div class="topbar-kpi"><span class="kpi-icon">🎞️</span><span class="kpi-value" id="kpi-videos">–</span><span class="kpi-label">Videos</span></div>
      <div class="topbar-kpi"><span class="kpi-icon">🚀</span><span class="kpi-value" id="kpi-published">–</span><span class="kpi-label">Published</span></div>
      <div class="topbar-kpi"><span class="kpi-icon">⚙️</span><span class="kpi-value" id="kpi-jobs">–</span><span class="kpi-label">Running</span></div>
      <div class="topbar-right">
        <button class="main-channel-pill" id="main-channel-pill" hidden><span class="mc-dot"></span><span class="mc-label" id="main-channel-name">—</span></button>
        <div class="notif-widget" id="notif-widget">
          <button class="btn btn-secondary btn-sm" id="notif-toggle">🔔 Activity<span class="notif-badge" id="notif-badge" hidden>0</span></button>
          <div class="notif-panel" id="notif-panel" hidden>
            <div class="notif-head" id="notif-head">
              <span class="notif-title">📡 Live Activity</span>
              <div class="notif-actions">
                <button class="notif-btn" id="notif-pin">📌</button>
                <button class="notif-btn" id="notif-max">⤢</button>
                <button class="notif-btn" id="notif-clear">🧹</button>
                <button class="notif-btn" id="notif-close">✕</button>
              </div>
            </div>
            <div class="notif-body" id="activity-ticker"></div>
          </div>
        </div>
        <a class="btn btn-secondary btn-sm" href="/">← New studio</a>
        <button class="btn btn-secondary btn-sm" id="btn-refresh">↻</button>
      </div>
    </header>

    <main id="main">
      <div class="classic-banner">
        This is the <b>classic panel</b>, rebuilt from what <code>web/app.js</code> needs so the
        specialist tools keep working. The main studio — creating and editing videos —
        is at <a href="/">the new workbench</a>.
      </div>
{chr(10).join(views_html)}
    </main>
  </div>

  <!-- chrome the script expects -->
  <div id="toast-container"></div>
  <div id="modal-overlay" class="modal-overlay">
    <div class="modal">
      <div class="modal-header"><div id="modal-title"></div><button id="modal-close" class="btn btn-ghost btn-sm">✕</button></div>
      <div id="modal-body" class="modal-body"></div>
    </div>
  </div>
  <div id="drawer-overlay" class="drawer-overlay"></div>
  <aside id="drawer" class="drawer">
    <div class="drawer-header"><div id="drawer-title"></div><button id="drawer-close" class="btn btn-ghost btn-sm">✕</button></div>
    <div id="drawer-body" class="drawer-body"></div>
  </aside>
{chrome_extra}

  <script src="/static/app.js"></script>
</body>
</html>
"""


def main() -> int:
    OUT.write_text(build(), encoding="utf-8")
    ids = wanted_ids()
    print(f"wrote {OUT.relative_to(ROOT)} — {len(ids)} ids across {len(VIEWS)} views")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
