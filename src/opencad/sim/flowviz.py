"""handoff/flow.html: a self-contained page of a design's computed flow for the site. OpenFOAM cases use a CAD cutaway GLB with
flux-checked streamlines and station reductions. A 2-D SU2 cascade uses, per operating case, the
Mach field of the finest mesh level over two pitches with particles advected by its velocity (canvas, animated), and the
predicted blade series on every mesh level. A rotor or stage passage: per case, the Mach number in each row's frame on three
spans, unwrapped to blade-to-blade planes, and the pitch-averaged total pressure ratio over the meridional plane, each with
particles. Predictions only: the site draws them against the references, which never enter a handoff."""

from __future__ import annotations

import base64
import html
import itertools
import json
import re
import struct
from pathlib import Path
from typing import Any

import numpy as np

GAMMA = 1.4
R_AIR = 287.058
CP = GAMMA * R_AIR / (GAMMA - 1)
FIELD_WIDTH = 720  # Mach image, pixels; the height follows the domain
VELOCITY_WIDTH = 240  # the velocity grid the particles move on
SPANS = (0.1, 0.5, 0.9)  # the blade-to-blade views of a rotor or stage passage


def read_mesh(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Points (n, 2) and triangles of a 2-D SU2 mesh (quads split in two)."""
    lines = Path(path).read_text().split("\n")
    tris: list[tuple[int, int, int]] = []
    pts = np.zeros((0, 2))
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("NELEM="):
            n = int(ln.split("=")[1])
            for e in lines[i + 1:i + 1 + n]:
                v = [int(t) for t in e.split()]
                if v[0] == 9:
                    tris += [(v[1], v[2], v[3]), (v[1], v[3], v[4])]
                elif v[0] == 5:
                    tris.append((v[1], v[2], v[3]))
            i += n
        elif ln.startswith("NPOIN="):
            n = int(ln.split("=")[1].split()[0])
            pts = np.array([[float(t) for t in p.split()[:2]] for p in lines[i + 1:i + 1 + n]])
            i += n
        i += 1
    return pts, np.array(tris, dtype=int)


def read_restart(path: Path) -> dict[str, np.ndarray]:
    """Fields of an SU2 binary restart: an int header (magic, fields, points, ...), 33-byte field names, then doubles."""
    raw = Path(path).read_bytes()
    _, nvar, npt = struct.unpack("<3i", raw[:12])
    names = [raw[20 + 33 * k:20 + 33 * (k + 1)].split(b"\0")[0].decode() for k in range(nvar)]
    data = np.frombuffer(raw, dtype="<f8", count=nvar * npt, offset=20 + 33 * nvar).reshape(npt, nvar)
    return {n: data[:, k] for k, n in enumerate(names)}


def read_fields(path: Path) -> dict[str, np.ndarray]:
    """The driver's reduced solution (fields[_<zone>].f32): point and field counts, 33-byte names, then float32 values one
    field after another."""
    raw = Path(path).read_bytes()
    npt, nvar = struct.unpack("<2i", raw[:8])
    names = [raw[8 + 33 * k:8 + 33 * (k + 1)].split(b"\0")[0].decode() for k in range(nvar)]
    data = np.frombuffer(raw, dtype="<f4", count=nvar * npt, offset=8 + 33 * nvar).reshape(nvar, npt)
    return {n: data[k].astype(float) for k, n in enumerate(names)}


def read_solution(path: Path) -> dict[str, np.ndarray]:
    return read_fields(path) if Path(path).suffix == ".f32" else read_restart(path)


def field(mesh: Path, restart: Path, pitch_mm: float) -> dict[str, Any]:
    """The Mach image (uint8, 255 outside the fluid) and the velocity grid over two pitches around the blade."""
    from matplotlib.tri import LinearTriInterpolator, Triangulation

    pts, tris = read_mesh(mesh)
    r = read_restart(restart)
    rho = r["Density"]
    u, v = r["Momentum_x"] / rho, r["Momentum_y"] / rho
    p = (GAMMA - 1) * (r["Energy"] - 0.5 * rho * (u ** 2 + v ** 2))
    mach = np.sqrt(u ** 2 + v ** 2) / np.sqrt(GAMMA * np.maximum(p, 1e-12) / rho)
    x, y = pts[:, 0] * 1e3, pts[:, 1] * 1e3
    tri = Triangulation(x, y, tris)
    x0, x1 = float(x.min()), float(x.max())
    yc = float(y.mean())
    y0, y1 = yc - pitch_mm, yc + pitch_mm

    def sample(nx: int, ny: int, values: list[np.ndarray]) -> list[np.ndarray]:
        gx, gy = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(y1, y0, ny))
        out = [np.full(gx.shape, np.nan) for _ in values]
        interps = [LinearTriInterpolator(tri, q) for q in values]
        for k in range(-3, 4):  # the passage repeats every pitch
            miss = np.isnan(out[0])
            if not miss.any():
                break
            for o, f in zip(out, interps):
                o[miss] = np.asarray(f(gx[miss], gy[miss] - k * pitch_mm).filled(np.nan))
        return out

    aspect = (y1 - y0) / (x1 - x0)  # square pixels: a millimetre is as long across as along
    nx, vx = FIELD_WIDTH, VELOCITY_WIDTH
    ny, vy = max(round(nx * aspect), 8), max(round(vx * aspect), 8)
    (m,) = sample(nx, ny, [mach])
    ug, vg = sample(vx, vy, [u, v])
    mmax = float(np.ceil(round(float(np.nanmax(m)) * 10, 6)) / 10)
    q = np.where(np.isnan(m), 255, np.clip(np.round(m / mmax * 254), 0, 254)).astype(np.uint8)
    vel = np.stack([np.nan_to_num(ug), np.nan_to_num(vg)], axis=-1).astype("<f4")
    return {"nx": nx, "ny": ny, "vx": vx, "vy": vy, "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            "pitch": pitch_mm, "mmax": mmax, "umax": float(np.nanmax(np.hypot(ug, vg))),
            "mach": base64.b64encode(q.tobytes()).decode(), "vel": base64.b64encode(vel.tobytes()).decode()}


def series_svg(levels: dict[str, dict[str, list[float]]], label: str) -> str:
    """The predicted series on every mesh level, coarse to fine."""
    W, H, L, R, T, B = 640, 340, 56, 16, 16, 44
    curves = []
    for lab, ser in levels.items():
        xs, ys = np.asarray(ser["x"], float), np.asarray(ser["y"], float)
        k = np.argsort(xs)
        curves.append((lab, xs[k], ys[k]))
    if not curves:
        return ""
    xa = min(float(c[1].min()) for c in curves) - 2
    xb = max(float(c[1].max()) for c in curves) + 2
    ymax = max(float(np.nanmax(c[2])) for c in curves) * 1.08 or 1.0
    X = lambda v: L + (v - xa) / (xb - xa) * (W - L - R)
    Y = lambda v: T + (1 - v / ymax) * (H - T - B)
    step = 0.2 if ymax <= 2 else 10 ** np.floor(np.log10(ymax / 2))
    out = [f'<svg viewBox="0 0 {W} {H}" class="plot" role="img" aria-label="{html.escape(label)}">']
    for t in np.arange(0, ymax + 1e-9, step):
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" class="grid"/>'
                   f'<text x="{L - 6}" y="{Y(t) + 4:.1f}" class="tick" text-anchor="end">{t:g}</text>')
    for t in range(int(np.ceil(xa / 20) * 20), int(xb) + 1, 20):
        out.append(f'<line y1="{T}" y2="{H - B}" x1="{X(t):.1f}" x2="{X(t):.1f}" class="grid"/>'
                   f'<text y="{H - B + 16}" x="{X(t):.1f}" class="tick" text-anchor="middle">{t}</text>')
    out.append(f'<text x="{(L + W - R) / 2}" y="{H - 6}" class="axis" text-anchor="middle">surface distance s (mm): pressure side &lt; 0 &lt; suction side</text>'
               f'<text x="14" y="{(T + H - B) / 2}" class="axis" text-anchor="middle" transform="rotate(-90 14 {(T + H - B) / 2})">{html.escape(label)}</text>')
    for n, (lab, xs, ys) in enumerate(curves):
        pts = " ".join(f"{X(a):.1f},{Y(b):.1f}" for a, b in zip(xs, ys) if np.isfinite(b))
        out.append(f'<polyline points="{pts}" class="lvl lvl{min(n, 2) if n < len(curves) - 1 else 2}"/>')
        yy = T + 12 + 16 * n
        out.append(f'<line x1="{L + 8}" x2="{L + 28}" y1="{yy - 4}" y2="{yy - 4}" class="lvl lvl{min(n, 2) if n < len(curves) - 1 else 2}"/>'
                   f'<text x="{L + 34}" y="{yy}" class="tick">mesh level {html.escape(lab)}</text>')
    out.append("</svg>")
    return "".join(out)


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title><style>
body{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f5;color:#17202a}
main{max-width:1100px;margin:0 auto;padding:20px}h1{font-size:20px;margin:0 0 4px}p.lede{color:#4a5560;margin:0 0 14px}
.tabs button{font:inherit;padding:6px 14px;border:1px solid #c8cdd2;background:#fff;border-radius:6px;margin-right:6px;cursor:pointer}
.tabs button.on{background:#17202a;color:#fff;border-color:#17202a}.panel{display:none}.panel.on{display:block}
.card{background:#fff;border:1px solid #e1e4e7;border-radius:10px;padding:14px;margin:12px 0}
.row{display:flex;gap:14px;flex-wrap:wrap}.row>div{flex:1 1 460px}canvas.f{width:100%;height:auto;border-radius:6px;background:#222}
.plot{width:100%;height:auto}.grid{stroke:#e8eaed}.tick{font-size:11px;fill:#4a5560}.axis{font-size:12px;fill:#17202a}
.lvl{fill:none;stroke-width:1.6}.lvl0{stroke:#9ecae1}.lvl1{stroke:#4292c6}.lvl2{stroke:#08306b;stroke-width:2.2}
table{border-collapse:collapse;font-size:13px}td,th{padding:3px 10px;border-bottom:1px solid #eee;text-align:left}
.cbar{display:flex;align-items:center;gap:8px;font-size:12px;color:#4a5560;margin:4px 0}.cbar canvas{width:220px;height:12px}
small{color:#6b7680}</style></head><body><main>
<h1>__TITLE__</h1><p class="lede">__LEDE__</p><div class="tabs">__TABS__</div>__PANELS__
<p><small>The field is the finest mesh level's solution (SU2 restart), the particles follow its velocity: an illustration of
the computed flow, not a measurement. The series are predictions; the validation page draws them against the measurements.</small></p>
</main><script>
const DATA=__DATA__;
function viridis(t){const c=[[68,1,84],[59,82,139],[33,145,140],[94,201,98],[253,231,37]];t=Math.max(0,Math.min(1,t))*4;
const i=Math.min(3,Math.floor(t)),f=t-i;return c[i].map((a,k)=>Math.round(a+(c[i+1][k]-a)*f));}
function b64(s,T){const b=atob(s),u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return new T(u.buffer);}
const views={};
function setup(id){const d=DATA[id],cv=document.getElementById('f_'+id),W=d.nx,H=d.ny;cv.width=W;cv.height=H;
const g=cv.getContext('2d'),img=g.createImageData(W,H),m=b64(d.mach,Uint8Array);
for(let i=0;i<W*H;i++){const q=m[i];if(q===255){img.data.set([200,203,207,255],4*i);}else{const c=viridis(q/254);img.data.set([c[0],c[1],c[2],255],4*i);}}
const base=document.createElement('canvas');base.width=W;base.height=H;base.getContext('2d').putImageData(img,0,0);
const vel=b64(d.vel,Float32Array),sx=(d.vx-1)/(d.x1-d.x0),sy=(d.vy-1)/(d.y1-d.y0),ny=d.vy-1,per=d.pitch*sy;
function V(x,y){let fy=(d.y1-y)*sy;while(fy<0)fy+=per;while(fy>ny)fy-=per;const fx=(x-d.x0)*sx;if(fx<0||fx>d.vx-1)return null;
const i=Math.floor(fx),j=Math.floor(fy),a=fx-i,b=fy-j,i1=Math.min(i+1,d.vx-1),j1=Math.min(j+1,ny),at=(ii,jj,k)=>vel[2*(jj*d.vx+ii)+k];
const u=(1-a)*(1-b)*at(i,j,0)+a*(1-b)*at(i1,j,0)+(1-a)*b*at(i,j1,0)+a*b*at(i1,j1,0);
const v=(1-a)*(1-b)*at(i,j,1)+a*(1-b)*at(i1,j,1)+(1-a)*b*at(i,j1,1)+a*b*at(i1,j1,1);return (u===0&&v===0)?null:[u,v];}
const trail=document.createElement('canvas');trail.width=W;trail.height=H;const tg=trail.getContext('2d');
function seed(p){for(let t=0;t<20;t++){p[0]=d.x0+Math.random()*(d.x1-d.x0);p[1]=d.y0+Math.random()*(d.y1-d.y0);if(V(p[0],p[1]))break;}
p[2]=Math.floor(Math.random()*60);return p;}
const P=[];for(let k=0;k<900;k++)P.push(seed([0,0,0]));
const px=x=>(x-d.x0)/(d.x1-d.x0)*W,py=y=>(d.y1-y)/(d.y1-d.y0)*H,dt=0.9*(d.x1-d.x0)/d.umax/600;
function frame(){if(!views[id].on){views[id].raf=null;return;}tg.globalCompositeOperation='destination-out';tg.fillStyle='rgba(0,0,0,0.14)';
tg.fillRect(0,0,W,H);tg.globalCompositeOperation='source-over';tg.strokeStyle='rgba(255,255,255,0.8)';tg.lineWidth=1.1;tg.beginPath();
for(const p of P){const v=V(p[0],p[1]);if(!v||p[2]>140){seed(p);continue;}const v2=V(p[0]+0.5*dt*v[0],p[1]+0.5*dt*v[1])||v;
const x=p[0]+dt*v2[0],y=p[1]+dt*v2[1];tg.moveTo(px(p[0]),py(p[1]));tg.lineTo(px(x),py(y));p[0]=x;p[1]=y;p[2]++;
if(p[1]<d.y0)p[1]+=d.pitch;if(p[1]>d.y1)p[1]-=d.pitch;}tg.stroke();g.drawImage(base,0,0);g.drawImage(trail,0,0);views[id].raf=requestAnimationFrame(frame);}
views[id]={on:false,raf:null,start(){if(!this.raf){this.on=true;frame();}},stop(){this.on=false;}};
const cb=document.getElementById('c_'+id);cb.width=220;cb.height=12;const cg=cb.getContext('2d');
for(let x=0;x<220;x++){const c=viridis(x/219);cg.fillStyle='rgb('+c+')';cg.fillRect(x,0,1,12);}}
function show(id){for(const k in DATA){document.getElementById('p_'+k).classList.toggle('on',k===id);document.getElementById('t_'+k).classList.toggle('on',k===id);
k===id?views[k].start():views[k].stop();}}
for(const k in DATA)setup(k);show(Object.keys(DATA)[0]);
</script></body></html>"""


def page(title: str, lede: str, cases: list[dict[str, Any]]) -> str:
    """cases: [{"case", "field", "levels" (series by mesh level), "series_label", "metrics" {name: text}}]."""
    data, tabs, panels = {}, [], []
    for c in cases:
        cid = str(c["case"])
        data[cid] = c["field"]
        rows = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in (c.get("metrics") or {}).items())
        tabs.append(f'<button id="t_{html.escape(cid)}" onclick="show(\'{html.escape(cid)}\')">{html.escape(cid)}</button>')
        panels.append(f'<section class="panel" id="p_{html.escape(cid)}"><div class="card"><b>Mach number, two pitches</b>'
                      f'<div class="cbar">0<canvas id="c_{html.escape(cid)}"></canvas>{c["field"]["mmax"]:.1f}</div>'
                      f'<canvas class="f" id="f_{html.escape(cid)}"></canvas></div><div class="row">'
                      f'<div class="card"><b>Predicted {html.escape(c.get("series_label", "series"))}</b>{series_svg(c.get("levels") or {}, c.get("series_label", ""))}</div>'
                      f'<div class="card"><b>{html.escape(cid)}</b><table>{rows}</table></div></div></section>')
    return (PAGE.replace("__TITLE__", html.escape(title)).replace("__LEDE__", html.escape(lede)).replace("__TABS__", "".join(tabs))
            .replace("__PANELS__", "".join(panels)).replace("__DATA__", json.dumps(data)))


