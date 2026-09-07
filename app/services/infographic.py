"""On-brand infographic stills, rendered from styled HTML via headless Chromium.

Crisp text and numbers (unlike AI image-gen), perfectly matched to the narration's
actual data — big stat cards ("1,000,000 tokens"), comparison bar graphs, and "vs"
title cards. Used as ~4-second cutaways intercut with the real source images.

Playwright is optional: every failure returns None so the caller can skip the
infographic and fall back to the real source visual.
"""
from __future__ import annotations

from pathlib import Path

_FONT = "'Segoe UI','Helvetica Neue',Arial,sans-serif"
_BASE = f"""
*{{margin:0;padding:0;box-sizing:border-box;font-family:{_FONT}}}
body{{width:1920px;height:1080px;overflow:hidden;color:#eaf1fb;
 background:radial-gradient(1200px 700px at 18% 8%, #1b2747 0%, #0a0e1a 62%);}}
.wrap{{position:relative;width:100%;height:100%;padding:96px 128px;display:flex;flex-direction:column;}}
.grid{{position:absolute;inset:0;background-image:
 linear-gradient(#ffffff0a 1px,transparent 1px),linear-gradient(90deg,#ffffff0a 1px,transparent 1px);
 background-size:64px 64px;mask-image:radial-gradient(circle at 50% 40%,#000 55%,transparent 100%);}}
.glow{{position:absolute;width:680px;height:680px;border-radius:50%;
 background:radial-gradient(circle,#3ba9ff33,transparent 70%);top:-160px;right:-120px;}}
.brand{{position:absolute;top:54px;right:80px;font-size:25px;letter-spacing:5px;color:#5d6e8c;font-weight:700;}}
.kicker{{font-size:36px;color:#49b6ff;font-weight:800;letter-spacing:3px;text-transform:uppercase;}}
"""


def _render(body_html: str, out_png: str, *, w: int = 1920, h: int = 1080) -> str | None:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    html = f"<!doctype html><html><head><meta charset='utf-8'><style>{_BASE}</style></head><body>{body_html}</body></html>"
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, args=["--no-sandbox", "--force-color-profile=srgb"])
            pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
            pg.set_content(html, wait_until="load")
            pg.wait_for_timeout(180)
            pg.screenshot(path=out_png, clip={"x": 0, "y": 0, "width": w, "height": h})
            b.close()
        return out_png if Path(out_png).exists() else None
    except Exception:
        return None


def stat_card(out_png: str, *, kicker: str, number: str, unit: str = "",
              note: str = "", accent: str = "#49b6ff", brand: str = "THE AI BRIEF") -> str | None:
    """One huge headline number (e.g. 1,000,000 / tokens of context)."""
    nsize = 300 if len(number) <= 7 else (230 if len(number) <= 11 else 170)
    body = f"""
    <div class="wrap"><div class="grid"></div><div class="glow"></div>
      <div class="brand">{brand}</div>
      <div class="kicker">{kicker}</div>
      <div style="flex:1;display:flex;flex-direction:column;justify-content:center">
        <div style="font-size:{nsize}px;font-weight:800;line-height:.95;
             background:linear-gradient(92deg,{accent},#bfe9ff);-webkit-background-clip:text;color:transparent">{number}</div>
        <div style="font-size:70px;color:#aebbd4;font-weight:600;margin-top:8px">{unit}</div>
        <div style="font-size:42px;color:#7e8cab;margin-top:46px;max-width:1400px;line-height:1.35">{note}</div>
      </div>
    </div>"""
    return _render(body, out_png)


def bar_compare(out_png: str, *, title: str, rows: list, unit: str = "",
                source: str = "", brand: str = "THE AI BRIEF") -> str | None:
    """Horizontal comparison bars. rows = [(label, value, color, highlight_bool), ...]."""
    mx = max((float(r[1]) for r in rows), default=1.0) or 1.0
    bars = ""
    for r in rows:
        label, val = r[0], float(r[1])
        color = r[2] if len(r) > 2 else "#49b6ff"
        hl = bool(r[3]) if len(r) > 3 else False
        pct = max(4.0, val / mx * 100.0)
        lab_c = "#ffffff" if hl else "#b4c0d8"
        glow = f"box-shadow:0 0 34px {color}99;" if hl else ""
        bars += f"""
        <div>
          <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:12px">
            <span style="font-size:46px;font-weight:{800 if hl else 600};color:{lab_c}">{label}</span>
            <span style="font-size:50px;font-weight:800;color:{color}">{r[1]}{unit}</span>
          </div>
          <div style="height:52px;background:#ffffff12;border-radius:12px;overflow:hidden">
            <div style="height:100%;width:{pct:.1f}%;border-radius:12px;{glow}
                 background:linear-gradient(90deg,{color},{color}bb)"></div>
          </div>
        </div>"""
    body = f"""
    <div class="wrap"><div class="grid"></div><div class="glow"></div>
      <div class="brand">{brand}</div>
      <div class="kicker">{title}</div>
      <div style="flex:1;display:flex;flex-direction:column;justify-content:center;gap:40px;margin-top:6px">{bars}</div>
      <div style="font-size:30px;color:#5d6e8c">{source}</div>
    </div>"""
    return _render(body, out_png)


