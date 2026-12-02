"""Render schedules to one self-contained HTML file (no external assets)."""
import html
from datetime import datetime, timezone

from .config import fmt_hhmm

PX_PER_MIN = 1.6


def _text_color(hex_color):
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return "#000"
    lin = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    L = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    return "#111" if L > 0.35 else "#fff"


def _e(s):
    return html.escape(str(s), quote=True)


def _hours(m):
    return f"{m / 60:g}"


def _grid(cfg, sched):
    top = lambda t: (t - cfg.day_start) * PX_PER_MIN
    H = (cfg.day_end - cfg.day_start) * PX_PER_MIN
    out = ['<div class="grid">']
    # time axis
    out.append(f'<div class="axis"><div class="colhead">&nbsp;</div><div class="colbody" style="height:{H:.1f}px">')
    t = cfg.day_start
    while t <= cfg.day_end:
        if t % 60 == 0 or t == cfg.day_start or t == cfg.day_end:
            out.append(f'<div class="tlabel major" style="top:{top(t):.1f}px">{fmt_hhmm(t).replace(":", "")}</div>')
        elif t % 30 == 0:
            out.append(f'<div class="tlabel minor" style="top:{top(t):.1f}px">{fmt_hhmm(t).replace(":", "")}</div>')
        t += cfg.resolution if cfg.resolution <= 30 else 30
    out.append('</div></div>')
    for d in range(cfg.days):
        out.append(f'<div class="day"><div class="colhead">{_e(cfg.day_labels[d])}</div>')
        out.append(f'<div class="colbody" style="height:{H:.1f}px">')
        t = cfg.day_start
        while t <= cfg.day_end:
            cls = "hline major" if t % 60 == 0 else "hline"
            out.append(f'<div class="{cls}" style="top:{top(t):.1f}px"></div>')
            t += cfg.resolution
        for b in sched.day_breaks[d]:
            out.append(
                f'<div class="brk {b.kind}" style="top:{top(b.start):.1f}px;height:{b.minutes * PX_PER_MIN:.1f}px" '
                f'title="{_e(b.name)} {fmt_hhmm(b.start)}-{fmt_hhmm(b.end)}">'
                f'<span>{_e(b.name)} {fmt_hhmm(b.start)}&ndash;{fmt_hhmm(b.end)}</span></div>')
        for p in [p for p in sched.pieces if p.day == d]:
            tp = cfg.topics[p.topic_id]
            ins = cfg.instructors.get(tp.instructor, {})
            color = ins.get("color", "#999")
            part = f" ({p.part}/{p.nparts})" if p.nparts > 1 else ""
            h = p.minutes * PX_PER_MIN
            tip = f"{tp.name}{part}\n{fmt_hhmm(p.start)}-{fmt_hhmm(p.end)} ({p.minutes} min of {tp.minutes})\n{ins.get('name', tp.instructor)}"
            size = "tiny" if h < 26 else ("small" if h < 52 else "")
            out.append(
                f'<div class="blk {size}" style="top:{top(p.start):.1f}px;height:{h:.1f}px;'
                f'background:{_e(color)};color:{_text_color(color)}" title="{_e(tip)}">'
                f'<div class="bname">{_e(tp.name)}{_e(part)}</div>'
                f'<div class="bmeta">{fmt_hhmm(p.start)}&ndash;{fmt_hhmm(p.end)} &middot; {_e(ins.get("name", tp.instructor))}</div>'
                f'</div>')
        out.append('</div></div>')
    out.append('</div>')
    return "".join(out)


def _section(cfg, sched, active):
    out = [f'<section class="mode{" active" if active else ""}" id="mode-{sched.mode}">']
    errs = [p for p in sched.problems if p[0] == "error"]
    status = "does not fit" if sched.overflow else ("has errors" if errs else "fits")
    out.append(
        f'<p class="summary"><b>{_e(sched.title)}</b>: {status}. '
        f'Badness <b>{sched.badness:g}</b>. Free time {_hours(sched.idle_minutes)} h.</p>')
    out.append(_grid(cfg, sched))
    if sched.overflow:
        out.append('<div class="overflow"><b>Not placed (no room left):</b><ul>')
        for tid, m in sched.overflow:
            out.append(f'<li>{_e(cfg.topics[tid].name)}: {m} min</li>')
        out.append('</ul></div>')
    if sched.problems:
        out.append('<h3>Checks</h3><ul class="problems">')
        for sev, text in sched.problems:
            out.append(f'<li class="{sev}"><b>{sev}</b>: {_e(text)}</li>')
        out.append('</ul>')
    out.append('<h3>Badness</h3>')
    if sched.items:
        out.append('<table class="bad"><tr><th>cost</th><th>why</th></tr>')
        for i in sched.items:
            out.append(f'<tr><td>{i.cost:g}</td><td>{_e(i.text)}</td></tr>')
        out.append(f'<tr class="tot"><td>{sched.badness:g}</td><td>total</td></tr></table>')
    else:
        out.append('<p>None.</p>')
    out.append('</section>')
    return "".join(out)