def _rows(fh: Any, n: int, width: int, dtype: Any, prefix: str | None = None) -> np.ndarray:
    """The next n lines of numbers, width per line, parsed in chunks; prefix keeps only the lines that start with it."""
    out, left = [], n
    while left > 0:
        lines = list(itertools.islice(fh, min(left, 500_000)))
        if not lines:
            break
        left -= len(lines)
        text = "".join(ln for ln in lines if prefix is None or ln.startswith(prefix))
        if text:
            out.append(np.fromstring(text, dtype=dtype, sep=" ").reshape(-1, width))
    return np.vstack(out) if out else np.zeros((0, width), dtype)


def read_zones(path: Path) -> list[tuple[np.ndarray, np.ndarray]]:
    """Per zone of a 3-D SU2 mesh (one zone, or NZONE sections): points (n, 3) and hexahedra (m, 8); other cells are skipped."""
    out, hexes = [], np.zeros((0, 8), np.int32)
    with open(path) as fh:
        for ln in fh:
            if ln.startswith("NELEM="):
                hexes = _rows(fh, int(ln.split("=")[1]), 10, np.int32, "12 ")[:, 1:9]
            elif ln.startswith("NPOIN="):
                out.append((_rows(fh, int(ln.split("=")[1].split()[0]), 4, float)[:, :3], hexes))
    return out


