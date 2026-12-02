"""Render schedules to one self-contained HTML file (no external assets)."""
import html
import json
from datetime import datetime, timezone

from .config import fmt_dur, fmt_hhmm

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


def who_label(cfg, keys):
    keys = list(keys)
    if len(keys) > 1 and set(keys) == set(cfg.teaching):
        return "Both" if len(keys) == 2 else "All"
    return " + ".join(cfg.instructors.get(k, {}).get("name", k) for k in keys)


# Preset palettes for the page's palette picker (a development aid). Hex values are
# the published sets, transcribed from memory, not checked against the sources:
# Okabe & Ito (2008) "Color Universal Design"; Tableau 10 (Tableau Software);
# ColorBrewer Set2, Dark2, Pastel1 (Brewer, colorbrewer2.org); Paul Tol "bright"
# (personal.sron.nl/~pault). Colour is never the only cue: each block also names
# its topic, instructors and times.
PRESETS = {
    "Okabe-Ito": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#56B4E9", "#CC79A7", "#F0E442", "#000000"],
    "Tableau 10": ["#4E79A7", "#F28E2B", "#E15759", "#76B7B2", "#59A14F", "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#BAB0AC"],
    "Set2": ["#66C2A5", "#FC8D62", "#8DA0CB", "#E78AC3", "#A6D854", "#FFD92F", "#E5C494", "#B3B3B3"],
    "Dark2": ["#1B9E77", "#D95F02", "#7570B3", "#E7298A", "#66A61E", "#E6AB02", "#A6761D", "#666666"],
    "Pastel1": ["#FBB4AE", "#B3CDE3", "#CCEBC5", "#DECBE4", "#FED9A6", "#FFFFCC", "#E5D8BD", "#FDDAEC"],
    "Tol bright": ["#4477AA", "#EE6677", "#228833", "#CCBB44", "#66CCEE", "#AA3377", "#BBBBBB"],
}
NSLOTS = 12  # CSS variables --c0..--c11 (palettes repeat when shorter)


def palette_vars(pal):
    """CSS custom properties --cN (fill) and --fN (text) for slots 0..NSLOTS-1."""
    out = []
    for i in range(NSLOTS):
        c = pal[i % len(pal)]
        out.append(f"--c{i}:{c};--f{i}:{_text_color(c)}")
    return ";".join(out)


def style_block(st):
    """The day.json 'style' entry, formatted for pasting."""
    pal = ", ".join(json.dumps(c) for c in st["palette"])
    return ('"style": {\n'
            f'  "saturation": {st["saturation"]:g},\n  "hue": {st["hue"]:g},\n'
            f'  "brightness": {st["brightness"]:g},\n  "palette": [{pal}]\n}}')


def block_fill(cfg, keys):
    """CSS background, text colour and class for a block taught by `keys`.

    Colours are palette slots (CSS variables, so the page's palette picker can
    change them): the i-th teaching instructor uses slot i, a topic taught by
    everyone teaching uses the next slot, any other group gets diagonal stripes
    of its members' slots with a white label behind the text."""
    keys = list(keys)
    order = list(cfg.teaching) or list(cfg.instructors)
    if len(keys) == 1:
        i = cfg.slot_of(keys[0]) % NSLOTS
        return f"var(--c{i})", f"var(--f{i})", "solo"
    if len(keys) > 1 and set(keys) == set(order):
        i = cfg.team_slot % NSLOTS
        return f"var(--c{i})", f"var(--f{i})", "team"
    stops, w = [], 14
    for n, k in enumerate(keys):
        stops.append(f"var(--c{cfg.slot_of(k) % NSLOTS}) {n * w}px {(n + 1) * w}px")
    return f"repeating-linear-gradient(135deg,{','.join(stops)})", "#111", "patgroup"


def _e(s):
    return html.escape(str(s), quote=True)


def _hours(m):
    return fmt_dur(m)


def _span(cfg, sched):
    """Grid range: the published day, widened to any early start or late end."""
    spans = sched.day_spans or []
    lo = min([cfg.day_start] + [a for a, _ in spans])
    hi = max([cfg.day_end] + [b for _, b in spans])
    return lo, hi