def vs_card(out_png: str, *, left: str, right: str, subtitle: str = "",
            brand: str = "THE AI BRIEF") -> str | None:
    body = f"""
    <div class="wrap"><div class="grid"></div><div class="glow"></div>
      <div class="brand">{brand}</div>
      <div style="flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center">
        <div style="font-size:150px;font-weight:800;line-height:1.05">
          <span style="background:linear-gradient(92deg,#49b6ff,#bfe9ff);-webkit-background-clip:text;color:transparent">{left}</span>
          <span style="color:#5d6e8c;font-size:96px;margin:0 40px">vs</span>
          <span style="background:linear-gradient(92deg,#ff7a59,#ffd0a8);-webkit-background-clip:text;color:transparent">{right}</span>
        </div>
        <div style="font-size:48px;color:#9fb0cc;margin-top:40px">{subtitle}</div>
      </div>
    </div>"""
    return _render(body, out_png)


def compare_card(out_png: str, *, title: str, left: dict, right: dict,
                 brand: str = "THE AI BRIEF") -> str | None:
    """Side-by-side model comparison with pros/cons. left/right = {name, color,
    pros:[...], cons:[...]}."""
    def col(m: dict) -> str:
        c = m.get("color", "#49b6ff")
        pros = "".join(
            f"<li style='font-size:37px;color:#dbe5f5;margin-bottom:18px;display:flex;gap:18px;line-height:1.25'>"
            f"<span style='color:#6fd58a;font-weight:800'>&#10003;</span><span>{p}</span></li>"
            for p in m.get("pros", []))
        cons = "".join(
            f"<li style='font-size:37px;color:#c2cde0;margin-bottom:18px;display:flex;gap:18px;line-height:1.25'>"
            f"<span style='color:#ff7a7a;font-weight:800'>&#10007;</span><span>{c2}</span></li>"
            for c2 in m.get("cons", []))
        return f"""
        <div style="flex:1;background:#ffffff09;border:1px solid {c}55;border-radius:26px;padding:52px 58px;display:flex;flex-direction:column">
          <div style="font-size:62px;font-weight:800;color:{c};margin-bottom:34px">{m.get('name','')}</div>
          <div style="font-size:29px;letter-spacing:3px;color:#6fd58a;font-weight:800;margin-bottom:18px">PROS</div>
          <ul style="list-style:none;margin-bottom:14px">{pros}</ul>
          <div style="font-size:29px;letter-spacing:3px;color:#ff8a8a;font-weight:800;margin:18px 0 18px">CONS</div>
          <ul style="list-style:none">{cons}</ul>
        </div>"""
    body = f"""
    <div class="wrap"><div class="grid"></div><div class="glow"></div>
      <div class="brand">{brand}</div>
      <div class="kicker">{title}</div>
      <div style="flex:1;display:flex;gap:52px;margin-top:34px">{col(left)}{col(right)}</div>
    </div>"""
    return _render(body, out_png)


def scorecard(out_png: str, *, title: str, subtitle: str, left: dict, right: dict,
              rows: list, note: str = "", brand: str = "THE AI BRIEF") -> str | None:
    """Signature "who wins at what" battle card: model A on the left, model B on the
    right, diverging bars per category in the middle (the winner's side is brighter +
    glows). left/right = {name, color}; rows = [(category, left_score, right_score)]."""
    lc = left.get("color", "#49b6ff")
    rc = right.get("color", "#ff7a59")
    body_rows = ""
    for cat, ls, rs in rows:
        ls, rs = float(ls), float(rs)
        mx = max(ls, rs, 1.0)
        lpct, rpct = ls / mx * 100, rs / mx * 100
        lwin = ls >= rs
        lglow = f"box-shadow:0 0 26px {lc}aa;" if lwin else ""
        rglow = f"box-shadow:0 0 26px {rc}aa;" if not lwin else ""
        lop, rop = ("1", ".45") if lwin else (".45", "1")
        body_rows += f"""
        <div style="display:grid;grid-template-columns:96px 1fr 340px 1fr 96px;align-items:center;gap:16px">
          <div style="text-align:right;font-size:42px;font-weight:800;color:{lc};opacity:{lop}">{ls:.0f}</div>
          <div style="display:flex;justify-content:flex-end">
            <div style="height:36px;width:{lpct:.0f}%;background:linear-gradient(90deg,{lc}99,{lc});border-radius:9px 0 0 9px;{lglow}opacity:{lop}"></div></div>
          <div style="text-align:center;font-size:34px;font-weight:700;color:#d3deef;letter-spacing:1px">{cat}</div>
          <div style="display:flex;justify-content:flex-start">
            <div style="height:36px;width:{rpct:.0f}%;background:linear-gradient(90deg,{rc},{rc}99);border-radius:0 9px 9px 0;{rglow}opacity:{rop}"></div></div>
          <div style="text-align:left;font-size:42px;font-weight:800;color:{rc};opacity:{rop}">{rs:.0f}</div>
        </div>"""
    body = f"""
    <div class="wrap" style="padding:64px 104px"><div class="grid"></div><div class="glow"></div>
      <div class="brand">{brand}</div>
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
        <div style="font-size:76px;font-weight:800;color:{lc}">{left.get('name','')}</div>
        <div style="text-align:center">
          <div style="font-size:34px;color:#49b6ff;font-weight:800;letter-spacing:3px;text-transform:uppercase">{title}</div>
          <div style="font-size:27px;color:#7e8cab;margin-top:6px">{subtitle}</div></div>
        <div style="font-size:76px;font-weight:800;color:{rc}">{right.get('name','')}</div>
      </div>
      <div style="flex:1;display:flex;flex-direction:column;justify-content:center;gap:24px">{body_rows}</div>
      <div style="font-size:26px;color:#5d6e8c;text-align:center">{note}</div>
    </div>"""
    return _render(body, out_png)