def layers(n: int, hexes: np.ndarray) -> np.ndarray:
    """Spanwise layer of every node of an O-H passage, whose hexahedra have their first face one layer below their second.
    A node's layer counts the cells below it down to a node with none under it: the hub, or the blade's tip face under the
    tip-gap fill, whose nodes take the tip's layer from the faces they share with the blade's ring."""
    down = np.full(n, -1, dtype=np.int64)
    down[hexes[:, 4:].ravel()] = hexes[:, :4].ravel()
    start = down < 0
    up = np.where(start, np.arange(n), down)
    depth = (~start).astype(np.int64)
    while True:  # pointer doubling: each node's depth above its start, and the start
        nxt = up[up]
        if np.array_equal(nxt, up):
            break
        depth, up = depth + depth[up], nxt
    first = hexes[:, :4]
    faces = first[start[first].any(1)]
    starts = start[faces]
    offset = np.zeros(n, dtype=np.int64)
    while True:
        layer = offset[faces[starts]]
        top = (offset[up] + depth)[faces].max(1)
        np.maximum.at(offset, faces[starts], np.broadcast_to(top[:, None], faces.shape)[starts])
        if np.array_equal(offset[faces[starts]], layer):
            return offset[up] + depth


def span_layer(P: np.ndarray, lay: np.ndarray, frac: float) -> int:
    """The layer whose nodes' median fractional span (between the hub and casing layers at each z) is nearest frac."""
    z, r = P[:, 2], np.hypot(P[:, 0], P[:, 1])
    K = int(lay.max())
    edge = []
    for k in (0, K):
        m = lay == k
        o = np.argsort(z[m])
        edge.append((z[m][o], r[m][o]))
    lo, hi = (np.interp(z, a, b) for a, b in edge)
    s = (r - lo) / np.maximum(hi - lo, 1e-12)
    order = np.argsort(lay, kind="stable")
    med = np.array([np.median(g) for g in np.split(s[order], np.cumsum(np.bincount(lay, minlength=K + 1))[:-1])])
    return int(np.argmin(np.abs(med - frac)))