def _grid(cfg, sched):
    lo, hi = _span(cfg, sched)
    top = lambda t: (t - lo) * PX_PER_MIN
    H = (hi - lo) * PX_PER_MIN
    out = ['<div class="grid">']
    # time axis
    out.append(f'<div class="axis"><div class="colhead">&nbsp;</div><div class="colbody" style="height:{H:.1f}px">')
    t = lo
    while t <= hi:
        if t % 60 == 0 or t in (lo, hi, cfg.day_start, cfg.day_end):
            out.append(f'<div class="tlabel major" style="top:{top(t):.1f}px">{fmt_hhmm(t).replace(":", "")}</div>')
        elif t % 30 == 0:
            out.append(f'<div class="tlabel minor" style="top:{top(t):.1f}px">{fmt_hhmm(t).replace(":", "")}</div>')
        t += cfg.resolution if cfg.resolution <= 30 else 30
    out.append('</div></div>')
    for d in range(cfg.days):
        out.append(f'<div class="day"><div class="colhead">{_e(cfg.day_labels[d])}</div>')
        out.append(f'<div class="colbody" style="height:{H:.1f}px">')
        if lo < cfg.day_start:
            out.append(f'<div class="offhours" style="top:0;height:{top(cfg.day_start):.1f}px"></div>')
        if hi > cfg.day_end:
            out.append(f'<div class="offhours" style="top:{top(cfg.day_end):.1f}px;height:{(hi - cfg.day_end) * PX_PER_MIN:.1f}px"></div>')
        t = lo
        while t <= hi:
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
            fill, fg, cls = block_fill(cfg, tp.instructors)
            who = who_label(cfg, tp.instructors)
            part = f" ({p.part}/{p.nparts})" if p.nparts > 1 else ""
            h = p.minutes * PX_PER_MIN
            tip = f"{tp.name}{part}\n{fmt_hhmm(p.start)}-{fmt_hhmm(p.end)} ({fmt_dur(p.minutes)} of {fmt_dur(tp.minutes)})\n{who}"
            size = "tiny" if h < 26 else ("small" if h < 52 else "")
            out.append(
                f'<div class="blk {size} {cls}" style="top:{top(p.start):.1f}px;height:{h:.1f}px;'
                f'background:{fill};color:{fg}" title="{_e(tip)}">'
                f'<div class="bname">{_e(tp.name)}{_e(part)}</div>'
                f'<div class="bmeta">{fmt_hhmm(p.start)}&ndash;{fmt_hhmm(p.end)} &middot; {_e(who)}</div>'
                f'</div>')
        out.append('</div></div>')
    out.append('</div>')
    return "".join(out)


def _section(cfg, sched, active):
    out = [f'<section class="mode{" active" if active else ""}" id="mode-{sched.mode}">']
    errs = [p for p in sched.problems if p[0] == "error"]
    status = "does not fit" if sched.overflow else ("has errors" if errs else "fits")
    if cfg.development:
        out.append(
            f'<p class="summary"><b>{_e(sched.title)}</b>: {status}. Free time {_hours(sched.idle_minutes)}.</p>')
    out.append(_grid(cfg, sched))
    if sched.overflow:
        out.append('<div class="overflow"><b>Not placed (no room left):</b><ul>')
        for tid, m in sched.overflow:
            out.append(f'<li>{_e(cfg.topics[tid].name)}: {m} min</li>')
        out.append('</ul></div>')
    out.append('</section>')
    return "".join(out)


CSS = """
*{box-sizing:border-box}
body{font:14px/1.35 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif;margin:24px;color:#222;background:#fff}
h1{font-size:22px;margin:0 0 4px} h3{font-size:15px;margin:18px 0 6px}
.sub{color:#666;margin:0 0 14px}
.controls{display:flex;flex-wrap:wrap;gap:14px;align-items:center;margin:0 0 12px} .controls:empty{display:none}
.toggle{display:inline-flex;border:1px solid #888;border-radius:6px;overflow:hidden}
.sat{font-size:13px;color:#444}
#stylejson{flex-basis:100%;font-size:11px;color:#666;margin:0;white-space:pre-wrap} #copy{font:inherit;font-size:13px;padding:3px 10px}
.sat input{vertical-align:middle} .sat output{display:inline-block;width:3.2em;font-variant-numeric:tabular-nums}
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
.offhours{position:absolute;left:0;right:0;background:#f3f0ea;border-top:1px dashed #b9a98a;border-bottom:1px dashed #b9a98a}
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
.legend i.brkswatch{background:#ececec;border:1px solid #bbb}
.blk,.legend i{filter:saturate(var(--sat,1)) hue-rotate(var(--hue,0deg)) brightness(var(--bri,1))}
.legend i{position:relative}
.blk.patgroup .bname,.blk.patgroup .bmeta{display:inline-block;background:rgba(255,255,255,.88);color:#000;padding:0 3px;border-radius:2px}
@media print{.controls{display:none} body{margin:10mm}}
"""