CSS = """
*{box-sizing:border-box}
body{font:14px/1.35 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;margin:24px;color:#222;background:#fff}
h1{font-size:22px;margin:0 0 4px} h3{font-size:15px;margin:18px 0 6px}
.sub{color:#666;margin:0 0 14px}
.toggle{display:inline-flex;border:1px solid #888;border-radius:6px;overflow:hidden;margin:0 0 12px}
.toggle button{font:inherit;border:0;padding:6px 14px;background:#f4f4f4;cursor:pointer;border-right:1px solid #ccc}
.toggle button:last-child{border-right:0}
.toggle button.on{background:#333;color:#fff}
.toggle button small{opacity:.75}
.legend{margin:0 0 12px} .legend span{display:inline-block;margin-right:14px}
.legend i{display:inline-block;width:14px;height:14px;border-radius:3px;vertical-align:-2px;margin-right:5px}
.mode{display:none} .mode.active{display:block}
.summary{margin:4px 0 10px}
.grid{display:flex;gap:10px;align-items:flex-start}
.axis{width:48px;flex:none}
.day{flex:1;min-width:220px;max-width:380px}
.colhead{height:24px;font-weight:600;text-align:center}
.colbody{position:relative;border:1px solid #bbb;background:#fff}
.axis .colbody{border:0;background:none}
.tlabel{position:absolute;right:4px;transform:translateY(-50%);font-size:12px;color:#444;font-variant-numeric:tabular-nums}
.tlabel.minor{font-size:10px;color:#999}
.hline{position:absolute;left:0;right:0;border-top:1px solid #eee}
.hline.major{border-top:1px solid #ccc}
.brk{position:absolute;left:0;right:0;background:repeating-linear-gradient(45deg,#ececec,#ececec 6px,#f8f8f8 6px,#f8f8f8 12px);
 color:#666;font-size:11px;display:flex;align-items:center;justify-content:center;border-top:1px solid #bbb;border-bottom:1px solid #bbb}
.brk.lunch{font-size:12px;font-weight:600}
.blk{position:absolute;left:3px;right:3px;border-radius:4px;border:1px solid rgba(0,0,0,.35);padding:3px 6px;overflow:hidden;
 box-shadow:inset 0 0 0 1px rgba(255,255,255,.25)}
.bname{font-weight:600} .bmeta{font-size:11px;opacity:.9}
.blk.small{padding:1px 6px} .blk.small .bmeta{display:inline;margin-left:6px} .blk.small .bname{display:inline}
.blk.tiny{padding:0 6px;font-size:11px;line-height:1.1} .blk.tiny .bmeta{display:none}
.overflow{margin-top:10px;padding:8px 12px;border:2px solid #c00;color:#900;background:#fff4f4;border-radius:6px}
.problems li.error{color:#b00} .problems li.warning{color:#a60} .problems li.info{color:#555}
table{border-collapse:collapse} td,th{border:1px solid #ccc;padding:3px 8px;text-align:left;vertical-align:top}
th{background:#f4f4f4} table.bad td:first-child{text-align:right;font-variant-numeric:tabular-nums}
tr.tot td{font-weight:600}
.topics td.n{text-align:right;font-variant-numeric:tabular-nums}
footer{margin-top:24px;color:#888;font-size:12px}
@media print{.toggle{display:none} body{margin:10mm}}
"""

JS = """
document.querySelectorAll('.toggle button').forEach(function(b){
 b.addEventListener('click',function(){
  document.querySelectorAll('.toggle button').forEach(function(x){x.classList.toggle('on',x===b)});
  document.querySelectorAll('.mode').forEach(function(s){s.classList.toggle('active',s.id==='mode-'+b.dataset.mode)});
  try{history.replaceState(null,'','#'+b.dataset.mode)}catch(e){}
 });
});
var h=location.hash.slice(1);var t=document.querySelector('.toggle button[data-mode="'+h+'"]');if(t)t.click();
"""


def render(cfg, schedules, source=""):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    total = sum(t.minutes for t in cfg.seq_topics)
    default = next((s for s in schedules if s.mode == "flexible"), schedules[0])
    parts = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width,initial-scale=1">'
             f'<title>{_e(cfg.title)}</title><style>{CSS}</style></head><body>']
    parts.append(f'<h1>{_e(cfg.title)}</h1>')
    parts.append(f'<p class="sub">{len(cfg.sequence)} topics, {_hours(total)} h of content; '
                 f'{cfg.days} days, {fmt_hhmm(cfg.day_start)}&ndash;{fmt_hhmm(cfg.day_end)}; '
                 f'grid step {cfg.resolution} min.</p>')
    parts.append('<div class="toggle">')
    for s in schedules:
        on = " on" if s is default else ""
        flag = " &#9888;" if s.overflow or any(p[0] == "error" for p in s.problems) else ""
        parts.append(f'<button class="{on.strip()}" data-mode="{s.mode}">{_e(s.title)} <small>({s.badness:g}){flag}</small></button>')
    parts.append('</div>')
    parts.append('<div class="legend">')
    for k, v in cfg.instructors.items():
        parts.append(f'<span><i style="background:{_e(v.get("color", "#999"))}"></i>{_e(v.get("name", k))}</span>')
    parts.append('<span><i style="background:#ececec;border:1px solid #bbb"></i>Break</span></div>')
    for s in schedules:
        parts.append(_section(cfg, s, s is default))
    parts.append('<h3>Sequence</h3><table class="topics"><tr><th>#</th><th>id</th><th>topic</th><th>hours</th><th>instructor</th><th>cumulative h</th></tr>')
    acc = 0
    for n, t in enumerate(cfg.seq_topics, 1):
        acc += t.minutes
        ins = cfg.instructors.get(t.instructor, {}).get("name", t.instructor)
        parts.append(f'<tr><td class="n">{n}</td><td>{_e(t.id)}</td><td>{_e(t.name)}</td><td class="n">{_hours(t.minutes)}</td>'
                     f'<td>{_e(ins)}</td><td class="n">{_hours(acc)}</td></tr>')
    parts.append('</table>')
    if cfg.warnings:
        parts.append('<h3>Config warnings</h3><ul>' + "".join(f'<li>{_e(w)}</li>' for w in cfg.warnings) + '</ul>')
    parts.append(f'<footer>Generated {stamp} by <code>python3 -m syllabus build</code>{" from " + _e(source) if source else ""}.</footer>')
    parts.append(f'<script>{JS}</script></body></html>')
    return "".join(parts)