def state(sol: dict[str, np.ndarray], P: np.ndarray, omega: float) -> tuple[np.ndarray, ...]:
    """Density, velocity, velocity in the row's frame (rotating at omega about z), temperature and pressure at the nodes."""
    rho = sol["Density"]
    V = np.column_stack([sol[f"Momentum_{c}"] / rho for c in "xyz"])
    T = (sol["Energy"] / rho - 0.5 * (V ** 2).sum(1)) / (CP / GAMMA)
    W = V - omega * np.column_stack([-P[:, 1], P[:, 0], np.zeros(len(P))])
    return rho, V, W, T, rho * R_AIR * T


def image(x: np.ndarray, y: np.ndarray, tris: np.ndarray, values: list[np.ndarray], box: tuple[float, ...], nx: int, ny: int,
          pitch: float | None) -> list[np.ndarray]:
    """Linear interpolation of node values onto an (ny, nx) pixel grid (row 0 at y1), triangle by triangle; a periodic
    row rasterizes its triangles shifted by whole pitches too. NaN where no triangle covers a pixel."""
    x0, x1, y0, y1 = box
    out = [np.full((ny, nx), np.nan) for _ in values]
    fx = (x - x0) / (x1 - x0) * (nx - 1)
    reach = int(np.ceil((y1 - y0) / pitch)) + 1 if pitch else 0
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    lo_x = np.floor(np.minimum.reduce([fx[a], fx[b], fx[c]])).astype(int)
    hi_x = np.ceil(np.maximum.reduce([fx[a], fx[b], fx[c]])).astype(int)
    for k in range(-reach, reach + 1):
        fy = (y1 - (y + k * (pitch or 0))) / (y1 - y0) * (ny - 1)
        lo_y = np.floor(np.minimum.reduce([fy[a], fy[b], fy[c]])).astype(int)
        hi_y = np.ceil(np.maximum.reduce([fy[a], fy[b], fy[c]])).astype(int)
        for t in np.nonzero((hi_x >= 0) & (lo_x < nx) & (hi_y >= 0) & (lo_y < ny))[0]:
            gi, gj = np.meshgrid(np.arange(max(lo_x[t], 0), min(hi_x[t], nx - 1) + 1), np.arange(max(lo_y[t], 0), min(hi_y[t], ny - 1) + 1))
            pa, pb, pc = tris[t]
            xa, ya, xb, yb, xc, yc = fx[pa], fy[pa], fx[pb], fy[pb], fx[pc], fy[pc]
            det = (yb - yc) * (xa - xc) + (xc - xb) * (ya - yc)
            if abs(det) < 1e-12:
                continue
            la = ((yb - yc) * (gi - xc) + (xc - xb) * (gj - yc)) / det
            lb = ((yc - ya) * (gi - xc) + (xa - xc) * (gj - yc)) / det
            lc = 1 - la - lb
            inside = (la >= -1e-6) & (lb >= -1e-6) & (lc >= -1e-6)
            if inside.any():
                jj, ii = gj[inside], gi[inside]
                for o, q in zip(out, values):
                    o[jj, ii] = la[inside] * q[pa] + lb[inside] * q[pb] + lc[inside] * q[pc]
    return out


def pack(scalar: np.ndarray, vel: tuple[np.ndarray, np.ndarray], box: tuple[float, ...], pitches: list[list[float]], label: str,
         lo: float | None = None, hi: float | None = None) -> dict[str, Any]:
    """One view for the page: the scalar image as uint8 over [lo, hi] (255 where no fluid) and the float32 velocity grid."""
    x0, x1, y0, y1 = box
    ny, nx = scalar.shape
    lo = float(np.nanmin(scalar)) if lo is None else lo
    hi = float(np.nanmax(scalar)) if hi is None else hi
    q = np.where(np.isnan(scalar), 255, np.clip(np.round((scalar - lo) / max(hi - lo, 1e-12) * 254), 0, 254)).astype(np.uint8)
    v = np.stack([np.nan_to_num(vel[0]), np.nan_to_num(vel[1])], axis=-1).astype("<f4")
    return {"nx": nx, "ny": ny, "vx": vel[0].shape[1], "vy": vel[0].shape[0], "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            "pitches": pitches, "lo": lo, "hi": hi, "label": label, "umax": float(np.nanmax(np.hypot(*vel))),
            "s": base64.b64encode(q.tobytes()).decode(), "vel": base64.b64encode(v.tobytes()).decode()}