DEV_JS = """
document.getElementById('sat').addEventListener('input',function(e){
 document.body.style.setProperty('--sat',(e.target.value/100).toString());
 document.getElementById('satv').textContent=(e.target.value/100).toFixed(2);
});
var CUR={sat:null,hue:null,bri:null,pal:null};
function styleText(){
 var sat=document.getElementById('sat').value/100,hue=+document.getElementById('hue').value,bri=document.getElementById('bri').value/100;
 var p=PALETTES[document.getElementById('pal').value];
 return '"style": {\\n  "saturation": '+(+sat.toFixed(2))+',\\n  "hue": '+hue+',\\n  "brightness": '+(+bri.toFixed(2))+',\\n  "palette": ['+p.map(function(c){return '"'+c+'"'}).join(', ')+']\\n}';
}
function refreshStyle(){document.getElementById('stylejson').textContent=styleText();}
['sat','hue','bri','pal'].forEach(function(id){document.getElementById(id).addEventListener('input',refreshStyle);document.getElementById(id).addEventListener('change',refreshStyle);});
document.getElementById('copy').addEventListener('click',function(){
 var t=styleText(),b=this;
 function done(){b.textContent='Copied';setTimeout(function(){b.textContent='Copy settings'},1500);}
 if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(t).then(done,fallback);}else{fallback();}
 function fallback(){var r=document.createRange();r.selectNodeContents(document.getElementById('stylejson'));var s=window.getSelection();s.removeAllRanges();s.addRange(r);try{document.execCommand('copy');done();}catch(e){b.textContent='Select and copy the text below';}}
});
function lum(h){h=h.replace('#','');var c=[0,2,4].map(function(i){var v=parseInt(h.substr(i,2),16)/255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)});return 0.2126*c[0]+0.7152*c[1]+0.0722*c[2];}
document.getElementById('pal').addEventListener('change',function(e){
 var p=PALETTES[e.target.value];
 for(var i=0;i<NSLOTS;i++){var c=p[i%p.length];document.body.style.setProperty('--c'+i,c);document.body.style.setProperty('--f'+i,lum(c)>0.35?'#111':'#fff');}
});
document.getElementById('bri').addEventListener('input',function(e){
 document.body.style.setProperty('--bri',(e.target.value/100).toString());
 document.getElementById('briv').textContent=(e.target.value/100).toFixed(2);
});
document.getElementById('hue').addEventListener('input',function(e){
 document.body.style.setProperty('--hue',e.target.value+'deg');
 document.getElementById('huev').textContent=e.target.value+'\u00b0';
});
"""

JS = """
document.querySelectorAll('#modes button').forEach(function(b){
 b.addEventListener('click',function(){
  document.querySelectorAll('#modes button').forEach(function(x){x.classList.toggle('on',x===b)});
  document.querySelectorAll('.mode').forEach(function(s){s.classList.toggle('active',s.id==='mode-'+b.dataset.mode)});
  try{history.replaceState(null,'','#'+b.dataset.mode)}catch(e){}
 });
});
var h=location.hash.slice(1);var t=document.querySelector('#modes button[data-mode="'+h+'"]');if(t)t.click();
"""


