#!/usr/bin/env python3
"""Render the qualitative landscape as SVG, PNG and self-contained offline HTML.

Install tools/requirements-landscape.txt first. The JSON is the source of truth:
missing coordinates stay unplaced; label offsets never change coordinates.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import html
import json
import math
import os
from pathlib import Path
import tempfile
import textwrap


ROOT = Path(__file__).resolve().parents[1]
DISCLAIMER = (
    "Qualitative, ordinal positions — not a benchmark, quality score, "
    "or measurement of distance."
)


def load_data(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("schema_version") != 1:
        raise ValueError("landscape data must use schema_version 1")
    axes = data.get("axes", [])
    if len(axes) != 3 or {axis.get("key") for axis in axes} != {"x", "y", "z"}:
        raise ValueError("axes must contain x, y and z exactly once")
    data["axes"] = sorted(axes, key=lambda axis: "xyz".index(axis["key"]))
    for axis in data["axes"]:
        for key in ("title", "negative", "positive", "description"):
            if not isinstance(axis.get(key), str):
                raise ValueError(f"axis {axis['key']} requires text field {key}")
    sources = data.get("sources", {})
    ids = set()
    for item in data.get("items", []) + data.get("unplaced", []):
        ident = item.get("id")
        if not isinstance(ident, str) or not ident or ident in ids:
            raise ValueError("every item requires a unique, nonempty string id")
        ids.add(ident)
        if not isinstance(item.get("label"), str):
            raise ValueError(f"item {ident} requires a label")
        for source in item.get("source_ids", []):
            if source not in sources:
                raise ValueError(f"item {ident} references missing source {source}")
    for item in data.get("items", []):
        xyz = item.get("xyz")
        if not isinstance(xyz, list) or len(xyz) != 3:
            raise ValueError(f"item {item['id']} needs three coordinates, possibly null")
        for value in xyz:
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not -2 <= value <= 2
            ):
                raise ValueError(f"item {item['id']} has a coordinate outside [-2, 2]")
    return data


def rows_for(data: dict) -> tuple[list[dict], list[dict]]:
    placed, unplaced = [], []
    for item in data.get("items", []):
        row = dict(item)
        if all(value is not None for value in row["xyz"]):
            row["number"] = len(placed) + 1
            placed.append(row)
        else:
            missing = ", ".join(
                "xyz"[index].upper()
                for index, value in enumerate(row["xyz"])
                if value is None
            )
            row["reason"] = row.get("reason") or (
                f"No defensible position on {missing}. " + row.get("note", "")
            ).strip()
            unplaced.append(row)
    unplaced.extend(dict(item) for item in data.get("unplaced", []))
    return placed, unplaced


def full_label(item: dict) -> str:
    mode = item.get("mode", "")
    return item["label"] + (f" · {mode}" if mode else "")


def is_smoa(item: dict) -> bool:
    return "smoa" in (item["id"] + " " + item["label"]).lower()


def wrapped(text: str, width: int) -> str:
    return "\n".join(textwrap.wrap(text, width=width, break_long_words=False))


def render_static(data: dict, placed: list[dict], unplaced: list[dict], stem: Path) -> None:
    os.environ.setdefault(
        "MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "smoa-landscape-matplotlib")
    )
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.font_manager import FontProperties
    from matplotlib.transforms import Bbox
    from mpl_toolkits.mplot3d import proj3d

    matplotlib.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": 12,
        "svg.fonttype": "none",
        "svg.hashsalt": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(),
        "axes.labelcolor": "#25354a",
        "text.color": "#182739",
    })
    legend_lines = sum(1 + len(wrapped(full_label(row), 35).splitlines()) for row in placed)
    height = max(12.4, 4.0 + 0.225 * (legend_lines + 2))
    fig = plt.figure(figsize=(16, height), facecolor="#f6f8fc", dpi=140)
    fig.text(0.035, 0.963, data.get("title", "Agent systems: a qualitative landscape"),
             fontsize=25, fontweight="bold", va="top")
    fig.text(0.035, 0.919, DISCLAIMER, fontsize=12.5, color="#526176", va="top")
    fig.text(0.035, 0.889,
             f"Evidence observed {data.get('as_of', 'unspecified')}  ·  "
             f"SMoA {str(data.get('smoa_commit', 'unspecified'))[:12]}",
             fontsize=10.5, color="#64748b", va="top")
    ax = fig.add_axes((0.025, 0.285, 0.66, 0.575), projection="3d", facecolor="#f6f8fc")
    ax.view_init(elev=22, azim=-56)
    ax.set_proj_type("ortho")
    ax.set_box_aspect((1, 1, 0.92))
    for axis, spec in zip((ax.xaxis, ax.yaxis, ax.zaxis), data["axes"]):
        axis.set_ticks([-2, 0, 2])
        axis.set_ticklabels(["−2", "0", "+2"])
        axis.set_tick_params(labelsize=11, pad=5, colors="#526176")
        axis.set_pane_color((0.90, 0.93, 0.97, 0.35))
        axis._axinfo["grid"].update(color="#d3dce8", linewidth=0.65)
        axis.line.set_color("#a6b5c8")
    ax.set(xlim=(-2, 2), ylim=(-2, 2), zlim=(-2, 2))
    ax.set_xlabel(data["axes"][0]["title"], labelpad=14, fontsize=13, fontweight="bold")
    ax.set_ylabel(data["axes"][1]["title"], labelpad=14, fontsize=13, fontweight="bold")
    ax.set_zlabel(data["axes"][2]["title"], labelpad=14, fontsize=13, fontweight="bold")
    for coord in range(3):
        ends = [[0, 0], [0, 0], [0, 0]]
        ends[coord] = [-2, 2]
        ax.plot(*ends, color="#8d9eb7", linewidth=1.2, alpha=0.85)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    markers = {"circle": "o", "diamond": "D", "square": "s", "star": "*",
               "cross": "+", "x": "x", "triangle-up": "^"}
    for item in placed:
        groups[tuple(item["xyz"])].append(item)
        highlight = is_smoa(item)
        ax.scatter(*item["xyz"], s=220 if highlight else 83,
                   marker="*" if highlight else markers.get(item.get("symbol"), "o"),
                   color=item.get("color", "#2563eb"),
                   edgecolor="#182739" if highlight else "white",
                   linewidth=1.2, alpha=1, depthshade=False, zorder=5 if highlight else 3)
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    bounds = ax.get_window_extent(renderer).padded(-12)
    projected = []
    for xyz, members in groups.items():
        px, py, _ = proj3d.proj_transform(*xyz, ax.get_proj())
        display = ax.transData.transform((px, py))
        projected.append((px, py, display, members))
    labels = []
    origin_x, origin_y, _ = proj3d.proj_transform(0, 0, 0, ax.get_proj())
    origin_display = ax.transData.transform((origin_x, origin_y))
    for index, spec in enumerate(data["axes"]):
        for value, name in ((-2, spec["negative"]), (2, spec["positive"])):
            xyz = [0, 0, 0]
            xyz[index] = value
            px, py, _ = proj3d.proj_transform(*xyz, ax.get_proj())
            display = ax.transData.transform((px, py))
            vx, vy = display - origin_display
            length = math.hypot(vx, vy)
            dx, dy = 38 * vx / length, 38 * vy / length
            text = ("−2 · " if value < 0 else "+2 · ") + wrapped(name, 19)
            annotation = ax.annotate(text, xy=(px, py), xycoords="data", xytext=(dx, dy),
                                      textcoords="offset points", ha="center", va="center",
                                      fontsize=10.4, color="#526176", linespacing=1.2,
                                      bbox={"boxstyle": "round,pad=0.3", "fc": "#f6f8fc", "ec": "none", "alpha": 0.94},
                                      arrowprops={"arrowstyle": "-", "color": "#8d9eb7", "lw": 1},
                                      annotation_clip=False, zorder=8)
            labels.append(annotation.get_window_extent(renderer).padded(4))
    font = FontProperties(family="DejaVu Sans", size=11, weight="bold")
    px_per_point = fig.dpi / 72
    offsets = [(dx, dy) for radius in (16, 30, 47, 66)
               for dx, dy in ((radius, radius), (-radius, radius),
                              (radius, -radius), (-radius, -radius),
                              (radius, 0), (-radius, 0), (0, radius), (0, -radius))]
    # Labels, not measurements, are displaced; exact coincidences share one label.
    for px, py, display, members in projected:
        label = " · ".join(str(member["number"]) for member in members)
        tw, th, _ = renderer.get_text_width_height_descent(label, font, ismath=False)
        candidates = []
        for dx, dy in offsets:
            cx, cy = display[0] + dx * px_per_point, display[1] + dy * px_per_point
            box = Bbox.from_bounds(cx - tw / 2 - 7, cy - th / 2 - 6, tw + 14, th + 12)
            intersections = sum(box.overlaps(other) for other in labels)
            marker_hits = sum(box.padded(4).contains(*point[2]) for point in projected)
            outside = not (bounds.contains(box.x0, box.y0) and bounds.contains(box.x1, box.y1))
            score = 10000 * outside + 5000 * intersections + 1000 * marker_hits + math.hypot(dx, dy)
            candidates.append((score, dx, dy, box))
        _, dx, dy, box = min(candidates, key=lambda value: value[0])
        labels.append(box)
        ax.annotate(label, xy=(px, py), xycoords="data", xytext=(dx, dy),
                    textcoords="offset points", ha="center", va="center", fontsize=11,
                    fontweight="bold", color="#182739",
                    bbox={"boxstyle": "round,pad=0.27", "fc": "white", "ec": "#ccd6e3", "lw": 0.8},
                    arrowprops={"arrowstyle": "-", "color": "#7b8ca3", "lw": 0.9},
                    annotation_clip=False, zorder=10)
    sidebar = fig.add_axes((0.735, 0.285, 0.245, 0.575))
    sidebar.set_axis_off()
    y = 1.0
    step = 0.225 / (height * 0.575)
    sidebar.text(0, y, "READ THE POINTS", fontsize=11, fontweight="bold", color="#64748b", va="top")
    y -= 1.65 * step
    for item in placed:
        name = wrapped(full_label(item), 35)
        sidebar.text(0, y, str(item["number"]), va="top", ha="center", fontsize=11,
                     fontweight="bold", color="white",
                     bbox={"boxstyle": "round,pad=0.3", "fc": item.get("color", "#2563eb"), "ec": "none"})
        sidebar.text(0.10, y, name, va="top", fontsize=11.2,
                     fontweight="bold" if is_smoa(item) else "normal", linespacing=1.35)
        y -= (len(name.splitlines()) + 1.0) * step
    if unplaced:
        fig.text(0.04, 0.243, "OUTSIDE THE 3D MAP · N/A", fontsize=11,
                 fontweight="bold", color="#64748b", va="top")
        columns = 3
        row_count = math.ceil(len(unplaced) / columns)
        cell_height = 0.165 / max(row_count, 1)
        for index, item in enumerate(unplaced):
            x = 0.04 + (index % columns) * 0.32
            y = 0.213 - (index // columns) * cell_height
            label = wrapped(item["label"], 42)
            reason = item.get("reason", "Not positioned on all three axes.")
            # Full reasoning remains in the HTML; the static card is a synopsis.
            reason = reason.split(". ", 1)[0].rstrip(".") + "."
            fig.text(x, y, label, fontsize=10.4, fontweight="bold", va="top")
            fig.text(x, y - 0.019 * len(label.splitlines()), wrapped(reason, 58),
                     fontsize=9.4, color="#526176", va="top", linespacing=1.3)
    fig.text(0.04, 0.039,
             "Shared numbers = identical coordinates; leaders move labels only. N/A ≠ 0.\n"
             "Open landscape.html for rotation, the complete table, explanations and sources. Positions do not establish uniqueness.",
             fontsize=10.2, color="#526176", linespacing=1.4, va="top")
    fig.savefig(stem.with_suffix(".svg"), facecolor=fig.get_facecolor(), metadata={"Date": None})
    fig.savefig(stem.with_suffix(".png"), dpi=160, facecolor=fig.get_facecolor())
    plt.close(fig)


def safe_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


HTML_STYLE = """
:root{font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:#182739;background:#f6f8fc;color-scheme:light}
*{box-sizing:border-box}body{margin:0}main{max-width:1540px;margin:auto;padding:28px}h1{font-size:clamp(1.7rem,3vw,2.5rem);line-height:1.13;margin:0 0 14px}h2{font-size:1.18rem;margin:0 0 16px}h3{font-size:1rem;margin:20px 0 7px}p{line-height:1.55}.muted{color:#526176}.eyebrow{font-size:.77rem;letter-spacing:.09em;font-weight:750;text-transform:uppercase;color:#64748b}.notice{border-left:4px solid #6d64d8;padding:12px 16px;background:#efedfb;border-radius:4px;line-height:1.5}.toolbar{display:flex;flex-wrap:wrap;gap:12px;align-items:end;margin:22px 0 14px}.control{display:flex;flex-direction:column;gap:5px}.control label{font-size:.82rem;font-weight:650}button,select{font:inherit;border:1px solid #c1ccda;border-radius:7px;background:white;color:#182739;padding:9px 12px;min-height:42px}button{cursor:pointer}button:hover,select:hover{border-color:#6d64d8}button:focus-visible,select:focus-visible,a:focus-visible,summary:focus-visible{outline:3px solid #5b52cb;outline-offset:3px}.views{display:flex;gap:6px;flex-wrap:wrap}.views button[aria-pressed=true]{background:#26364c;color:white;border-color:#26364c}.layout{display:grid;grid-template-columns:minmax(0,2.1fr) minmax(290px,1fr);gap:18px}.panel{background:white;border:1px solid #dce3ed;border-radius:12px;padding:20px}.plot-panel{padding:0;overflow:hidden}#plot{width:100%;height:650px}.plot-help{padding:0 20px 12px;font-size:.84rem;color:#526176}.detail{max-height:748px;overflow:auto}#item-select{width:100%}.badge{display:inline-block;background:#eef2f8;padding:4px 8px;font-size:.8rem;border-radius:5px;margin:6px 6px 0 0}.axis-list{display:grid;grid-template-columns:repeat(3,1fr);gap:18px;margin:18px 0}.axis-list p{font-size:.91rem;margin:7px 0}.poles{font-weight:650}.table-panel{margin-top:22px;overflow:auto}table{width:100%;border-collapse:collapse;font-size:.91rem;text-align:left}th,td{padding:13px 10px;border-bottom:1px solid #e3e8f0;vertical-align:top}th{background:#f6f8fc}td button{border:0;background:transparent;padding:0;min-height:32px;text-align:left;color:#4438b3;text-decoration:underline}td.coords{white-space:nowrap;font-variant-numeric:tabular-nums}a{color:#4438b3}details{margin-top:16px}summary{cursor:pointer;padding:7px 0;font-weight:650}li{margin:6px 0;line-height:1.45}footer{margin-top:22px;font-size:.85rem;color:#526176}.visually-hidden{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}@media(max-width:980px){main{padding:18px}.layout{grid-template-columns:1fr}.detail{max-height:none}.axis-list{grid-template-columns:1fr}#plot{height:570px}}@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important}}
"""


HTML_APP = r"""
const rows=[...DATA.placed,...DATA.unplaced];
const rowById=new Map(rows.map(row=>[row.id,row]));
const node=(tag,text,className)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(className)e.className=className;return e};
function sourceURL(value){if(typeof value!=='string')return null;const raw=value.trim();if(!raw||/[\u0000-\u001f\u007f\\]/.test(raw))return null;const relative=!/^[a-z][a-z\d+.-]*:/i.test(raw)&&!raw.startsWith('/');try{const url=new URL(raw,location.href);if(relative&&['file:','http:','https:'].includes(url.protocol))return url;if(/^https?:\/\//i.test(raw)&&['http:','https:'].includes(url.protocol))return url}catch{}return null}
const sourceList=(ids)=>{const ul=node('ul');for(const id of ids||[]){const s=DATA.sources[id];if(!s)continue;const li=node('li');const u=sourceURL(s.url);if(u){const a=node('a',s.title||id);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';li.append(a)}else li.textContent=s.title||id;if(s.accessed)li.append(node('span',` · observed ${s.accessed}`,'muted'));ul.append(li)}return ul};
const coordText=row=>row.xyz?row.xyz.map(v=>v===null?'N/A':String(v)).join(' / '):'N/A';
const select=document.getElementById('item-select');
for(const row of rows){const o=node('option',(row.number?`${row.number}. `:'N/A · ')+row.label+(row.mode?` · ${row.mode}`:''));o.value=row.id;select.append(o)}
function showItem(id){const row=rowById.get(id);if(!row)return;select.value=id;const out=document.getElementById('details');out.replaceChildren();out.append(node('h3',row.label));for(const value of [row.kind,row.mode])if(value)out.append(node('span',value,'badge'));out.append(node('p',row.number?`Position X / Y / Z: ${coordText(row)}`:`Outside the 3D map: ${row.reason||'one or more axes do not apply.'}`,'muted'));if(!row.number&&row.xyz)out.append(node('p',`Known coordinates X / Y / Z: ${coordText(row)}. Missing values are never replaced with zero.`,'muted'));for(const axis of DATA.axes){const rationale=row.rationale&&row.rationale[axis.key];if(rationale){out.append(node('h3',axis.title));out.append(node('p',rationale))}}if(row.note)out.append(node('p',row.note));out.append(node('h3','Evidence'));out.append(sourceList(row.source_ids));}
select.addEventListener('change',()=>showItem(select.value));
const table=document.getElementById('rows');
for(const row of rows){const tr=node('tr');tr.dataset.mode=row.mode||'';const name=node('td');const b=node('button',(row.number?`${row.number}. `:'')+row.label);b.type='button';b.addEventListener('click',()=>{showItem(row.id);select.focus();document.getElementById('selection').scrollIntoView({block:'nearest'})});name.append(b);tr.append(name,node('td',row.mode||'—'),node('td',row.kind||'—'),node('td',coordText(row),'coords'),node('td',row.number?(row.note||'Placed on all three axes.'):(row.reason||'Not placed.')));const evidence=node('td');evidence.append(sourceList(row.source_ids));tr.append(evidence);table.append(tr)}
const axesBox=document.getElementById('axes');
for(const axis of DATA.axes){const card=node('section',undefined,'panel');card.append(node('h2',axis.title));card.append(node('p',`−2 ${axis.negative} ↔ +2 ${axis.positive}`,'poles'));card.append(node('p',axis.description));const entries=Object.entries(axis.levels||{}).sort((a,b)=>Number(a[0])-Number(b[0]));if(entries.length){const d=node('details');d.append(node('summary','Read the ordinal levels'));const ul=node('ul');for(const [level,text] of entries)ul.append(node('li',`${Number(level)>0?'+':''}${level}: ${text}`));d.append(ul);card.append(d)}axesBox.append(card)}
document.getElementById('all-sources').append(sourceList(Object.keys(DATA.sources)));
const filter=document.getElementById('mode-filter');
for(const mode of [...new Set(rows.map(row=>row.mode).filter(Boolean))].sort()){const opt=node('option',mode);opt.value=mode;filter.append(opt)}
const cameras={reset:{eye:{x:1.65,y:1.8,z:1.2},up:{x:0,y:0,z:1}},xy:{eye:{x:0,y:0,z:2.6},up:{x:0,y:1,z:0}},xz:{eye:{x:0,y:-2.6,z:0},up:{x:0,y:0,z:1}},yz:{eye:{x:2.6,y:0,z:0},up:{x:0,y:0,z:1}}};
for(const cam of Object.values(cameras))cam.projection={type:'orthographic'};
// Plotly may mutate camera objects; never hand it the stored presets themselves.
const cameraCopy=name=>JSON.parse(JSON.stringify(cameras[name]));
const scene={camera:cameraCopy('reset'),aspectmode:'cube',dragmode:'orbit'};
for(const axis of DATA.axes)scene[axis.key+'axis']={title:{text:axis.title,font:{size:14,color:'#25354a'}},range:[-2.2,2.2],tickvals:[-2,0,2],ticktext:['−2','0','+2'],tickfont:{size:11,color:'#526176'},backgroundcolor:'#f3f6fb',showbackground:true,gridcolor:'#d9e2ef',zerolinecolor:'#97a9bf',showspikes:false};
const supportedSymbols=new Set(['circle','circle-open','cross','diamond','diamond-open','square','square-open','x']);
const traces=DATA.placed.map(row=>{const highlight=(row.id+' '+row.label).toLowerCase().includes('smoa');return {type:'scatter3d',mode:'markers',name:`${row.number}. ${row.label}`,x:[row.xyz[0]],y:[row.xyz[1]],z:[row.xyz[2]],customdata:[row.id],hovertemplate:`<b>${escapeText(row.label)}</b><br>${escapeText(row.mode||'')}<br>X %{x} · Y %{y} · Z %{z}<extra></extra>`,marker:{size:highlight?10:7,color:row.color||'#2563eb',symbol:highlight?'diamond':(supportedSymbols.has(row.symbol)?row.symbol:'circle'),line:{color:highlight?'#182739':'white',width:highlight?2:1},opacity:1}}});
function escapeText(value){return String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
const groupMap=new Map();for(const row of DATA.placed){const key=JSON.stringify(row.xyz);if(!groupMap.has(key))groupMap.set(key,[]);groupMap.get(key).push(row)}
const groups=[...groupMap.values()];
const labelIndex=traces.length;
traces.push({type:'scatter3d',mode:'text',x:groups.map(g=>g[0].xyz[0]),y:groups.map(g=>g[0].xyz[1]),z:groups.map(g=>g[0].xyz[2]),text:groups.map(g=>g.map(row=>row.number).join(' · ')),textposition:'top center',textfont:{size:12,color:'#182739'},hoverinfo:'skip',showlegend:false});
for(let axis=0;axis<3;axis++){const coords=[[0,0],[0,0],[0,0]];coords[axis]=[-2,2];traces.push({type:'scatter3d',mode:'lines',x:coords[0],y:coords[1],z:coords[2],line:{color:'#a7b6c9',width:2},hoverinfo:'skip',showlegend:false})}
const poles=[];for(let i=0;i<3;i++)for(const value of [-2,2]){const xyz=[0,0,0];xyz[i]=value;poles.push({xyz,text:`${value<0?'−2':'+2'} · ${escapeText(DATA.axes[i][value<0?'negative':'positive']).replace(/ /g,'<br>')}`})}
// Scene annotations stay above the WebGL planes; their anchors are exact poles.
const poleAnnotations=poles.map((p,i)=>({x:p.xyz[0],y:p.xyz[1],z:p.xyz[2],text:p.text,showarrow:true,arrowhead:0,arrowwidth:1,arrowcolor:'#97a9bf',ax:[48,-48,-48,48,0,0][i],ay:[-8,20,20,-8,28,-28][i],xanchor:'center',yanchor:'middle',font:{size:12,color:'#526176'},bgcolor:'rgba(246,248,252,0.96)',borderpad:3,align:'center'}));
const annotationsForView=view=>poleAnnotations.map((a,i)=>({...a,visible:!['xy','xz','yz'].includes(view)||view.includes(DATA.axes[Math.floor(i/2)].key)}));
scene.annotations=annotationsForView('reset');
const layout={scene,margin:{l:16,r:16,t:20,b:20},paper_bgcolor:'white',font:{family:'system-ui, sans-serif',color:'#182739'},showlegend:true,legend:{orientation:'h',x:0,y:-0.05,font:{size:11},groupclick:'toggleitem'},uirevision:'landscape'};
const plot=document.getElementById('plot');
let ready=false;
function updateStatus(){const mode=filter.value;const count=ready?plot.data.slice(0,DATA.placed.length).filter(t=>t.visible!==false&&t.visible!=='legendonly').length:DATA.placed.filter(row=>!mode||row.mode===mode).length;document.getElementById('status').textContent=`${count} positioned item${count===1?'':'s'} · ${DATA.unplaced.length} unplaced in the complete dataset. Exact overlaps retain identical coordinates.`}
filter.addEventListener('change',()=>{const mode=filter.value;if(ready){const ids=DATA.placed.map((_,i)=>i);Plotly.restyle(plot,{visible:DATA.placed.map(row=>!mode||row.mode===mode)},ids);Plotly.restyle(plot,{text:[groups.map(g=>g.filter(row=>!mode||row.mode===mode).map(row=>row.number).join(' · '))]},[labelIndex])}for(const tr of table.children)tr.hidden=!!mode&&tr.dataset.mode!==mode;updateStatus()});
for(const button of document.querySelectorAll('[data-camera]'))button.addEventListener('click',()=>{const view=button.dataset.camera;if(ready)Plotly.relayout(plot,{'scene.camera':cameraCopy(view),'scene.annotations':annotationsForView(view)});for(const other of document.querySelectorAll('[data-camera]'))other.setAttribute('aria-pressed',String(other===button))});
Plotly.newPlot(plot,traces,layout,{responsive:true,displaylogo:false,scrollZoom:false,modeBarButtonsToRemove:['sendDataToCloud'],toImageButtonOptions:{format:'png',filename:'smoa-landscape',scale:2}}).then(()=>{ready=true;plot.on('plotly_click',event=>{const id=event.points&&event.points[0]&&event.points[0].customdata;if(id)showItem(id)});plot.on('plotly_restyle',event=>{if(event[0].visible){const text=groups.map(g=>g.filter(row=>{const t=plot.data[row.number-1];return t.visible!==false&&t.visible!=='legendonly'}).map(row=>row.number).join(' · '));Plotly.restyle(plot,{text:[text]},[labelIndex]);updateStatus()}});plot.on('plotly_relayout',event=>{if(event['scene.camera']){const camera=plot.layout.scene.camera;let view='free';for(const b of document.querySelectorAll('[data-camera]')){const preset=cameras[b.dataset.camera];const matches=['eye','up'].every(key=>['x','y','z'].every(axis=>Math.abs(camera[key][axis]-preset[key][axis])<0.0001));b.setAttribute('aria-pressed',String(matches));if(matches)view=b.dataset.camera}const annotations=annotationsForView(view);if(annotations.some((a,i)=>a.visible!==plot.layout.scene.annotations[i].visible))Plotly.relayout(plot,{'scene.annotations':annotations})}});filter.dispatchEvent(new Event('change'))}).catch(()=>{plot.replaceChildren(node('p','The 3D view is unavailable in this browser. All positions, explanations and sources remain available in the table below.','notice'))});
showItem((DATA.placed.find(row=>(row.id+' '+row.label).toLowerCase().includes('smoa'))||rows[0]||{}).id);updateStatus();
"""


def render_html(data: dict, placed: list[dict], unplaced: list[dict], stem: Path) -> None:
    from plotly.offline import get_plotlyjs

    payload = dict(data, placed=placed, unplaced=unplaced)
    title = html.escape(data.get("title", "Agent systems: a qualitative landscape"))
    observed = html.escape(str(data.get("as_of", "unspecified")))
    commit = html.escape(str(data.get("smoa_commit", "unspecified")))
    library = get_plotlyjs().replace("</script", "<\\/script")
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; worker-src blob:; font-src data:">
<title>{title}</title><style>{HTML_STYLE}</style></head>
<body><main><p class="eyebrow">A source-backed map of system behavior</p><h1>{title}</h1>
<p class="muted">Evidence observed {observed} · SMoA commit <code>{commit}</code></p>
<p class="notice">{html.escape(DISCLAIMER)} Each pole describes a different design choice. A higher position is not inherently better. N/A stays outside the map.</p>
<div class="toolbar"><div class="control"><label for="mode-filter">Show deployment mode</label><select id="mode-filter"><option value="">All modes</option></select></div>
<div class="control"><span id="views-label">Camera view</span><div class="views" role="group" aria-labelledby="views-label">
<button type="button" data-camera="reset" aria-pressed="true">Reset 3D</button><button type="button" data-camera="xy" aria-pressed="false">XY</button><button type="button" data-camera="xz" aria-pressed="false">XZ</button><button type="button" data-camera="yz" aria-pressed="false">YZ</button></div></div></div>
<p id="status" class="muted" role="status" aria-live="polite"></p>
<div class="layout"><section class="panel plot-panel" aria-label="Interactive qualitative map"><div id="plot" role="img" aria-label="Three-dimensional map. Use the item selector or data table for a keyboard-accessible alternative."></div>
<p class="plot-help">Drag to rotate. Click a point for evidence; click its legend entry to hide or show it. Coincident items keep the same coordinates and share a numeric label. Use the selector to inspect any hidden item.</p></section>
<section class="panel detail" id="selection"><h2>Inspect an item</h2><label for="item-select" class="visually-hidden">Choose an item, including unplaced systems</label><select id="item-select"></select><div id="details" aria-live="polite"></div></section></div>
<section class="axis-list" id="axes" aria-label="Axis definitions"></section>
<section class="panel table-panel"><h2>All positions and unplaced systems</h2><p class="muted">The table exposes points hidden by perspective or overlap. Coordinates are ordinal judgments; their spacing does not measure a performance gap. The mode filter also applies to this table.</p>
<table><thead><tr><th scope="col">Item</th><th scope="col">Mode</th><th scope="col">Kind</th><th scope="col">X / Y / Z</th><th scope="col">Scope / limitation</th><th scope="col">Evidence</th></tr></thead><tbody id="rows"></tbody></table></section>
<details class="panel"><summary>Complete source index</summary><div id="all-sources"></div></details>
<footer>This file is self-contained: the chart library and evidence data are embedded. Opening or using the map makes no network requests. Source links open the cited websites only when followed. Values are preserved from landscape-data.json; missing coordinates are never imputed.</footer>
<noscript><p class="notice">JavaScript is required for this interactive document. The adjacent landscape.svg and landscape-data.json provide static and structured alternatives.</p></noscript>
</main><script>{library}</script><script>const DATA={safe_json(payload)};\n{HTML_APP}</script></body></html>"""
    stem.with_suffix(".html").write_text(document, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "docs" / "landscape-data.json")
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "landscape",
                        help="output filename stem; .svg, .png and .html are added")
    args = parser.parse_args(argv)
    try:
        data = load_data(args.input)
        placed, unplaced = rows_for(data)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        render_static(data, placed, unplaced, args.output)
        render_html(data, placed, unplaced, args.output)
    except ModuleNotFoundError as error:
        parser.exit(2, f"Missing optional plotting dependency: {error.name}.\n"
                    "Install with: python -m pip install -r tools/requirements-landscape.txt\n")
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Cannot render landscape: {error}\n")
    print(f"Rendered {len(placed)} positioned and {len(unplaced)} unplaced items:")
    for suffix in (".svg", ".png", ".html"):
        print(args.output.with_suffix(suffix))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