def row_layer(P: np.ndarray, lay: np.ndarray, hexes: np.ndarray, k: int, W: np.ndarray, T: np.ndarray, blades: int) -> dict[str, Any]:
    """One row's layer k unwrapped: node coordinates (z, r_ref * dtheta) in mm, its faces' triangles, the Mach number in
    the row's frame and the in-plane velocity (w_z, w_theta * r_ref / r)."""
    sel = hexes[lay[hexes[:, 0]] == k][:, :4]
    nodes = np.unique(sel)
    r = np.hypot(P[:, 0], P[:, 1])
    th = np.arctan2(P[:, 1], P[:, 0])
    dth = np.angle(np.exp(1j * (th - np.angle(np.exp(1j * th[nodes]).mean()))))
    rref = float(np.median(r[nodes]))
    x, y = P[:, 2] * 1e3, dth * rref * 1e3
    wt = -W[:, 0] * np.sin(th) + W[:, 1] * np.cos(th)
    return {"x": x, "y": y - float(np.median(y[nodes])), "tris": np.vstack([sel[:, [0, 1, 2]], sel[:, [0, 2, 3]]]),
            "mach": np.linalg.norm(W, axis=1) / np.sqrt(GAMMA * R_AIR * T), "u": W[:, 2], "v": wt * rref / np.maximum(r, 1e-9),
            "xlo": float(x[nodes].min()), "xhi": float(x[nodes].max()), "pitch": 2 * np.pi * rref * 1e3 / blades, "rref": rref}


def blade_to_blade(rows: list[dict[str, Any]], label: str) -> dict[str, Any]:
    """The rows' layers side by side on one window of two pitches of the first row."""
    h = 2 * rows[0]["pitch"]
    box = (min(r["xlo"] for r in rows), max(r["xhi"] for r in rows), -h / 2, h / 2)
    ny = max(round(FIELD_WIDTH * h / (box[1] - box[0])), 8)
    vy = max(round(VELOCITY_WIDTH * h / (box[1] - box[0])), 8)
    m = np.full((ny, FIELD_WIDTH), np.nan)
    ug, vg = np.full((vy, VELOCITY_WIDTH), np.nan), np.full((vy, VELOCITY_WIDTH), np.nan)
    for r in rows:
        (mi,) = image(r["x"], r["y"], r["tris"], [r["mach"]], box, FIELD_WIDTH, ny, r["pitch"])
        ui, vi = image(r["x"], r["y"], r["tris"], [r["u"], r["v"]], box, VELOCITY_WIDTH, vy, r["pitch"])
        for a, b in ((m, mi), (ug, ui), (vg, vi)):
            a[~np.isnan(b)] = b[~np.isnan(b)]
    return pack(m, (ug, vg), box, [[r["xlo"], r["xhi"], r["pitch"]] for r in rows], label, lo=0.0)


def meridional_grid(P: np.ndarray, lay: np.ndarray, hexes: np.ndarray, rho: np.ndarray, V: np.ndarray, T: np.ndarray, p: np.ndarray,
                    p0in: float, nz: int) -> tuple[list[np.ndarray], np.ndarray]:
    """Pitch averages of one zone: every face of a spanwise layer is cut by constant-z stations, and the axial-mass-flux
    weighted integrals over r dtheta along the cuts give a layer-by-station grid of (z, r) points carrying p0 / p0_in and
    the meridional velocity (V_z, V_r). Returns the grid's points and values, and its triangles."""
    r = np.hypot(P[:, 0], P[:, 1]) * 1e3
    z = P[:, 2] * 1e3
    th = np.arctan2(P[:, 1], P[:, 0])
    th = np.angle(np.exp(1j * (th - np.angle(np.exp(1j * th).mean()))))
    vr = (V[:, 0] * P[:, 0] + V[:, 1] * P[:, 1]) / np.maximum(np.hypot(P[:, 0], P[:, 1]), 1e-12)
    p0 = p * (1 + 0.5 * (V ** 2).sum(1) / (CP * T)) ** (GAMMA / (GAMMA - 1)) / p0in
    flux = rho * np.abs(V[:, 2]) * r + 1e-6
    K = int(lay.max()) + 1
    top = lay[hexes[:, 4]] == lay.max()
    faces = np.vstack([hexes[:, :4], hexes[top][:, 4:]])
    zs = np.linspace(z.min(), z.max(), nz)
    dz = zs[1] - zs[0]
    zf = z[faces]
    i0 = np.ceil((zf.min(1) - zs[0]) / dz).astype(int)
    i1 = np.floor((zf.max(1) - zs[0]) / dz).astype(int)
    n = np.maximum(i1 - i0 + 1, 0)
    fi = np.repeat(np.arange(len(faces)), n)
    st = np.repeat(i0, n) + (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n))
    zc = zs[st]
    quantities = (flux, r, p0, V[:, 2], vr)
    hits, ths, vals = [], [], []
    for e in range(4):  # a convex face meets a station line on two of its edges
        a, b = faces[fi, e], faces[fi, (e + 1) % 4]
        za, zb = z[a], z[b]
        hit = ((za - zc) * (zb - zc) <= 0) & (za != zb)
        t = np.where(hit, (zc - za) / np.where(za != zb, zb - za, 1), 0)
        hits.append(hit)
        ths.append(th[a] + t * (th[b] - th[a]))
        vals.append([q[a] + t * (q[b] - q[a]) for q in quantities])
    hits, ths, vals = np.array(hits), np.array(ths), np.array(vals)
    order = np.argsort(~hits, axis=0, kind="stable")[:2]
    cols = np.arange(len(fi))
    ok = hits[order[0], cols] & hits[order[1], cols]
    dth = np.abs(ths[order[1], cols] - ths[order[0], cols]) * ok
    v1, v2 = vals[order[0], :, cols], vals[order[1], :, cols]
    cell = lay[faces[fi, 0]] * nz + st
    den = np.bincount(cell, dth * 0.5 * (v1[:, 0] + v2[:, 0]), K * nz)
    grids = [np.tile(zs, (K, 1))]
    for qi in range(1, len(quantities)):
        num = np.bincount(cell, dth * 0.5 * (v1[:, 0] * v1[:, qi] + v2[:, 0] * v2[:, qi]), K * nz)
        with np.errstate(invalid="ignore", divide="ignore"):
            grids.append(np.where(den > 0, num / den, np.nan).reshape(K, nz))
    for g in grids[1:]:  # a station a layer misses takes its neighbours' values
        for k in range(K):
            row, good = g[k], ~np.isnan(g[k])
            if good.sum() >= 2 and not good.all():
                row[~good] = np.interp(np.nonzero(~good)[0], np.nonzero(good)[0], row[good])
    flat = [g.ravel() for g in grids]
    idx = np.arange(K * nz).reshape(K, nz)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel(), idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    tris = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    return flat, tris[~np.isnan(flat[2][tris]).any(1)]