def render(cfg, schedules, source=""):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    total = sum(t.minutes for t in cfg.seq_topics)
    default = next((s for s in schedules if s.mode == "flexible"), schedules[0])
    parts = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width,initial-scale=1">'
             f'<title>{_e(cfg.title)}</title><style>{CSS}</style></head>'
             f'<body style="--sat:{float(cfg.style.get("saturation", 0.6)):g};--hue:{int(cfg.style.get("hue", 0))}deg;--bri:{float(cfg.style.get("brightness", 1.0)):g};{palette_vars(cfg.palette)}">']
    parts.append(f'<h1>{_e(cfg.title)}</h1>')
    if cfg.development:
        parts.append(f'<p class="sub">{len(cfg.sequence)} topics, {_hours(total)} of content; '
                     f'{cfg.days} days, {fmt_hhmm(cfg.day_start)}&ndash;{fmt_hhmm(cfg.day_end)}; '
                     f'grid step {cfg.resolution} min.</p>')
    if not cfg.development:
        schedules = [default]  # the finished page: one schedule, no mode picker
    parts.append('<div class="controls">')
    if cfg.development:
        parts.append('<div class="toggle" id="modes">')
        for s in schedules:
            on = " on" if s is default else ""
            flag = " &#9888;" if s.overflow or any(p[0] == "error" for p in s.problems) else ""
            parts.append(f'<button class="{on.strip()}" data-mode="{s.mode}">{_e(s.title)}{flag}</button>')
        parts.append('</div>')
    # Development controls (day.json "development": true): sliders, palette picker,
    # Copy settings, the style readout, the mode picker and the per-mode summary line.
    # Off: the page shows only the flexible schedule (the legend, and any overflow).
    sat = int(round(100 * float(cfg.style.get("saturation", 0.6))))
    hue = int(cfg.style.get("hue", 0))
    bri = int(round(100 * float(cfg.style.get("brightness", 1.0))))
    if cfg.development:
        # Saturation 0 gives black and white. Hue is a development aid: away from 0 the
        # palette is no longer the colour-blind-safe one.
        parts.append(f'<label class="sat">Saturation <input type="range" id="sat" min="0" max="100" value="{sat}">'
                     f'<output id="satv">{sat / 100:.2f}</output></label>')
        parts.append(f'<label class="sat">Hue <input type="range" id="hue" min="-180" max="180" value="{hue}">'
                     f'<output id="huev">{hue}&deg;</output></label>')
        parts.append(f'<label class="sat">Brightness <input type="range" id="bri" min="50" max="150" value="{bri}">'
                     f'<output id="briv">{bri / 100:.2f}</output></label>')
        opts = '<option value="day.json">day.json</option>' + "".join(
            f'<option value="{_e(n)}">{_e(n)}</option>' for n in PRESETS)
        parts.append(f'<label class="sat">Palette <select id="pal">{opts}</select></label>'
                     '<button id="copy" type="button" title="copies the style block for day.json">Copy settings</button>')
        style_now = {"saturation": sat / 100, "hue": hue, "brightness": bri / 100, "palette": cfg.palette}
        parts.append(f'<pre id="stylejson" title="paste over \'style\' in day.json">{_e(style_block(style_now))}</pre>')
        palettes = dict(PRESETS, **{"day.json": cfg.palette})
        parts.append(f'<script>var PALETTES={json.dumps(palettes)},NUSED={max(len(cfg.teaching) + 1, 2)},NSLOTS={NSLOTS};</script>')
    parts.append('</div>')
    parts.append('<div class="legend">')
    teaching = cfg.teaching  # only instructors who teach in this sequence, not the whole roster
    for k in teaching:
        v = cfg.instructors[k]
        fill, _, cls = block_fill(cfg, (k,))
        parts.append(f'<span><i class="{cls}" style="background:{fill}"></i>{_e(v.get("name", k))}</span>')
    if len(teaching) > 1:
        fill, _, cls = block_fill(cfg, tuple(teaching))
        parts.append(f'<span><i class="{cls}" style="background:{fill}"></i>{"Both" if len(teaching) == 2 else "All"}</span>')
    parts.append('<span><i class="brkswatch"></i>Break</span></div>')
    for s in schedules:
        parts.append(_section(cfg, s, s is default))
    parts.append(f'<footer>Generated {stamp} by <code>python3 -m syllabus build</code>{" from " + _e(source) if source else ""}.</footer>')
    parts.append(f'<script>{(DEV_JS if cfg.development else "") + JS}</script></body></html>')
    return "".join(parts)