def meridional(grids: list[tuple[list[np.ndarray], np.ndarray]]) -> dict[str, Any]:
    """The zones' pitch-averaged grids on one (z, r) image, the colours over the 1st to 99th percentile."""
    gz, gr, gp, gvz, gvr = (np.concatenate([g[0][q] for g in grids]) for q in range(5))
    offs = np.cumsum([0] + [len(g[0][0]) for g in grids[:-1]])
    tris = np.vstack([g[1] + o for g, o in zip(grids, offs)])
    box = (float(np.nanmin(gz)), float(np.nanmax(gz)), float(np.nanmin(gr)), float(np.nanmax(gr)))
    ny = max(round(FIELD_WIDTH * (box[3] - box[2]) / (box[1] - box[0])), 40)
    vy = max(round(VELOCITY_WIDTH * (box[3] - box[2]) / (box[1] - box[0])), 16)
    (m,) = image(gz, gr, tris, [gp], box, FIELD_WIDTH, ny, None)
    ug, vg = image(gz, gr, tris, [gvz, gvr], box, VELOCITY_WIDTH, vy, None)
    lo, hi = (float(v) for v in np.nanpercentile(m, [1, 99]))
    return pack(np.clip(m, lo, hi), (ug, vg), box, [], "pitch-averaged absolute total pressure ratio p0 / p0,in", lo, hi)


def _rotation(cfg: Path) -> float:
    m = re.search(r"^ROTATION_RATE=\s*\S+\s+\S+\s+(\S+)", cfg.read_text(), re.MULTILINE) if cfg.is_file() else None
    return float(m.group(1)) if m else 0.0


def passage_views(level: Path, cases: dict[str, list[Path]]) -> dict[str, list[dict[str, Any]]]:
    """Per case of a rotor's or stage's mesh level: three blade-to-blade views and the meridional view, from the level's
    mesh.su2 and mesh.json and each case's solution files (one per zone)."""
    meta = json.loads((level / "mesh.json").read_text())
    rows = meta.get("zones") or [meta]
    zs = read_zones(level / "mesh.su2")
    lays = [layers(len(P), H) for P, H in zs]
    spans = [[span_layer(P, lay, f) for f in SPANS] for (P, _), lay in zip(zs, lays)]
    stage = len(zs) > 1
    out = {}
    for cid, files in cases.items():
        rates = [_rotation(level / cid / (f"zone_{i + 1}.cfg" if stage else "case.cfg")) for i in range(len(zs))]
        sol = [state(read_solution(f), P, w) for f, (P, _), w in zip(files, zs, rates)]
        P0, (rho, V, _, T, p) = zs[0][0], sol[0]
        inlet = P0[:, 2] < P0[:, 2].min() + 1e-6
        p0 = p * (1 + 0.5 * (V ** 2).sum(1) / (CP * T)) ** (GAMMA / (GAMMA - 1))
        p0in = float((rho[inlet] * V[inlet, 2] * p0[inlet]).sum() / (rho[inlet] * V[inlet, 2]).sum())
        views = []
        for j, frac in enumerate(SPANS):
            planes = [row_layer(P, lay, H, spans[zi][j], s[2], s[3], int(rows[zi]["blade_count"]))
                      for zi, ((P, H), lay, s) in enumerate(zip(zs, lays, sol))]
            frame = "Mach number in each row's frame" if stage else ("relative Mach number" if rates[0] else "Mach number")
            where = ", ".join(f"{'rotor' if w else 'stator'} r = {pl['rref'] * 1e3:.0f} mm" for pl, w in zip(planes, rates))
            views.append(blade_to_blade(planes, f"{frame}, {frac:.0%} span ({where})"))
        length = sum(float(np.ptp(P[:, 2])) for P, _ in zs) * 1e3
        grids = [meridional_grid(P, lay, H, s[0], s[1], s[3], s[4], p0in, max(int(240 * np.ptp(P[:, 2]) * 1e3 / length), 40))
                 for (P, H), lay, s in zip(zs, lays, sol)]
        views.append(meridional(grids))
        out[cid] = views
    return out


PASSAGE_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title><style>
body{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f5;color:#17202a}
main{max-width:1100px;margin:0 auto;padding:20px}h1{font-size:20px;margin:0 0 4px}p.lede{color:#4a5560;margin:0 0 14px}
.tabs button{font:inherit;padding:6px 14px;border:1px solid #c8cdd2;background:#fff;border-radius:6px;margin:0 6px 6px 0;cursor:pointer}
.tabs button.on{background:#17202a;color:#fff;border-color:#17202a}.panel{display:none}.panel.on{display:block}
.card{background:#fff;border:1px solid #e1e4e7;border-radius:10px;padding:14px;margin:12px 0}
canvas.f{width:100%;height:auto;border-radius:6px;background:#222}
table{border-collapse:collapse;font-size:13px}td,th{padding:3px 10px;border-bottom:1px solid #eee;text-align:left}
.cbar{display:flex;align-items:center;gap:8px;font-size:12px;color:#4a5560;margin:4px 0}.cbar canvas{width:220px;height:12px}
.axes{display:flex;justify-content:space-between;font-size:11px;color:#6b7680}small{color:#6b7680}</style></head><body><main>
<h1>__TITLE__</h1><p class="lede">__LEDE__ Blade-to-blade views unwrap one spanwise mesh layer (axial position against
r&middot;&theta; at the layer's median radius, two pitches); the meridional view averages over the pitch, weighted by axial mass
flux. Particles follow the relative velocity in a rotor, the absolute velocity in a stator and the pitch-averaged meridional
velocity.</p><div class="tabs" id="tabs"></div><div id="panels"></div>
<p><small>The fields are the SU2 solution on the mesh, the particles an illustration of its velocity: the computed flow, not a
measurement. The validation page draws the predictions against the measurements.</small></p>
</main><script>
const DATA=__DATA__;
function viridis(t){const c=[[68,1,84],[59,82,139],[33,145,140],[94,201,98],[253,231,37]];t=Math.max(0,Math.min(1,t))*4;
const i=Math.min(3,Math.floor(t)),f=t-i;return c[i].map((a,k)=>Math.round(a+(c[i+1][k]-a)*f));}
function b64(s,T){const b=atob(s),u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return new T(u.buffer);}
function fmt(v){return Math.abs(v)>=10?v.toFixed(0):v.toFixed(2);}
const views=[];
function setup(d,host,pi){const card=document.createElement('div');card.className='card';
card.innerHTML='<b>'+d.label+'</b><div class="cbar">'+fmt(d.lo)+'<canvas></canvas>'+fmt(d.hi)+'</div><canvas class="f"></canvas>'+
'<div class="axes"><span>z = '+d.x0.toFixed(1)+' mm</span><span>'+(d.pitches.length?'pitch '+d.pitches.map(q=>q[2].toFixed(1)).join(' and ')+' mm':'r = '+d.y0.toFixed(0)+' to '+d.y1.toFixed(0)+' mm')+'</span><span>z = '+d.x1.toFixed(1)+' mm</span></div>';
host.appendChild(card);const [cb,cv]=card.querySelectorAll('canvas');const W=d.nx,H=d.ny;cv.width=W;cv.height=H;
const g=cv.getContext('2d'),img=g.createImageData(W,H),m=b64(d.s,Uint8Array);
for(let i=0;i<W*H;i++){const q=m[i];if(q===255){img.data.set([200,203,207,255],4*i);}else{const c=viridis(q/254);img.data.set([c[0],c[1],c[2],255],4*i);}}
const base=document.createElement('canvas');base.width=W;base.height=H;base.getContext('2d').putImageData(img,0,0);
const vel=b64(d.vel,Float32Array),sx=(d.vx-1)/(d.x1-d.x0),sy=(d.vy-1)/(d.y1-d.y0),ny=d.vy-1;
function pitchAt(x){for(const q of d.pitches)if(x>=q[0]-1e-6&&x<=q[1]+1e-6)return q[2];return 0;}
function V(x,y){let fy=(d.y1-y)*sy;const per=pitchAt(x)*sy;if(per>0){while(fy<0)fy+=per;while(fy>ny)fy-=per;}const fx=(x-d.x0)*sx;
if(fx<0||fx>d.vx-1||fy<0||fy>ny)return null;
const i=Math.floor(fx),j=Math.floor(fy),a=fx-i,b=fy-j,i1=Math.min(i+1,d.vx-1),j1=Math.min(j+1,ny),at=(ii,jj,k)=>vel[2*(jj*d.vx+ii)+k];
const u=(1-a)*(1-b)*at(i,j,0)+a*(1-b)*at(i1,j,0)+(1-a)*b*at(i,j1,0)+a*b*at(i1,j1,0);
const v=(1-a)*(1-b)*at(i,j,1)+a*(1-b)*at(i1,j,1)+(1-a)*b*at(i,j1,1)+a*b*at(i1,j1,1);
const z=at(i,j,0)===0&&at(i,j,1)===0||at(i1,j1,0)===0&&at(i1,j1,1)===0;return (z||(u===0&&v===0))?null:[u,v];}
const trail=document.createElement('canvas');trail.width=W;trail.height=H;const tg=trail.getContext('2d');
function seed(p){for(let t=0;t<30;t++){p[0]=d.x0+Math.random()*(d.x1-d.x0);p[1]=d.y0+Math.random()*(d.y1-d.y0);if(V(p[0],p[1]))break;}
p[2]=Math.floor(Math.random()*60);return p;}
const P=[];for(let k=0;k<(d.pitches.length?900:1400);k++)P.push(seed([0,0,0]));
const px=x=>(x-d.x0)/(d.x1-d.x0)*W,py=y=>(d.y1-y)/(d.y1-d.y0)*H,dt=0.9*(d.x1-d.x0)/d.umax/600;
const view={on:false,raf:null,pi};
function frame(){if(!view.on){view.raf=null;return;}tg.globalCompositeOperation='destination-out';tg.fillStyle='rgba(0,0,0,0.14)';
tg.fillRect(0,0,W,H);tg.globalCompositeOperation='source-over';tg.strokeStyle='rgba(255,255,255,0.8)';tg.lineWidth=1.1;tg.beginPath();
for(const p of P){const v=V(p[0],p[1]);if(!v||p[2]>140){seed(p);continue;}const v2=V(p[0]+0.5*dt*v[0],p[1]+0.5*dt*v[1])||v;
const x=p[0]+dt*v2[0],y=p[1]+dt*v2[1];tg.moveTo(px(p[0]),py(p[1]));tg.lineTo(px(x),py(y));p[0]=x;p[1]=y;p[2]++;
const pp=pitchAt(p[0]);if(pp){if(p[1]<d.y0)p[1]+=pp;if(p[1]>d.y1)p[1]-=pp;}}tg.stroke();g.drawImage(base,0,0);g.drawImage(trail,0,0);view.raf=requestAnimationFrame(frame);}
view.start=()=>{if(!view.raf){view.on=true;frame();}};view.stop=()=>{view.on=false;};views.push(view);
cb.width=220;cb.height=12;const cg=cb.getContext('2d');for(let x=0;x<220;x++){const c=viridis(x/219);cg.fillStyle='rgb('+c+')';cg.fillRect(x,0,1,12);}}
const tabs=document.getElementById('tabs'),panels=document.getElementById('panels');
DATA.forEach((p,pi)=>{const b=document.createElement('button');b.textContent=p.name;b.onclick=()=>show(pi);tabs.appendChild(b);
const s=document.createElement('section');s.className='panel';panels.appendChild(s);p.views.forEach(d=>setup(d,s,pi));
if(p.table){const t=document.createElement('div');t.className='card';t.innerHTML='<b>'+p.name+'</b><table>'+p.table+'</table>';s.appendChild(t);}});
function show(pi){[...tabs.children].forEach((b,i)=>b.classList.toggle('on',i===pi));[...panels.children].forEach((s,i)=>s.classList.toggle('on',i===pi));
views.forEach(v=>v.pi===pi?v.start():v.stop());}
show(0);
</script></body></html>"""


def passage_page(title: str, lede: str, panels: list[dict[str, Any]]) -> str:
    """panels: [{"name", "views" (passage_views), "metrics" {name: text}}]."""
    data = [{"name": str(p["name"]), "views": p["views"],
             "table": "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(str(v))}</td></tr>" for k, v in (p.get("metrics") or {}).items())}
            for p in panels]
    return (PASSAGE_PAGE.replace("__TITLE__", html.escape(title)).replace("__LEDE__", html.escape(lede))
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))


def _solutions(cdir: Path, zones: int) -> list[Path] | None:
    """A case's solution, one file per zone: the restart, else the driver's reduced fields (all a remote level brings back)."""
    out = []
    for i in range(zones):
        tag = f"_{i}" if zones > 1 else ""
        f = next((cdir / n for n in (f"restart{tag}.dat", f"fields{tag}.f32") if (cdir / n).is_file()), None)
        if f is None:
            return None
        out.append(f)
    return out


def _metrics(run: dict[str, Any], label: str) -> dict[str, Any]:
    v = run.get("values") or {}
    out = {"mesh level": label, "cells": run.get("cells"),
           "mass flow (kg/s)": f"{v['mass_flow']:.3f}" if "mass_flow" in v else None,
           "total pressure ratio": f"{v['total_pressure_ratio']:.4f}" if "total_pressure_ratio" in v else None,
           "total temperature ratio": f"{v['total_temperature_ratio']:.4f}" if "total_temperature_ratio" in v else None,
           "isentropic efficiency": f"{v['isentropic_efficiency']:.4f}" if "isentropic_efficiency" in v else None,
           "exit flow angle (deg)": f"{v['exit_flow_angle']:.2f}" if "exit_flow_angle" in v else None,
           "iterations": run.get("iterations"), "converged": run.get("converged")}
    return {k: val for k, val in out.items() if val is not None}


def generate(actx: Any, out_dir: Path, sim: dict[str, Any]) -> dict[str, Any]:
    """handoff/flow.html from each case's finest retained OpenFOAM or SU2 level."""
    cases, panels = [], []
    for s in actx.contract.simulations:
        if s.solver != "su2":
            continue
        kind = str(s.settings.get("passage", "cascade"))
        res = (sim.get("simulations") or {}).get(s.id) or {}
        root = actx.results_dir / "sim" / s.id
        labels = [lv.label for lv in s.levels()]
        if kind in ("rotor", "stage"):
            for lab in reversed(labels):
                level = root / f"level-{lab}"
                if not ((level / "mesh.su2").is_file() and (level / "mesh.json").is_file()):
                    continue
                zones = len(json.loads((level / "mesh.json").read_text()).get("zones") or [None])
                found = {cid: f for cid in s.cases if (f := _solutions(level / cid, zones))}
                if found:
                    for cid, views in passage_views(level, found).items():
                        run = next((r for r in res.get("runs") or [] if r.get("case") == cid and r.get("label") == lab), {})
                        panels.append({"name": cid if len(actx.contract.simulations) == 1 else f"{s.id} {cid}", "views": views,
                                       "metrics": _metrics(run, lab)})
                    break
            continue
        if kind != "cascade":
            continue
        for cid in s.cases:
            finest = next((lab for lab in reversed(labels) if (root / f"level-{lab}" / cid / "restart.dat").is_file()), None)
            if finest is None:
                continue
            obs = next((o for oid, o in (res.get("observables") or {}).items() if o.get("case") == cid and o.get("series_levels")
                        and oid.lower().startswith("isentropic")), None)
            run = next((r for r in res.get("runs") or [] if r.get("case") == cid and r.get("label") == finest), {})
            cases.append({"case": cid, "field": field(root / f"level-{finest}" / "mesh.su2", root / f"level-{finest}" / cid / "restart.dat",
                                                      float(s.settings["pitch_mm"])),
                          "levels": (obs or {}).get("series_levels") or {}, "series_label": "isentropic Mach number",
                          "metrics": _metrics(run, finest)})
    path = Path(out_dir) / "flow.html"
    if cases:
        path.write_text(page(f"{actx.name}: computed flow", "Finest mesh level of each operating case, from the scored analysis.", cases))
        return {"html": str(path), "cases": [c["case"] for c in cases]}
    if panels:
        path.write_text(passage_page(f"{actx.name}: computed flow", "Finest mesh level of each operating case, from the scored analysis.", panels))
        return {"html": str(path), "cases": [p["name"] for p in panels]}
    if any(s.solver in ("openfoam", "openfoam_sliding") for s in actx.contract.simulations):
        from opencad.sim import openfoam_viz

        return openfoam_viz.generate(actx, out_dir, sim.get("simulations") or {})
    return {}
